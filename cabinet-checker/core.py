# -*- coding: utf-8 -*-
"""
柜体报价纠错引擎
功能：从 PDF 与报价表格中提取「柜号/名称、尺寸、颜色、基材」，标准化后智能匹配，
      逐字段对比，输出一致 / 差异 / 单边缺失结果。
"""
import re
import os
import io
import json
import difflib
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Tuple

import pdfplumber
import fitz  # PyMuPDF
import pandas as pd


# ----------------------------------------------------------------------------
# 数据模型
# ----------------------------------------------------------------------------
@dataclass
class Item:
    """一条柜体记录"""
    key: str = ""            # 柜号 / 名称 / 标识
    size_raw: str = ""       # 原始尺寸文本
    size_norm: str = ""      # 标准化尺寸（数字排序后，如 400*600*2000）
    size_nums: tuple = ()    # 尺寸数字元组
    color_raw: str = ""      # 原始颜色
    color_norm: str = ""     # 标准化颜色
    material_raw: str = ""   # 原始基材
    material_norm: str = ""  # 标准化基材
    source: str = ""         # 来源: pdf / sheet
    line_no: int = 0         # 原始行号 / 序号
    raw_text: str = ""       # 原始整行文本（用于溯源）

    def to_dict(self):
        d = asdict(self)
        d["size_nums"] = list(self.size_nums)
        return d


@dataclass
class CompareResult:
    key: str
    status: str                       # match_ok / diff / only_pdf / only_sheet
    fields: dict = field(default_factory=dict)   # 每个字段的对比详情
    pdf_item: Optional[dict] = None
    sheet_item: Optional[dict] = None


# ----------------------------------------------------------------------------
# 通用文本工具
# ----------------------------------------------------------------------------
def clean_text(s) -> str:
    import unicodedata
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))  # 兼容字符归一（粒→粒、‑→- 等）
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


FIELD_LABELS = {
    "size": ["尺寸", "规格", "长宽高", "宽深高", "W*D*H", "W×D×H", "size", "dimension", "规格尺寸"],
    "color": ["颜色", "色彩", "色号", "饰面颜色", "柜体颜色", "门板颜色", "color", "colour"],
    "material": ["基材", "材质", "板材", "材料", "柜体材质", "板材类型", "material", "基板"],
    "key": ["柜号", "编号", "名称", "柜名", "型号", "序号", "项目", "柜体名称", "name", "no", "id", "货品名称"],
}


# 颜色同义词归一（顺序很重要：长的放前面）
COLOR_RULES = [
    (["暖白", "奶白", "米白", "象牙白", "乳白"], "暖白色"),
    (["冷白", "纯白", "哑白", "亮白"], "白色"),
    (["白色", "白"], "白色"),
    (["黑", "墨黑"], "黑色"),
    (["灰", "雾灰", "浅灰", "深灰", "银灰"], "灰色"),
    (["原木", "木纹", "橡木", "胡桃木", "柚木"], "木纹色"),
    (["红"], "红色"),
    (["蓝"], "蓝色"),
    (["绿"], "绿色"),
    (["黄"], "黄色"),
    (["香槟"], "香槟色"),
]

# 基材同义词归一
MATERIAL_RULES = [
    (["多层实木", "多层板", "胶合板", "夹板"], "多层板"),
    (["实木颗粒", "颗粒板", "刨花板"], "颗粒板"),
    (["欧松", "osb"], "欧松板"),
    (["密度板", "中纤板", "mdf", "中密度"], "密度板"),
    (["实木"], "实木"),
    (["铝", "不锈钢", "金属"], "金属"),
    (["pet", "亚克力"], "亚克力"),
]


def norm_color(raw: str) -> str:
    s = clean_text(raw).lower()
    if not s:
        return ""
    for kws, standard in COLOR_RULES:
        for kw in kws:
            if kw in s:
                return standard
    return clean_text(raw)


def norm_material(raw: str) -> str:
    s = clean_text(raw).lower()
    if not s:
        return ""
    for kws, standard in MATERIAL_RULES:
        for kw in kws:
            if kw in s:
                return standard
    return clean_text(raw)


def parse_size(text):
    """
    从文本中提取尺寸。返回 (原始, 标准化, 数字元组)。
    支持 600*400*2000 / 600×400×2000 / 600x400x2000 / 600 400 2000 /
          W600D400H2000 / 宽600深400高2000 等。
    """
    if text is None:
        return "", "", ()
    original = clean_text(text)
    if not original:
        return "", "", ()

    # 去掉单位与常见修饰
    tmp = original.lower()
    tmp = tmp.replace("mm", " ").replace("厘米", " ").replace("cm", " ")
    tmp = tmp.replace("宽", " ").replace("深", " ").replace("高", " ").replace("厚", " ")
    tmp = tmp.replace("长", " ").replace("w", " ").replace("d", " ").replace("h", " ")

    # 提取所有数字（含小数）
    nums = re.findall(r"\d+(?:\.\d+)?", tmp)
    nums = [float(n) for n in nums if float(n) > 0]
    # 去掉明显是年份/数量的干扰：保留前 3 个，或所有
    nums = nums[:4] if len(nums) > 4 else nums
    if not nums:
        return original, "", ()

    # 标准化：去掉 .0，排序后拼接（忽略书写顺序差异）
    def fmt(n):
        return str(int(n)) if n == int(n) else str(round(n, 2))
    ordered = sorted(nums)
    norm = "*".join(fmt(n) for n in ordered)
    return original, norm, tuple(nums)


def norm_key(raw: str) -> str:
    s = clean_text(raw)
    s = re.sub(r"[（(].*?[)）]", "", s)   # 去括号备注
    s = re.sub(r"[\s_\-\u2010\u2011\u2012\u2013\u2014—、,，.。/\\]", "", s)
    return s


# ----------------------------------------------------------------------------
# 列 / 字段识别
# ----------------------------------------------------------------------------
def guess_field(text: str) -> Optional[str]:
    """根据表头文本猜测字段类型"""
    if not text:
        return None
    s = clean_text(text).lower()
    for ftype, labels in FIELD_LABELS.items():
        for lb in labels:
            if lb.lower() in s:
                return ftype
    return None


def build_item(key="", size="", color="", material="", source="", line_no=0, raw_text=""):
    s_raw, s_norm, s_nums = parse_size(size)
    return Item(
        key=clean_text(key),
        size_raw=s_raw,
        size_norm=s_norm,
        size_nums=s_nums,
        color_raw=clean_text(color),
        color_norm=norm_color(color),
        material_raw=clean_text(material),
        material_norm=norm_material(material),
        source=source,
        line_no=line_no,
        raw_text=clean_text(raw_text),
    )


# ----------------------------------------------------------------------------
# PDF 解析
# ----------------------------------------------------------------------------
def extract_pdf_tables(path: str) -> List[Item]:
    """用 pdfplumber 提取 PDF 中的表格"""
    items = []
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages):
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            for table in tables:
                if not table or len(table) < 2:
                    continue
                header = [clean_text(c) for c in table[0]]
                col_types = [guess_field(h) for h in header]
                # 若表头没有任何可识别字段，跳过该表
                if not any(col_types):
                    continue
                for ri, row in enumerate(table[1:], start=1):
                    vals = [clean_text(c) for c in row]
                    rec = {"key": "", "size": "", "color": "", "material": ""}
                    for ci, ct in enumerate(col_types):
                        if ct and ci < len(vals):
                            rec[ct] = (rec[ct] + " " + vals[ci]).strip()
                    if any(rec.values()):
                        items.append(build_item(
                            key=rec["key"], size=rec["size"], color=rec["color"],
                            material=rec["material"], source="pdf", line_no=pi + 1,
                            raw_text=" | ".join(vals),
                        ))
    return items


def _split_line_cells(line: str) -> List[str]:
    """把一行按 tab 或 2+空格 切成多个单元格；切不开则整行作为一个单元格"""
    if "\t" in line:
        return [c.strip() for c in line.split("\t") if c.strip()]
    parts = [c.strip() for c in re.split(r"\s{2,}", line) if c.strip()]
    return parts if len(parts) >= 2 else [line]


def _header_run(cells: List[str], i: int) -> Tuple[List[str], int]:
    """从 i 起若是连续的表头单元格，返回(字段类型列表, 结束下标)；否则返回([], i)"""
    cols = []
    j = i
    while j < len(cells):
        ft = guess_field(cells[j])
        if not ft:
            break
        # 整行是字段值（如“颜色：白”）不算表头
        if ":" in cells[j] or "：" in cells[j]:
            break
        cols.append(ft)
        j += 1
    if len(cols) >= 2 and len(set(cols)) >= 2:
        return cols, j
    return [], i


def extract_pdf_text_items(path: str) -> List[Item]:
    """
    从 PDF 纯文本提取字段。
    支持两类版式：
      1) 表格型：识别表头行（柜号/尺寸/颜色/基材...），按列序号把后续单元格组装成记录；
      2) 段落型：按“字段: 值”或块内字段提取。
    """
    items = []
    doc = fitz.open(path)
    try:
        for pi, page in enumerate(doc):
            text = page.get_text("text")
            lines = [clean_text(l) for l in text.split("\n") if clean_text(l)]
            if not lines:
                continue

            # ---- 展开为单元格序列 ----
            cells = []
            for ln in lines:
                cells.extend(_split_line_cells(ln))

            consumed = set()
            n = len(cells)
            i = 0
            # ---- 第一遍：表头重建 ----
            while i < n:
                cols, j = _header_run(cells, i)
                if not cols:
                    i += 1
                    continue
                width = len(cols)
                consumed.update(range(i, j))
                k = j
                while k + width <= n:
                    # 遇到下一组表头则停止
                    nxt, _ = _header_run(cells, k)
                    if nxt:
                        break
                    chunk = cells[k:k + width]
                    rec = {"key": "", "size": "", "color": "", "material": ""}
                    for ci, ctype in enumerate(cols):
                        if ctype in rec and not rec[ctype]:
                            rec[ctype] = chunk[ci]
                    if rec["size"] or (rec["material"] and rec["color"]):
                        items.append(build_item(
                            key=rec["key"], size=rec["size"], color=rec["color"],
                            material=rec["material"], source="pdf", line_no=pi + 1,
                            raw_text=" | ".join(chunk),
                        ))
                    consumed.update(range(k, k + width))
                    k += width
                i = k

            # ---- 第二遍：段落型兜底（针对“颜色: 白”这类键值行）----
            buffer = {"key": "", "size": "", "color": "", "material": ""}
            buf_lines = []
            def flush():
                if buffer["size"] or (buffer["material"] and buffer["color"]):
                    items.append(build_item(
                        key=buffer["key"], size=buffer["size"], color=buffer["color"],
                        material=buffer["material"], source="pdf", line_no=pi + 1,
                        raw_text=" / ".join(buf_lines),
                    ))
            for ln in lines:
                parts = re.split(r"[:：]", ln, maxsplit=1)
                if len(parts) == 2 and guess_field(parts[0]):
                    ft = guess_field(parts[0])
                    if ft and ft in buffer and not buffer[ft]:
                        buffer[ft] = parts[1].strip()
                        buf_lines.append(ln)
                        continue
                # 空行或疑似新记录起始 -> flush
                if not buffer["key"] and not buffer["size"] and not buffer["color"] and not buffer["material"]:
                    continue
                flush()
                buffer = {"key": "", "size": "", "color": "", "material": ""}
                buf_lines = []
            flush()
    finally:
        doc.close()
    return items


def parse_pdf(path: str) -> List[Item]:
    """综合解析 PDF：优先表格，再补充纯文本条目，去重"""
    items = extract_pdf_tables(path)
    text_items = extract_pdf_text_items(path)

    def signature(it):
        # 去重键不含 key：同一柜子在不同版式下 key 写法可能不同（如“A-01 上柜” vs “A-01”），
        # 但尺寸/颜色/基材组合相同，视为同一项。
        core = (it.size_norm, it.color_norm, it.material_norm)
        if any(core):
            return core
        return ("key", norm_key(it.key))

    seen = {signature(it) for it in items}
    for it in text_items:
        if signature(it) not in seen:
            items.append(it)
            seen.add(signature(it))
    # 重新编号
    for i, it in enumerate(items, 1):
        it.line_no = it.line_no or i
    return items


# ----------------------------------------------------------------------------
# 报价表格解析 (xlsx / xls / csv)
# ----------------------------------------------------------------------------
def parse_sheet(path: str) -> List[Item]:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".csv", ".txt"):
        df = pd.read_csv(path, header=None, dtype=str, engine="python", encoding="utf-8", on_bad_lines="skip")
    else:
        df = pd.read_excel(path, header=None, dtype=str)

    df = df.dropna(how="all").dropna(axis=1, how="all")
    if df.empty:
        return []

    # 找表头行：前 10 行里可识别字段最多的行
    header_idx, best_score = 0, -1
    for i in range(min(10, len(df))):
        score = sum(1 for c in df.iloc[i].tolist() if guess_field(c))
        if score > best_score:
            best_score, header_idx = score, i

    header = [clean_text(c) for c in df.iloc[header_idx].tolist()]
    col_types = [guess_field(h) for h in header]

    items = []
    for ri in range(header_idx + 1, len(df)):
        vals = [clean_text(c) for c in df.iloc[ri].tolist()]
        rec = {"key": "", "size": "", "color": "", "material": ""}
        for ci, ct in enumerate(col_types):
            if ct and ci < len(vals):
                rec[ct] = (rec[ct] + " " + vals[ci]).strip()
        if any(rec.values()):
            items.append(build_item(
                key=rec["key"], size=rec["size"], color=rec["color"],
                material=rec["material"], source="sheet", line_no=ri + 1,
                raw_text=" | ".join(v for v in vals if v),
            ))
    return items


# ----------------------------------------------------------------------------
# 匹配 + 对比
# ----------------------------------------------------------------------------
def field_pair(pdf_val, sheet_val, field_name):
    p = pdf_val if isinstance(pdf_val, str) else str(pdf_val)
    s = sheet_val if isinstance(sheet_val, str) else str(sheet_val)
    equal = norm_key(p) == norm_key(s) if field_name == "key" else (p.strip() == s.strip())
    return {"pdf": p, "sheet": s, "equal": equal}


def match_and_compare(pdf_items: List[Item], sheet_items: List[Item]) -> List[CompareResult]:
    results = []
    used_sheet = set()

    def display_key(it):
        return it.key or (it.raw_text[:20] if it.raw_text else "未命名项")

    # 第一遍：按 key 精确/模糊匹配
    for p in pdf_items:
        pk = norm_key(p.key)
        best_idx, best_score = None, 0.0
        if pk:
            for si, s in enumerate(sheet_items):
                if si in used_sheet:
                    continue
                sk = norm_key(s.key)
                if not sk:
                    continue
                if pk == sk:
                    best_idx, best_score = si, 1.0
                    break
                score = difflib.SequenceMatcher(None, pk, sk).ratio()
                if score > best_score and score >= 0.6:
                    best_idx, best_score = si, score
        if best_idx is not None:
            used_sheet.add(best_idx)
            results.append(_compare_pair(p, sheet_items[best_idx], display_key(p)))

    # 第二遍：未匹配的 PDF 项，按尺寸匹配
    matched_pdf_keys = {id(r) for r in results}
    for p in pdf_items:
        if p.size_norm and not any(r.pdf_item and r.pdf_item.get("_id") == id(p) for r in results):
            best_idx, best_score = None, 0.0
            for si, s in enumerate(sheet_items):
                if si in used_sheet:
                    continue
                if not s.size_norm:
                    continue
                if p.size_norm == s.size_norm:
                    best_idx, best_score = si, 1.0
                    break
                score = difflib.SequenceMatcher(None, p.size_norm, s.size_norm).ratio()
                if score > best_score and score >= 0.75:
                    best_idx, best_score = si, score
            if best_idx is not None:
                used_sheet.add(best_idx)
                results.append(_compare_pair(p, sheet_items[best_idx], display_key(p)))

    # 只在 PDF 出现
    for p in pdf_items:
        if not any(r.pdf_item and r.pdf_item.get("_id") == id(p) for r in results):
            results.append(CompareResult(
                key=display_key(p), status="only_pdf", pdf_item=_item_dict(p)
            ))

    # 只在报价表出现
    for si, s in enumerate(sheet_items):
        if si not in used_sheet:
            results.append(CompareResult(
                key=(s.key or s.raw_text[:20] or "未命名项"), status="only_sheet",
                sheet_item=_item_dict(s)
            ))

    # 判定总体 status
    for r in results:
        if r.status in ("match", "diff"):
            has_diff = any(not f.get("equal", True) for f in r.fields.values())
            r.status = "diff" if has_diff else "match_ok"
    return results


def _item_dict(it: Item) -> dict:
    d = it.to_dict()
    d["_id"] = id(it)
    d["display"] = it.key or it.raw_text[:30] or "未命名项"
    return d


def _compare_pair(p: Item, s: Item, key: str) -> CompareResult:
    fields = {
        "size": field_pair(p.size_norm or p.size_raw, s.size_norm or s.size_raw, "size"),
        "color": field_pair(p.color_norm or p.color_raw, s.color_norm or s.color_raw, "color"),
        "material": field_pair(p.material_norm or p.material_raw, s.material_norm or s.material_raw, "material"),
    }
    return CompareResult(
        key=key, status="match", fields=fields,
        pdf_item=_item_dict(p), sheet_item=_item_dict(s),
    )


def result_to_dict(r: CompareResult) -> dict:
    return {
        "key": r.key,
        "status": r.status,
        "fields": r.fields,
        "pdf_item": r.pdf_item,
        "sheet_item": r.sheet_item,
    }


# ----------------------------------------------------------------------------
# 汇总统计
# ----------------------------------------------------------------------------
def summarize(results: List[CompareResult]) -> dict:
    c = {"total": len(results), "match_ok": 0, "diff": 0, "only_pdf": 0, "only_sheet": 0}
    for r in results:
        c[r.status] = c.get(r.status, 0) + 1
    return c


if __name__ == "__main__":
    import sys
    pdf_path, sheet_path = sys.argv[1], sys.argv[2]
    pitems = parse_pdf(pdf_path)
    sitems = parse_sheet(sheet_path)
    print("PDF items:", len(pitems))
    for it in pitems:
        print("  ", it.to_dict())
    print("Sheet items:", len(sitems))
    for it in sitems:
        print("  ", it.to_dict())
    res = match_and_compare(pitems, sitems)
    print("Summary:", summarize(res))
    for r in res:
        print(json.dumps(result_to_dict(r), ensure_ascii=False))
