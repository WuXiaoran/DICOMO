# -*- coding: utf-8 -*-
"""组合工作台分析引擎：从草图/图片/CAD 标注中识别柜体构成元素、尺寸、颜色、基材，按空间整理成清单。

注意：本模块基于“图上的文字标注”识别（OCR / CAD 文字），不是视觉物体检测。
效果图/草图里若没有写文字标注，只能靠界面上手动勾选补充。
"""
import os
import re
import unicodedata

import size_extract
import core

# 元素关键词：命中图上的文字标注即认为该空间/柜体含此构件
ELEMENT_KEYWORDS = {
    "柜体": ["柜体", "柜身", "箱体", "柜子", "橱柜", "衣柜", "整体柜", "柜"],
    "柜门": ["柜门", "门板", "门扇", "柜门板", "橱柜门", "开门", "翻门"],
    "门铰": ["门铰", "铰链", "合页", "铰杯", "hinge", "阻尼铰"],
    "抽屉": ["抽屉", "抽屉柜", "抽面", "抽斗", "拉篮", "drawer"],
    "导轨": ["导轨", "滑轨", "轨道", "三节轨", "托底轨", "抽屉轨", "钢珠轨", "rail"],
    "衣通": ["衣通", "挂衣杆", "挂衣棍", "衣杆", "挂杆", "晾衣杆", "hang rod", "clothes rail"],
    "灯带": ["灯带", "灯条", "led灯", "led带", "灯带槽", "线性灯", "灯槽"],
    "电源适配器": ["电源适配器", "适配器", "变压器", "电源", "驱动电源", "电源盒", "adapter"],
    "灯带开关": ["灯带开关", "开关", "触控开关", "触摸开关", "感应开关", "手扫开关", "switch"],
    "圆弧板": ["圆弧板", "弧形板", "圆弧", "弧形", "r角", "圆角板", "弧形柜"],
    "异形件": ["异形件", "异形", "非标", "特殊件", "异型", "定制件", "斜切"],
}

# 颜色/基材同义词直接复用主引擎，这里做“文字扫描”版
COLOR_WORDS = []
for kws, _std in core.COLOR_RULES:
    COLOR_WORDS.extend(kws)
MATERIAL_WORDS = []
for kws, _std in core.MATERIAL_RULES:
    MATERIAL_WORDS.extend(kws)

# 空间命名：优先文件名，其次文字内容
SPACE_NAMES = size_extract.SPACE_ORDER
SPACE_HINTS = {}
for sp, kws in size_extract.SPACE_RULES:
    SPACE_HINTS[sp] = kws


def clean_text(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    return re.sub(r"\s+", " ", s.replace("\u3000", " ").replace("\xa0", " ")).strip()


def detect_elements(text: str) -> dict:
    """从文字标注里识别含哪些构件，返回 {元素: 命中词(或'')}"""
    t = clean_text(text).lower()
    found = {}
    for elem, kws in ELEMENT_KEYWORDS.items():
        hit = ""
        for kw in kws:
            if kw.lower() in t:
                hit = kw
                break
        found[elem] = hit
    return found


# ---------------- 业务联动规则 ----------------
# 每条规则：(触发元素或空间, 要补充的元素列表, 联动说明)
# 按"有 A 必有 B"的行业经验设定，补充项仅作提示，数量/是否保留由用户在表格核对。
LINKAGE_RULES = [
    # 柜子是主体：有柜体就按行业惯例配柜门与门铰（图片常只标尺寸、不写构件字样）
    ("柜体", ["柜门", "门铰"], "柜子通常含柜体、柜门与门铰，已自动补充，请核对门板面积与门铰数量"),
    ("抽屉", ["导轨"], "有“抽屉”必有“导轨”，已自动补充导轨，请核对数量"),
    ("灯带", ["电源适配器", "灯带开关"], "有“灯带”需配“电源适配器”和“开关”，已自动补充，请核对数量"),
    # 空间级规则：空间名命中时触发（sp: 前缀表示按空间判断）
    ("sp:衣帽间", ["衣通"], "“衣柜/衣帽间”通常配“衣通（挂衣杆）”，已自动补充，请核对长度与数量"),
    ("sp:餐厅", ["灯带"], "“餐边柜”通常配“灯带”，已自动补充，请核对长度与数量"),
]

# 规则传导的最大轮数，防止循环依赖
LINKAGE_MAX_ROUNDS = 5


# 空间级规则的柜型关键词：命中空间名/文件名/文字任一即触发
SPACE_TRIGGER_KEYWORDS = {
    "衣帽间": ("衣柜", "衣帽间", "步入式", "wardrobe"),
    "餐厅": ("餐边柜", "餐边", "酒柜", "sideboard"),
}


def apply_linkages(elems: dict, space: str = "", context: str = "") -> tuple:
    """按业务规则补充构件，返回 (更新后的elems, 联动说明列表)。

    规则可链式传导：例如餐边柜 → 补灯带 → 再补电源适配器/开关。
    每一轮把新补充的元素重新作为触发条件，直到没有新增或达到轮数上限。
    context 为“文件名+文字”的合并文本，用于识别空间名无法体现的柜型（如“主卧衣柜”）。
    """
    elems = dict(elems or {})
    notes = []
    ctx = clean_text(space) + " " + clean_text(context)
    changed_any = False

    def add(elem, note):
        nonlocal changed_any
        if not elems.get(elem):
            elems[elem] = "联动(自动补充)"
            if note and note not in notes:
                notes.append(note)
            changed_any = True

    for _ in range(LINKAGE_MAX_ROUNDS):
        changed_any = False
        for trigger, adds, note in LINKAGE_RULES:
            if trigger.startswith("sp:"):
                kws = SPACE_TRIGGER_KEYWORDS.get(trigger[3:], (trigger[3:],))
                active = any(k in ctx for k in kws)
            else:
                active = bool(elems.get(trigger))
            if active:
                for elem in adds:
                    add(elem, note)
        if not changed_any:
            break
    return elems, notes


def detect_color_material(text: str) -> dict:
    """从文字里扫描颜色、基材，返回归一化后的值（可能为空）"""
    t = clean_text(text)
    color = core.norm_color(t) if any(k in t for k in COLOR_WORDS) else ""
    material = core.norm_material(t) if any(k in t for k in MATERIAL_WORDS) else ""
    # 若归一化函数对整句无能为力，退回逐词命中原始词
    if not color:
        for kw in COLOR_WORDS:
            if kw and kw in t:
                color = kw
                break
    if not material:
        for kw in MATERIAL_WORDS:
            if kw and kw in t:
                material = kw
                break
    return {"color": color, "material": material}


def name_space(filename: str, text: str, index: int = 0) -> str:
    """给这份文件起一个空间名：文件名优先，其次文字标注，兜底按序号"""
    fn = clean_text(filename)
    fn = re.sub(r"\.[a-zA-Z0-9]{2,5}$", "", fn)
    sp = size_extract.guess_space(fn, text)
    if sp != "其他":
        return sp
    # 文字里再找一次空间关键词
    for space, kws in SPACE_HINTS.items():
        for kw in kws:
            if kw in clean_text(text):
                return space
    # 文件名里的柜名作为空间名（如"电视柜"→电视柜）
    m = re.search(r"(电视柜|衣柜|橱柜|书柜|鞋柜|浴室柜|阳台柜|餐边柜|酒柜|书桌|玄关柜|床头柜)", fn)
    if m:
        return m.group(1)
    return f"空间{index + 1}" if index else "未命名"


def build_entry(filename: str, ocr_text: str, dims: dict, confidence: str,
                source: str, index: int, filetype: str = "图片") -> dict:
    """把一份文件的分析结果整理成工作台的一行分列数据"""
    text = ocr_text or ""
    elems = detect_elements(text)
    cm = detect_color_material(text)
    space = name_space(filename, text, index)
    # 业务联动：抽屉→导轨、灯带→电源适配器+开关、衣柜→衣通、餐边柜→灯带（链式传导）
    elems, linkage_notes = apply_linkages(elems, space, filename + " " + text)
    w = dims.get("width")
    h = dims.get("height")
    d = dims.get("depth")

    def v(x):
        if x is None:
            return ""
        return str(int(x)) if float(x) == int(x) else str(round(x, 1))

    # 柜名：去掉扩展名与空间词后的文件名
    base = re.sub(r"\.[a-zA-Z0-9]{2,5}$", "", clean_text(filename))
    cabinet = base
    for sp in SPACE_NAMES:
        cabinet = cabinet.replace(sp, "")
    for kw in ["柜体", "尺寸图", "效果图", "草图", "CAD"]:
        cabinet = cabinet.replace(kw, "")
    cabinet = cabinet.strip(" -_()（）") or "柜体"

    return {
        "id": f"row_{index}",
        "filename": filename,
        "filetype": filetype,
        "space": space,
        "cabinet": cabinet,
        "width": v(w), "height": v(h), "depth": v(d),
        "color": cm["color"],
        "material": cm["material"],
        "elements": elems,           # 检测到的元素（含命中词）
        "linkage_notes": linkage_notes,  # 业务联动提示（如抽屉→导轨）
        "manual_elements": {},       # 前端手动勾选的元素
        "confidence": confidence,
        "source": source,
        "ocr_text": text,
        "note": "",
        "image": "",                 # 前端填入本地图片 dataURL，用于导出时嵌图
    }


if __name__ == "__main__":
    tests = [
        ("客厅电视柜.png", "宽1800 高450 深400 柜体 柜门 门铰 灯带 电源适配器 灯带开关 圆弧板 暖白色 颗粒板"),
        ("主卧衣柜草图.jpg", "W2000 H2400 D600 衣柜 门板 铰链 木纹色 多层板"),
        ("卫生间浴室柜.dxf", "宽900 高800 深500 浴室柜 异形件 弧形板"),
        ("主卧衣柜.jpg", "高2400 衣柜 门板 抽屉"),
        ("餐厅餐边柜.png", "宽1600 餐边柜 柜门 灯带"),
    ]
    for i, (fn, tx) in enumerate(tests):
        r = build_entry(fn, tx, {"width": 600, "height": 2000, "depth": 400}, "high", "测试", i)
        print(fn, "->", r["space"], r["cabinet"], r["width"], r["height"], r["depth"])
        print("  元素:", {k: v for k, v in r["elements"].items() if v})
        print("  颜色/基材:", r["color"], r["material"])
        print("  联动:", r["linkage_notes"])
