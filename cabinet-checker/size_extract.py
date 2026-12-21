# -*- coding: utf-8 -*-
"""柜体尺寸提取引擎
从图片 OCR 文字 / DXF 标注文字中识别 宽(W)、高(H)、深(D)，
归一化后生成多种可复制的文本格式。
"""
import re
import unicodedata
from typing import List, Dict, Tuple


# 宽/高/深 的中文与英文别名（用于识别标签）
LABELS = {
    "width": ["宽", "宽度", "面宽", "横宽", "柜宽", "外宽", "w", "width", "wide"],
    "height": ["高", "高度", "总高", "柜高", "外高", "立高", "h", "height", "high"],
    "depth": ["深", "深度", "进深", "柜深", "外深", "厚", "厚度", "d", "depth", "deep"],
}

# 常见进深值（用于无标签时辅助判断）
COMMON_DEPTHS = {300, 320, 350, 380, 400, 420, 450, 480, 500, 550, 600}


def clean(s: str) -> str:
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", s).strip()


def find_label_before(text: str, pos: int) -> str:
    """看数字前面紧邻的文字里有没有宽/高/深标签，返回 width/height/depth 或空。
    单字母 W/H/D 必须独立，避免把乱码里的 'x2090' 之类误判成带标签。"""
    prefix = text[max(0, pos - 12):pos].lower()
    for dim, names in LABELS.items():
        for nm in names:
            if not nm:
                continue
            if len(nm) == 1 and nm.isascii() and nm.isalpha():
                if re.search(r"(?<![a-z0-9])" + re.escape(nm) + r"(?![a-z0-9])", prefix):
                    return dim
            elif nm in prefix:
                return dim
    return ""


UNIT_PAT = r"\s*(mm|cm|m|毫米|厘米|米)?"
# 单字母标签 W/H/D 必须独立成词（前面不能是字母/数字），否则 OCR 乱码里的
# "GD\n8" 会被当成深 8、"190388" 会被当成高。中文标签不受此限。
def _label_pattern(nm: str) -> str:
    core = re.escape(nm) + r"[\s:：=]*?(\d+(?:\.\d+)?)" + UNIT_PAT
    if len(nm) == 1 and nm.isascii() and nm.isalpha():
        return r"(?<![A-Za-z0-9])" + core
    return core

def _unit_to_mm(val: float, unit: str) -> float:
    u = (unit or "").lower()
    if u in ("cm", "厘米"):
        return val * 10
    if u in ("m", "米"):
        return val * 1000
    return val  # mm/毫米/无单位一律按 mm

def extract_labeled(text: str) -> Dict[str, float]:
    """提取带明确标签的尺寸，如 '宽600' '高 2000mm' 'W:600'"""
    result = {}
    for dim, names in LABELS.items():
        for nm in names:
            if not nm:
                continue
            for m in re.finditer(_label_pattern(nm), text, re.IGNORECASE):
                val = _unit_to_mm(float(m.group(1)), m.group(2))
                # 柜体尺寸不会小于 100mm；18mm 板厚、单 digit 乱码一律排除
                if val < 100:
                    continue
                if dim not in result:
                    result[dim] = val
    return result


def extract_labeled_all(text: str) -> dict:
    """返回每个维度**所有**带标签的数值（统一 mm 口径），用于识别第二组标注（如柜门尺寸）。
    与 extract_labeled 用同一套标签/单位规则，只是不取首个而取全部。
    """
    out = {"width": [], "height": [], "depth": []}
    for dim, names in LABELS.items():
        for nm in names:
            for m in re.finditer(_label_pattern(nm), text, re.IGNORECASE):
                v = _unit_to_mm(float(m.group(1)), m.group(2))
                if 100 <= v <= 6000 and v not in out[dim]:
                    out[dim].append(v)
    return out


def extract_all_numbers(text: str) -> List[Tuple[float, int]]:
    """提取所有数字及其位置。
    柜体尺寸合理区间 100~6000mm：排除 18 板厚、序号，也排除手机状态栏时间
    （19:03→1903/190388）这类明显异常值——它们会让'取最大数字'完全跑偏。
    """
    out = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)", text):
        v = float(m.group(1))
        if 100 <= v <= 6000:
            out.append((v, m.start()))
    return out


def extract_product(text: str) -> List[float]:
    """提取形如 600*400*2000 / 600×400×2000 / 600x400x2000 的连写尺寸，统一为 mm 口径。
    三个数都 <20 时视为米口径（如 1.9*0.6*2.4），乘 1000 转成 mm。
    """
    m = re.search(r"(\d+(?:\.\d+)?)\s*[*x×✕＊]\s*(\d+(?:\.\d+)?)\s*[*x×✕＊]\s*(\d+(?:\.\d+)?)", text)
    if m:
        vals = [float(m.group(1)), float(m.group(2)), float(m.group(3))]
        if all(v < 20 for v in vals):
            vals = [v * 1000 for v in vals]
        return vals
    return []


def extract_unit_numbers(text: str) -> List[float]:
    """提取带单位但无「宽/高/深」标签的裸数字（如 1.9m 0.6m 2.4m），统一为 mm 口径。"""
    out = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(mm|cm|m|毫米|厘米|米)", text, re.IGNORECASE):
        v = float(m.group(1))
        u = (m.group(2) or "").lower()
        if u in ("cm", "厘米"):
            v *= 10
        elif u in ("m", "米"):
            v *= 1000
        if 30 <= v <= 5000:
            out.append(v)
    return out


def infer_dimensions(text: str) -> Dict:
    """
    主入口：从文字中推断 宽/高/深。
    返回 {"width":..,"height":..,"depth":..,"source":..,"raw_text":..,"confidence":..}
    """
    text = clean(text)
    dims = {"width": None, "height": None, "depth": None}

    # 1) 优先连写尺寸 600*400*2000 —— 顺序一般是 宽*深*高
    prod = extract_product(text)
    if prod:
        dims["width"], dims["depth"], dims["height"] = prod
        src = "连写尺寸(宽*深*高)"

    # 2) 带标签尺寸
    labeled = extract_labeled(text)
    for k, v in labeled.items():
        if dims[k] is None:
            dims[k] = v
    if labeled and any(v is not None for v in dims.values()):
        src = src + " + 标签" if prod else "文字标签"

    # 3) 剩下的用位置+数值规律补齐
    nums = extract_all_numbers(text)
    # 已被标签/连写用到的数值，允许重复用（不同标注位置），这里主要补缺失维度
    if dims["height"] is None or dims["width"] is None or dims["depth"] is None:
        # 未被标签直接相邻捕获的数字
        for val, pos in nums:
            lab = find_label_before(text, pos)
            if lab and dims[lab] is None:
                dims[lab] = val

    # 3.5) 带单位的裸数字（如 1.9m 0.6m 2.4m）：一个维度都没解析到时，
    #      统一换算成 mm 后按 大=高、中=宽、小=深 归位
    if not any(v is not None for v in dims.values()):
        un = extract_unit_numbers(text)
        if len(un) >= 3:
            s = sorted(set(un), reverse=True)
            dims["height"], dims["width"], dims["depth"] = s[0], s[1], s[2]
            src = "带单位数值(米/cm→mm)"

    # 4) 仍缺失时，用纯数值规律推断（取最大的三个不同值）
    missing = [k for k in dims if dims[k] is None]
    if missing:
        uniq = sorted({int(v) for v, _ in nums}, reverse=True)
        # 去掉已被使用的
        used = {int(v) for v in dims.values() if v is not None}
        cand = [v for v in uniq if v not in used]
        if len(missing) == 1:
            k = missing[0]
            if cand:
                dims[k] = float(cand[0])
        elif len(missing) >= 2 and len(cand) >= 2:
            # 大的当高，小的当深/宽
            dims["height"] = dims["height"] or float(cand[0])
            dims["width"] = dims["width"] or float(cand[1])
            if len(cand) >= 3:
                dims["depth"] = dims["depth"] or float(cand[2])

    # 5) 若只有两个值且没标签：大概率是 宽×高 或 宽×深，按大小 大=高 小=宽
    provided = sum(1 for v in dims.values() if v is not None)
    if provided == 2 and dims["depth"] is None and len(nums) >= 2:
        pass  # 保持现状，不强塞

    # 置信度
    filled = sum(1 for v in dims.values() if v is not None)
    if filled == 3 and (labeled or prod):
        conf = "high"
    elif filled == 3:
        conf = "medium"
    elif filled == 2:
        conf = "low"
    else:
        conf = "none"

    return {
        "width": dims["width"],
        "height": dims["height"],
        "depth": dims["depth"],
        "source": src if 'src' in dir() else ("文字标签" if labeled else "数值推断"),
        "confidence": conf,
        "raw_text": text,
    }


# ---------------- 按主体拆分尺寸（柜体 / 柜门）----------------
# 主体关键词：命中后，其后的文字归该主体，直到下一个主体关键词为止
SUBJECT_PATTERNS = {
    "cabinet": ["柜体", "柜身", "箱体", "柜子", "柜宽", "柜高", "柜深", "cabinet", "body"],
    "door": ["柜门", "门板", "门扇", "单扇", "门宽", "门高", "开门", "翻门", "door", "shutter"],
}


def repair_ocr_text(text):
    """修正 OCR 对尺寸标注的常见误读，返回 (修正后文本, 说明列表)。

    只处理极明确的模式（「深」被读成 7、进深多读一位），其余原样返回；
    修正属于推断而非事实，说明会带进诊断区提示人工核对。
    """
    t = clean(text)
    notes = []
    # 1) 「深」被误读成 7，后面又跟着真的「深」：7深600 → 深600
    t2 = re.sub(r"7\s*(?=(深|厚|进深|D))", "", t, flags=re.IGNORECASE)
    if t2 != t:
        notes.append("疑似 OCR 把「深」误读为「7」，已修正，请核对")
        t = t2
    # 2) 「深600」被读成「7600」：4 位且以 7 开头、去掉首位后落在常见进深区间
    def _fix(m):
        v = int(m.group(1))
        cand = v % 1000
        if 250 <= cand <= 900:
            notes.append(f"疑似 OCR 把「深{cand}」误读成「{v}」，已修正为 深{cand}，请核对")
            return f"深{cand}"
        return m.group(0)
    t = re.sub(r"(?<!\d)(7\d{3})(?!\d)", _fix, t)
    return t, notes


def infer_subject_dimensions(text):
    """从标注文字里分别解析「柜体尺寸」与「柜门尺寸」。

    支持（单位默认 mm）：
        柜体 W1800 D600 H2400 柜门 W450 H2300
        柜体 1800*600*2400 门板 450*2300
        柜门宽450高2300
    返回 {"cabinet":{w,h,d} 或 None, "door":{w,h} 或 None}
    无主体分段时 cabinet 取全局推断、door 为 None（保持旧行为，柜门回退柜体尺寸）。
    """
    t = clean(text)
    hits = []
    for subj, kws in SUBJECT_PATTERNS.items():
        for kw in kws:
            for m in re.finditer(re.escape(kw), t, re.IGNORECASE):
                hits.append((m.start(), m.end(), subj))
    hits.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    # 去掉同一位置上被更长关键词覆盖的短命中
    filtered = []
    last_end = -1
    for s, e, subj in hits:
        if s < last_end:
            continue
        filtered.append((s, e, subj))
        last_end = e
    result = {"cabinet": None, "door": None}
    for i, (s, e, subj) in enumerate(filtered):
        end = filtered[i + 1][0] if i + 1 < len(filtered) else len(t)
        d = infer_dimensions(t[e:end])
        filled = {k: d[k] for k in ("width", "height", "depth") if d[k] is not None}
        if not filled:
            continue
        if result[subj] is None:
            result[subj] = filled
        else:
            for k, v in filled.items():
                if result[subj].get(k) is None:
                    result[subj][k] = v
    if result["cabinet"] is None:
        # 全局推断只看柜门标注之前的部分，避免把柜门尺寸误当成柜体尺寸
        first_door = next((s for s, e, subj in filtered if subj == "door"), len(t))
        g = infer_dimensions(t[:first_door])
        result["cabinet"] = {k: g[k] for k in ("width", "height", "depth") if g[k] is not None} or None
    if result["door"] is None and result["cabinet"]:
        # 兜底：柜门字样被 OCR 读丢时，柜体段之后若还有一组明显不同的宽/高，
        # 按柜门尺寸推断（诊断区会标明是推断，需人工核对）
        cab_end = next((e for s, e, subj in filtered if subj == "cabinet"), 0)
        tail = t[cab_end:]
        # 用与 extract_labeled 一致的单位换算收集全部标签数值，避免把 1.9m 的 1.9 误当第二组门尺寸
        vals = extract_labeled_all(tail)
        cw, ch = result["cabinet"].get("width"), result["cabinet"].get("height")
        dw = next((v for v in vals["width"] if v != cw), None)
        dh = next((v for v in vals["height"] if v != ch), None)
        # 柜门宽应明显小于柜体宽（≤80%），高略小（≤98%）；
        # 避免把 2090/2093 这种只差几毫米的重复总宽标注误判为柜门尺寸
        if dw and dh and dw >= 100 and dh >= 100 and dw <= (cw or 0) * 0.8 and dh <= (ch or 0) * 0.98:
            result["door"] = {"width": dw, "height": dh}
    return result


def mm_to_m(v):
    """统一换算入口：图纸 mm 口径数值 → 报价表格用的米。
    报价器内部 width/height/depth 一律用米；所有来源在此一处换算，避免重复除 1000。
    """
    if v is None:
        return 0
    try:
        return round(float(v) / 1000.0, 4)
    except (TypeError, ValueError):
        return 0


def fmt_mm_to_m(v):
    """把 mm 数值格式化为 '1900mm→1.9m'，供诊断区展示换算过程。"""
    if v is None:
        return ""
    return f"{fmt_val(v)}mm→{mm_to_m(v):g}m"


def fmt_val(v):
    if v is None:
        return ""
    return str(int(v)) if float(v) == int(v) else str(round(v, 1))


def build_formats(dims: Dict) -> List[Dict[str, str]]:
    """生成多种可复制文本格式"""
    w, h, d = fmt_val(dims.get("width")), fmt_val(dims.get("height")), fmt_val(dims.get("depth"))
    formats = []

    def add(name, text):
        if text and text.strip():
            formats.append({"name": name, "text": text})

    # 用户最关心的：高度、宽度
    if h:
        add("高度", f"高度 {h} mm")
    if w:
        add("宽度", f"宽度 {w} mm")
    if d:
        add("深度", f"深度 {d} mm")

    if w and h and d:
        add("宽深高（*）", f"{w}*{d}*{h}")
        add("宽深高（×）", f"{w}×{d}×{h}")
        add("W/D/H", f"W{w} D{d} H{h}")
        add("中文完整", f"宽{w}mm × 深{d}mm × 高{h}mm")
        add("高宽深", f"高{h} 宽{w} 深{d}")
    elif w and h:
        add("宽高（*）", f"{w}*{h}")
        add("宽高（×）", f"{w}×{h}")
        add("W/H", f"W{w} H{h}")
        add("中文完整", f"宽{w}mm × 高{h}mm")

    # 纯数值串
    vals = [v for v in (w, d, h) if v]
    if len(vals) >= 2:
        add("纯数字", " ".join(vals))
    return formats


# ---------------- 空间分类 ----------------
# 展示顺序（按家装动线）
SPACE_ORDER = ["玄关", "客厅", "餐厅", "厨房", "主卧", "次卧", "儿童房",
               "书房", "衣帽间", "卫生间", "阳台", "其他"]

# 关键词 → 空间（越靠前优先级越高，避免"主卧衣柜"被判成衣帽间）
SPACE_RULES = [
    ("主卧", ["主卧", "主人房", "主卧室", "大床房"]),
    ("次卧", ["次卧", "客卧", "卧室", "老人房", "客房"]),
    ("儿童房", ["儿童房", "儿童", "男孩房", "女孩房", "青少年"]),
    ("书房", ["书房", "书桌", "书柜", "办公"]),
    ("厨房", ["厨房", "橱柜", "吊柜", "地柜", "灶台", "灶"]),
    ("卫生间", ["卫生间", "卫浴", "浴室", "洗手台", "镜柜", "洗漱", "马桶"]),
    # 阳台必须排在衣帽间前面：「洗衣柜」包含「衣柜」二字，否则会被误判成衣帽间
    ("阳台", ["阳台", "洗衣", "晾衣", "生活阳台"]),
    ("衣帽间", ["衣帽间", "衣柜", "步入式"]),
    ("客厅", ["客厅", "电视柜", "茶几", "沙发", "背景墙"]),
    ("餐厅", ["餐厅", "餐边柜", "酒柜", "餐桌", "吧台"]),
    ("玄关", ["玄关", "入户", "鞋柜", "门厅"]),
]


def guess_space(filename: str, text: str = "") -> str:
    """根据文件名优先、OCR 文字兜底，猜这张图属于哪个空间"""
    fn = clean(filename or "")
    fn = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", fn)  # 去扩展名
    tx = clean(text or "")
    for source in (fn, tx):
        if not source:
            continue
        for space, kws in SPACE_RULES:
            for kw in kws:
                if kw in source:
                    return space
    return "其他"


if __name__ == "__main__":
    tests = [
        "宽 600 mm\n高 2000 mm\n深400 mm",
        "W600 D400 H2000",
        "柜体尺寸 600*400*2000",
        "600×450×2200",
        "宽度600 高度2000",
    ]
    for t in tests:
        r = infer_dimensions(t)
        print("输入:", repr(t))
        print("  结果:", r["width"], r["height"], r["depth"], r["confidence"], r["source"])
        print("  格式:", [f["text"] for f in build_formats(r)])
