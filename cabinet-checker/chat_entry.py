"""Parse pasted order progress without modifying the board."""
import re
import unicodedata
from collections import defaultdict


def address_key(value):
    return "".join(unicodedata.normalize("NFKC", value or "").split()).casefold()


def snapshot(order):
    return {k: order.get(k) or "" for k in (
        "id", "order_no", "address", "customer", "cabinet", "seq", "progress", "updated_at"
    )}


_SEP = " \t,，;；:：|｜、"
_ADDRESS_LABEL = re.compile(r"^(?:小区地址|地址)\s*[:：]?\s*")
_STATUS_LABEL = re.compile(r"^(?:订单状态|板件状态|状态|进度)\s*[:：]\s*")
_SHARED = re.compile(r"^(?:以上|上述)(?:订单|单号)?\s*(?:全部|统一|都)?\s*[:：]?\s*(.+)$")
_LOCATION = re.compile(r"小区|花园|公寓|家园|苑|广场|单元|号楼|街道|社区|[栋幢室]|"
                       r"\d+[-#号楼]\d+|[^\d\s]\d{3,}$")
_STATUS_START = re.compile(r"^(?:差|欠|缺|已|待|未|还|生产|完工|完成|发货|审图|报价|补|预计|正在|开始|暂停|全部|等|门板|背板|玻璃|物流)")


def _status(text):
    return _STATUS_LABEL.sub("", text.lstrip(_SEP)).strip()


def _split_tail(text, addresses, max_address):
    """Prefer exact stored addresses. Never parse dates or logistics from progress."""
    text = text.lstrip(_SEP)
    if _STATUS_LABEL.match(text):
        return "", _status(text)
    explicit = _ADDRESS_LABEL.match(text)
    text = _ADDRESS_LABEL.sub("", text)
    # A known address may itself contain spaces. Use the longest complete match.
    found = None
    for match in re.finditer(r"[\s,，;；:：|｜、]+|$", text):
        head = text[:match.start()]
        key = address_key(head)
        if len(key) > max_address:
            break
        if key in addresses:
            found = head, match.end()
    if found:
        return found[0], _status(text[found[1]:])
    fields = re.split(r"([\s,，;；:：|｜、]+)", text, maxsplit=1)
    head = fields[0]
    # A comma inside a sentence is not evidence that its first half is an address.
    column = len(fields) == 3 and re.search(r"[\s|｜]", fields[1])
    if explicit or (not _STATUS_START.match(head) and
                    (_LOCATION.search(head) or (column and _STATUS_START.match(fields[2])))):
        return head, _status(fields[2]) if len(fields) == 3 else ""
    return "", text.strip()


def parse_chat(text, orders):
    by_no = defaultdict(list)
    addresses = set()
    for order in orders:
        no = str(order.get("order_no") or "").strip().upper()
        if no:
            by_no[no].append(snapshot(order))
        if order.get("address"):
            addresses.add(address_key(order["address"]))
    max_address = max(map(len, addresses), default=0)
    # Match legacy numbers as stored, as well as unknown numbers for review.
    patterns = sorted(map(re.escape, by_no), key=len, reverse=True)
    patterns += [r"[YCMRB][A-Z0-9]{8}\d{8}", r"[A-Z]{1,8}-?\d{8,}", r"\d{9,}"]
    number = re.compile(r"(?<![A-Z0-9])(?:" + "|".join(patterns) + r")(?![A-Z0-9])", re.I | re.ASCII)
    records, warnings, paragraph = [], [], []
    header = ""
    header_line = None

    def finish_header():
        if header_line:
            warnings.append(dict(header_line, issue="此地址下没有识别到单号"))

    for index, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        source = {"line": index, "raw": line}
        if not line:
            finish_header()
            header, header_line, paragraph = "", None, []
            continue
        common = _SHARED.fullmatch(line)
        if common:
            status = _status(common[1])
            if status in ("完工", "全部完工", "已完工"):
                status = "已完工"
            if not paragraph or not status:
                warnings.append(dict(source, issue="本段没有可应用的单号或状态"))
            else:
                for row in paragraph:
                    if not row["progress"]:
                        row["progress"] = status
            finish_header()
            header, header_line, paragraph = "", None, []
            continue
        # A labelled status may itself contain a tracking number or a phone number.
        label = re.search(r"(?:订单状态|板件状态|状态|进度)\s*[:：]", line)
        matches = list(number.finditer(line, 0, label.start() if label else len(line)))
        if not matches:
            address = _ADDRESS_LABEL.sub("", line.rstrip(_SEP))
            if address_key(address) in addresses or _ADDRESS_LABEL.match(line) or _LOCATION.search(address):
                finish_header()
                header, header_line = address, source
            else:
                warnings.append(dict(source, issue="未识别单号，请检查原文"))
            continue
        if len(matches) > 1 and any(line[m.end():n.start()].strip(_SEP)
                                    for m, n in zip(matches, matches[1:])):
            warnings.append(dict(source, issue="一行有多条内容，请按单号换行"))
            continue
        prefix = re.sub(r"(?:订单号|单号)\s*[:：]?\s*$", "", line[:matches[0].start()]).strip(_SEP)
        prefix = _ADDRESS_LABEL.sub("", prefix)
        inline, status = _split_tail(line[matches[-1].end():], addresses, max_address)
        if prefix and inline and address_key(prefix) != address_key(inline):
            warnings.append(dict(source, issue="同一行有多个地址，请检查原文"))
            continue
        address = inline or prefix or header
        if not (inline or prefix):
            header_line = None
        for match in matches:
            no = match[0].upper()
            candidates = by_no.get(no, [])
            if not candidates:
                warnings.append(dict(source, issue=no + " 未找到，不会新增"))
                continue
            hits = [o for o in candidates if not address or address_key(o["address"]) == address_key(address)]
            issue = ""
            if not hits:
                issue = "地址不一致，请核对「%s」" % address
            elif len(hits) > 1:
                issue = "单号重复，请选择订单"
            row = dict(source, no=no, progress=status, options=hits or candidates, issue=issue)
            records.append(row)
            paragraph.append(row)
    finish_header()
    return {"rows": records, "warnings": warnings}
