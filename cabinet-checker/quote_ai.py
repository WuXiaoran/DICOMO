# -*- coding: utf-8 -*-
"""智能报价识别：草图/图片/CAD/效果图链接 → 识别空间/尺寸/构件 → 生成报价器 rooms 结构。

复用 ocr_extract（OCR/DXF）、size_extract（空间）、studio（构件/颜色/基材）的能力。
输出单位：米（报价器内部 width/height/depth 用米，数量=面积或长度）。
"""
import os
import io
import re
import unicodedata
import ipaddress
from urllib.parse import urlparse

import requests

import ocr_extract
import size_extract
import studio

# 构件 → 报价器小项名 / 计价方式 / 尺寸取值规则
# method: projection(投影m²) / unfold(展开m²) / piece(个) / meter(米)
# 名称与前端「小项价格预设」严格一致，确保识别后价格能自动同步。
# alt：按识别到的基材自动细分（柜体/柜门多材质）。
ELEMENT_TO_ITEM = {
    "柜体":       {"name": "柜体（颗粒板）", "method": "projection", "dim": "wh",
                   "alt": {"多层": "柜体（多层板）"}},
    "柜门":       {"name": "柜门（颗粒板）", "method": "unfold",     "dim": "wh",
                   "alt": {"欧松": "柜门（欧松板）"}},
    "门铰":       {"name": "标配门铰",       "method": "piece",      "dim": "qty"},
    "抽屉":       {"name": "抽屉",           "method": "piece",      "dim": "qty"},
    "导轨":       {"name": "普通标配导轨",   "method": "piece",      "dim": "qty"},
    "衣通":       {"name": "衣通",           "method": "meter",      "dim": "w"},
    "灯带":       {"name": "灯带",           "method": "meter",      "dim": "w"},
    "电源适配器": {"name": "电源适配器",     "method": "piece",      "dim": "qty"},
    "灯带开关":   {"name": "触摸开关",       "method": "piece",      "dim": "qty"},
    "圆弧板":     {"name": "圆弧门",         "method": "unfold",     "dim": "wh"},
    "异形件":     {"name": "异形件",         "method": "piece",      "dim": "qty"},
}

# 默认单价（与报价器 DEFAULT_PRESETS 保持一致；识别后前端会用预设覆盖，此处为兜底）
DEFAULT_PRICES = {
    "柜体（颗粒板）": 260, "柜体（多层板）": 360,
    "柜门（颗粒板）": 89,  "柜门（欧松板）": 109,
    "柜体（PET）": 168,    "柜体（进口PET）": 238,
    "柜体（吸塑）": 280,   "柜体（烤漆）": 369, "玻璃铝框门": 298,
    "标配门铰": 4.9, "科尔门铰": 6.8, "海蒂诗门铰（8848i）": 10,
    "抽屉": 70, "圆弧门": 468, "普通标配导轨": 14,
    "衣通": 60, "灯带": 44, "电源适配器": 96, "触摸开关": 48,
    "异形件": 0,
    # 空间描述可能选到的新材质变体：用户价目表未定价时先置 0，由用户到预设里补价
    "柜门（烤漆）": 0, "柜门（吸塑）": 0, "柜门（PET）": 0,
    "柜门（进口PET）": 0, "柜门（多层板）": 0,
}

# 同类主体项（多材质/多品牌变体）：同一空间内互斥，只保留一个，避免重复计价
ITEM_FAMILIES = {
    "柜体": ["柜体（颗粒板）", "柜体（多层板）", "柜体（PET）", "柜体（进口PET）",
             "柜体（吸塑）", "柜体（烤漆）"],
    "柜门": ["柜门（颗粒板）", "柜门（欧松板）", "柜门（烤漆）", "柜门（吸塑）",
             "柜门（PET）", "柜门（进口PET）", "柜门（多层板）", "玻璃铝框门", "圆弧门"],
    "门铰": ["标配门铰", "科尔门铰", "海蒂诗门铰（8848i）"],
}
ITEM_FAMILY_OF = {name: fam for fam, names in ITEM_FAMILIES.items() for name in names}

# ---------- 图片单位 ----------
# 图纸裸数字按所选单位解释，先归一到 mm 口径，再由 mm_to_m() 统一换算成米写入表格。
UNIT_FACTORS = {"mm": 1, "cm": 10, "m": 1000}
UNIT_LABELS = {"mm": "毫米(mm)", "cm": "厘米(cm)", "m": "米(m)"}
_EXPLICIT_UNIT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:mm|cm|m|毫米|厘米|米|㎜|㎝)", re.I)


def _fmt_num(v):
    """诊断展示用：保留小数精度，不四舍五入到 1 位。"""
    try:
        return "%g" % float(v)
    except (TypeError, ValueError):
        return str(v)


def _scale_bare_numbers(text, factor):
    """把文本里的裸数字按 factor 放大，用于把 cm/m 口径图纸归一到 mm 口径。

    只在「图上无显式单位」时调用；构件/颜色/基材是中文词，数字变化不影响其识别。
    """
    if factor == 1 or not text:
        return text

    def repl(m):
        try:
            return "%g" % (float(m.group(0)) * factor)
        except ValueError:
            return m.group(0)
    return re.sub(r"\d+(?:\.\d+)?", repl, text)

ALLOWED_IMG_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}

# 家用柜体常见尺寸上限（mm）。识别结果明显超出时提示人工核对/更改。
SIZE_LIMITS = {"width": (3600, "宽"), "height": (2800, "高"), "depth": (900, "深")}


def check_size_plausibility(dim_mm: dict) -> list:
    """检查识别/矫正后的柜体尺寸是否明显偏大、不符合现实家用柜尺寸。
    返回警告文本列表；为空表示正常。
    """
    warns = []
    for dim, (limit, label) in SIZE_LIMITS.items():
        v = (dim_mm or {}).get(dim)
        try:
            v = float(v) if v is not None else 0
        except Exception:
            continue
        if v <= 0:
            continue
        if v > limit * 3:
            warns.append(f"{label} {int(v)}mm 明显偏大（疑似单位或多读一位，可能应为 {int(v/10)}mm），请人工核对更改")
        elif v > limit:
            warns.append(f"{label} {int(v)}mm 超出常见家用柜范围（一般≤{limit}mm），请人工核对更改")
    return warns


def _is_safe_url(url: str) -> bool:
    """SSRF 基本防护：仅 http/https，禁止内网/回环地址"""
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            return False
        host = p.hostname or ""
        # 禁止 localhost / 内网 IP / 云元数据
        if host.lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0",
                            "metadata.google.internal", "169.254.169.254"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        except ValueError:
            pass  # 域名，允许（DNS 重新绑定风险由超时+大小限制缓解）
        return True
    except Exception:
        return False


def download_image(url: str, timeout=12) -> bytes:
    """下载效果图链接图片，限制大小与类型"""
    if not _is_safe_url(url):
        raise ValueError("链接不安全或格式不支持（仅允许公网 http/https 图片）")
    headers = {"User-Agent": "Mozilla/5.0 (compatible; CabinetQuoteAI/1.0)"}
    r = requests.get(url, headers=headers, timeout=timeout, stream=True,
                     allow_redirects=True)
    if r.status_code != 200:
        raise ValueError(f"下载失败 HTTP {r.status_code}")
    ctype = (r.headers.get("Content-Type") or "").lower()
    if not (ctype.startswith("image/") or "octet-stream" in ctype):
        raise ValueError("链接内容不是图片")
    buf = io.BytesIO()
    size = 0
    for chunk in r.iter_content(8192):
        size += len(chunk)
        if size > 12 * 1024 * 1024:
            raise ValueError("图片超过 12MB 限制")
        buf.write(chunk)
    return buf.getvalue()


def _mm_to_m(v):
    # 统一走 size_extract.mm_to_m：图纸 mm 口径 → 报价表格米，只换算一次
    return size_extract.mm_to_m(v)


def analyze_one(filename, data, index, prices=None, unit="mm"):
    """识别单个文件，返回 (room 或 None, 诊断dict)。

    unit：图片数值单位（mm/cm/m），裸数字按此归一到 mm 口径后再换算成米写入表格。
    """
    prices = _as_price_map(prices) or DEFAULT_PRICES
    ext = os.path.splitext(filename.lower())[1]
    try:
        if ext in ALLOWED_IMG_EXT:
            r = ocr_extract.ocr_image(data)
            ftype = "图片"
        elif ext == ".dxf":
            r = ocr_extract.parse_dxf(data)
            ftype = "CAD/DXF"
        elif ext == ".pdf":
            import fitz
            doc = fitz.open(stream=data, filetype="pdf")
            txt = "\n".join(p.get_text("text") for p in doc)
            doc.close()
            dims = size_extract.infer_dimensions(txt)
            r = {"ocr_text": txt, "dims": {k: dims[k] for k in ("width", "height", "depth")},
                 "confidence": dims["confidence"], "source": dims["source"]}
            ftype = "PDF"
        else:
            return None, {"filename": filename, "error": "格式不支持"}
    except Exception as e:
        return None, {"filename": filename, "error": f"识别失败：{str(e)}"}

    # OCR 常见误读修正（「深」→7、进深多读一位），并分别解析柜体/柜门尺寸
    raw_text = r.get("ocr_text", "")
    fixed_text, repair_notes = size_extract.repair_ocr_text(raw_text)
    # 工程图总尺寸来自坐标定位（顶部宽/竖排高），不受文字纠错影响，不能被重算覆盖
    if fixed_text != raw_text and not r.get("drawing_notes"):
        rd = size_extract.infer_dimensions(fixed_text)
        r["dims"] = {k: rd[k] for k in ("width", "height", "depth")}
        r["confidence"] = rd["confidence"]
        r["source"] = rd["source"]
    subj_dims = size_extract.infer_subject_dimensions(fixed_text)
    door_mm = subj_dims.get("door") or {}

    # 图片单位选项：默认 mm 完全不改（保证既有识别零回归）。
    # 选 cm/m 时把 OCR 文本裸数字放大到 mm 口径后重新推断，
    # 让 size_extract 的 100~6000 区间、标签匹配、工程图坐标定位全部在 mm 口径下生效。
    unit_note = ""
    factor = UNIT_FACTORS.get((unit or "mm").lower(), 1)
    if factor != 1:
        if _EXPLICIT_UNIT_RE.search(raw_text or ""):
            unit_note = "图上已有显式单位标注，按标注自身口径换算（忽略所选图片单位，避免重复换算）"
        else:
            scaled_text = _scale_bare_numbers(fixed_text, factor)
            if r.get("drawing_notes"):
                # 工程图坐标定位结果直接按倍数缩放，保留「顶部总宽/竖排总高」来源
                r["dims"] = {k: (round(float(v) * factor, 3) if v is not None else None)
                             for k, v in (r.get("dims") or {}).items()}
            else:
                rd = size_extract.infer_dimensions(scaled_text)
                r["dims"] = {k: rd[k] for k in ("width", "height", "depth")}
                r["confidence"], r["source"] = rd["confidence"], rd["source"]
            door_mm = size_extract.infer_subject_dimensions(scaled_text).get("door") or {}
            fixed_text = scaled_text
            unit_note = (f"图片数值按{UNIT_LABELS.get(unit, unit)}解释，已归一到 mm 口径"
                         f"（裸数字×{factor:g}），再统一换算成米写入报价表格；表格单位固定为米")

    entry = studio.build_entry(filename, fixed_text, r.get("dims", {}),
                               r.get("confidence", "none"), r.get("source", ""), index, ftype)
    elems = entry["elements"]
    detected = [e for e in ELEMENT_TO_ITEM if elems.get(e)]
    # 柜体是报价主体：只要有尺寸，就保证柜体存在（业务推断，而非纯 OCR 命中）
    has_dim = any(r["dims"].get(k) for k in ("width", "height", "depth"))
    if has_dim and "柜体" not in detected:
        detected.insert(0, "柜体")
    if not detected:
        detected = ["柜体"]
    # 柜门字样被 OCR 读丢、但图上另有第二组门板尺寸时，按业务常识补一个柜门项
    if door_mm and "柜门" not in detected:
        detected.append("柜门")
        inferred_door_item = True
    else:
        inferred_door_item = False

    # 一个柜子通常 = 柜体 + 柜门 + 门铰。图片常只标尺寸、没写构件字样，
    # 这里按业务常识补齐柜门与门铰，避免报价单漏项（数量请用户在表格核对）。
    auto_notes = []
    if "柜体" in detected:
        for elem, note in (
            ("柜门", "柜子通常含柜体与柜门，已自动补充柜门项，请核对展开面积"),
            ("门铰", "有柜门通常配门铰，已自动补充标配门铰，请核对数量"),
        ):
            if elem not in detected:
                detected.append(elem)
                auto_notes.append(note)

    w_m, h_m, d_m = _mm_to_m(r["dims"].get("width")), _mm_to_m(r["dims"].get("height")), _mm_to_m(r["dims"].get("depth"))
    # 识别到的基材，用于柜体/柜门按材质细分
    mat = (entry.get("material") or "")
    items = []
    for e in detected:
        cfg = ELEMENT_TO_ITEM[e]
        item_name = cfg["name"]
        # 材质细分：柜体（多层板）、柜门（欧松板）
        for kw, alt_name in cfg.get("alt", {}).items():
            if kw in mat:
                item_name = alt_name
                break
        it = {"name": item_name, "method": cfg["method"],
              "width": 0, "height": 0, "depth": 0, "qty": 1,
              "price": prices.get(item_name, DEFAULT_PRICES.get(item_name, 0))}
        if cfg["dim"] == "wh":
            # 展开面积类（柜门/门板/圆弧门）：优先用单独标注的柜门尺寸，否则回退柜体尺寸
            if cfg["method"] == "unfold" and door_mm:
                it["width"] = _mm_to_m(door_mm.get("width")) or w_m
                it["height"] = _mm_to_m(door_mm.get("height")) or h_m
            else:
                it["width"], it["height"] = w_m, h_m
        elif cfg["dim"] == "w":
            it["width"] = w_m or d_m
        elif cfg["dim"] == "qty":
            # 数量类：按尺寸做粗略估算，用户可在表格里改
            if e == "门铰" and h_m:
                it["width"] = max(2, round(h_m * 2))  # 每扇门约2个铰，按高度估算
            elif e in ("抽屉", "导轨") and h_m:
                # 抽屉/导轨按柜高估算层数：约每 250mm 一层，至少 1
                it["width"] = max(1, int(h_m / 0.25))
            else:
                it["width"] = 1
        items.append(it)

    room = {
        "name": entry["space"],
        "img": "",  # 前端填入 dataURL
        "items": items,
        "_meta": {
            "filename": filename,
            "filetype": ftype,
            "cabinet": entry["cabinet"],
            "color": entry["color"],
            "material": entry["material"],
            "confidence": entry["confidence"],
            "dim_mm": {"width": r["dims"].get("width"), "height": r["dims"].get("height"), "depth": r["dims"].get("depth")},
            "door_dim_mm": door_mm or None,
            "detected": detected,
            "linkage_notes": entry.get("linkage_notes", []),
            "ocr_text": r.get("ocr_text", "")[:500],
        },
    }
    # 尺寸来源说明：分别交代柜体与柜门口径，便于人工核对
    _labels = (("width", "宽"), ("height", "高"), ("depth", "深"))
    cab_txt = "、".join(f"{lab}{size_extract.fmt_mm_to_m(r['dims'][k])}" for k, lab in _labels if r["dims"].get(k))
    notes = []
    if cab_txt:
        notes.append(f"柜体尺寸：{cab_txt}（{r.get('source') or '数值推断'}；mm→米已换算写入报价表格）")
    if door_mm:
        d_txt = "、".join(f"{lab}{size_extract.fmt_mm_to_m(door_mm[k])}" for k, lab in _labels[:2] if door_mm.get(k))
        _door_kw = ("柜门", "门板", "门扇", "单扇", "门宽", "门高", "开门", "翻门", "door", "shutter")
        marked = any(k in fixed_text.lower() for k in _door_kw)
        tag = "单独标注" if marked else "按第二组尺寸推断，请核对"
        notes.append(f"柜门尺寸（{tag}）：{d_txt or '见数值'}")
        if inferred_door_item:
            notes.append("图上柜门字样未识别到，已按门板尺寸自动补一个柜门项，请核对是否需保留")
    elif any(ELEMENT_TO_ITEM[e]["method"] == "unfold" for e in detected):
        notes.append("柜门未单独标注尺寸，暂按柜体宽高计展开面积，请在表格按实际门板尺寸核对修改")
    notes.extend(repair_notes)
    notes.extend(r.get("drawing_notes") or [])
    if unit_note:
        notes.append(unit_note)

    diag = {
        "filename": filename, "space": entry["space"],
        "detected": detected, "confidence": entry["confidence"],
        "dim_mm": room["_meta"]["dim_mm"], "color": entry["color"], "material": entry["material"],
        "door_dim_mm": door_mm or None,
        "dim_source_note": "；".join(notes),
        "linkage_notes": list(dict.fromkeys(list(entry.get("linkage_notes", [])) + auto_notes)),
    }
    return room, diag


def _item_effective_size(it):
    """取小项当前代表尺寸（mm 口径的宽/高），用于同名小项合并时比较。"""
    return (float(it.get("width") or 0), float(it.get("height") or 0))


def rooms_from_kujiale_records(records: list, prices=None) -> list:
    """把酷家乐清单解析出的结构化记录转成报价器 room，
    与图片/CAD 的 room 一起进入 merge_rooms 做同空间归并与尺寸交叉矫正。
    清单尺寸为结构化原始值，可信度最高（SOURCE_WEIGHT=4）。
    """
    prices = _as_price_map(prices) or DEFAULT_PRICES
    out = []
    for i, rec in enumerate(records or []):
        dims = rec.get("dims") or {}
        dim_mm = {"width": dims.get("width"), "height": dims.get("height"), "depth": dims.get("depth")}
        space = rec.get("space") or "其他"
        text = " ".join(str(rec.get(k) or "") for k in ("space", "cabinet", "material", "color"))
        elems, notes = studio.apply_linkages(rec.get("elements") or {}, space, text)
        detected = [e for e in ELEMENT_TO_ITEM if elems.get(e)]
        if any(dim_mm.values()) and "柜体" not in detected:
            detected.insert(0, "柜体")
        if not detected:
            detected = ["柜体"]
        # 与图片路径一致：柜子按行业惯例补齐柜门与门铰
        if "柜体" in detected:
            for elem in ("柜门", "门铰"):
                if elem not in detected:
                    detected.append(elem)

        w_m, h_m, d_m = (_mm_to_m(dim_mm.get(k)) for k in ("width", "height", "depth"))
        mat = str(rec.get("material") or "")
        items = []
        for e in detected:
            cfg = ELEMENT_TO_ITEM[e]
            item_name = cfg["name"]
            for kw, alt_name in cfg.get("alt", {}).items():
                if kw in mat:
                    item_name = alt_name
                    break
            it = {"name": item_name, "method": cfg["method"],
                  "width": 0, "height": 0, "depth": 0, "qty": 1,
                  "price": prices.get(item_name, DEFAULT_PRICES.get(item_name, 0))}
            if cfg["dim"] == "wh":
                it["width"], it["height"] = w_m, h_m
            elif cfg["dim"] == "w":
                it["width"] = w_m or d_m
            elif cfg["dim"] == "qty":
                if e == "门铰" and h_m:
                    it["width"] = max(2, round(h_m * 2))
                elif e in ("抽屉", "导轨") and h_m:
                    it["width"] = max(1, int(h_m / 0.25))
                else:
                    it["width"] = 1
            items.append(it)

        out.append({
            "name": space,
            "img": "",
            "items": items,
            "_meta": {
                "filename": rec.get("filename") or f"酷家乐清单{i+1}",
                "filetype": "酷家乐清单",
                "cabinet": rec.get("cabinet") or "",
                "color": rec.get("color") or "",
                "material": mat,
                "confidence": rec.get("confidence") or "high",
                "dim_mm": dim_mm,
                "detected": detected,
                "linkage_notes": notes,
                "ocr_text": "",
            },
        })
    return out


def merge_rooms(rooms: list) -> tuple:
    """把识别出的多个 room 按空间归并去重，并交叉矫正尺寸。

    解决的问题：同空间上传多张图/多个来源时，会生成多个内容雷同的 room；
    以及同一 room 内不同元素映射到同名小项（如“灯带开关”/“开关”）时产生重复小项。

    - 空间归并：按 fusion.norm_space 归一化，同空间只保留一个 room
    - 尺寸矫正：收集同空间各来源的 dim_mm 作为观测，复用 fusion 加权矫正
    - 小项去重：同名小项只保留一个；数量类取各来源最大值，面积/长度类用矫正尺寸重算
    - 保留能匹配到原图的 filename（前端按此填 dataURL），材质/颜色取首个非空
    返回 (合并后的 rooms, 合并说明列表)
    """
    if not rooms:
        return [], []
    import fusion
    from collections import OrderedDict

    groups = OrderedDict()
    for idx, r in enumerate(rooms):
        meta = r.get("_meta") or {}
        key = fusion.norm_space(r.get("name", ""))
        groups.setdefault(key, []).append((idx, r))

    merged = []
    merge_notes = []
    order = {s: i for i, s in enumerate(size_extract.SPACE_ORDER)}
    for key in sorted(groups.keys(), key=lambda k: order.get(k, 99)):
        members = groups[key]
        n = len(members)

        # ---- 尺寸观测：同空间每个来源一条 ----
        obs = []
        for _, r in members:
            dm = (r.get("_meta") or {}).get("dim_mm") or {}
            ftype = (r.get("_meta") or {}).get("filetype", "图片")
            if "清单" in ftype:
                stype = "酷家乐清单"
            elif "CAD" in ftype or "dxf" in ftype.lower():
                stype = "CAD"
            elif "PDF" in ftype:
                stype = "PDF"
            else:
                stype = "图片"
            for dim in ("width", "height", "depth"):
                v = dm.get(dim)
                if v:
                    obs.append((dim, float(v), fusion.SOURCE_WEIGHT.get(stype, 2), stype,
                                (r.get("_meta") or {}).get("filename", "")))

        final_mm = {}
        dim_notes = []
        for dim, label in (("width", "宽"), ("height", "高"), ("depth", "深")):
            d_obs = [(v, w, src, fn) for d, v, w, src, fn in obs if d == dim]
            fr = fusion._fuse_dimension(d_obs, label)
            final_mm[dim] = fr["value"]
            if fr["note"]:
                dim_notes.append(f"{label}：{fr['note']}")

        w_m, h_m, d_m = (_mm_to_m(final_mm.get(k)) for k in ("width", "height", "depth"))

        # ---- 柜门尺寸：独立观测 / 独立矫正，不被柜体尺寸覆盖 ----
        door_obs = []
        for _, r in members:
            dm = (r.get("_meta") or {}).get("door_dim_mm") or {}
            ftype = (r.get("_meta") or {}).get("filetype", "图片")
            if "清单" in ftype:
                stype = "酷家乐清单"
            elif "CAD" in ftype or "dxf" in ftype.lower():
                stype = "CAD"
            elif "PDF" in ftype:
                stype = "PDF"
            else:
                stype = "图片"
            for dim in ("width", "height"):
                v = dm.get(dim)
                if v:
                    door_obs.append((dim, float(v), fusion.SOURCE_WEIGHT.get(stype, 2), stype,
                                     (r.get("_meta") or {}).get("filename", "")))
        door_final_mm = {}
        for dim, label in (("width", "宽"), ("height", "高")):
            d_obs = [(v, w, src, fn) for d, v, w, src, fn in door_obs if d == dim]
            fr = fusion._fuse_dimension(d_obs, label)
            door_final_mm[dim] = fr["value"]
        dw_m, dh_m = _mm_to_m(door_final_mm.get("width")), _mm_to_m(door_final_mm.get("height"))

        # ---- 小项去重：同名只留一个；同类主体项（多材质变体）互斥只留一个 ----
        def _src_weight(r):
            ft = ((r.get("_meta") or {}).get("filetype") or "")
            if "清单" in ft:
                return 4
            if "CAD" in ft or "dxf" in ft.lower():
                return 3
            return 2

        item_map = OrderedDict()
        for _, r in members:
            w = _src_weight(r)
            for it in r.get("items", []):
                name = str(it.get("name") or "").strip()
                if not name:
                    continue
                cfg = next((c for c in ELEMENT_TO_ITEM.values() if c["name"] == name), None)
                method = it.get("method") or (cfg["method"] if cfg else "piece")
                if name not in item_map:
                    item_map[name] = {
                        "name": name, "method": method,
                        "width": 0, "height": 0, "depth": 0, "qty": 1,
                        "price": it.get("price", 0), "_w": 0, "_cnt": 0,
                    }
                cur = item_map[name]
                cur["_w"] = max(cur["_w"], w)
                cur["_cnt"] += 1
                # 价格取非空
                if not cur.get("price") and it.get("price"):
                    cur["price"] = it["price"]
                # 数量类：取各来源最大值，避免同空间多图重复累加
                if method == "piece":
                    cur["qty"] = max(cur.get("qty", 1) or 1, int(it.get("qty") or 1) or 1)
                    cur["width"] = max(cur.get("width", 0) or 0, _item_effective_size(it)[0])

        family_notes = []
        fam_best = {}
        for name, it in item_map.items():
            fam = ITEM_FAMILY_OF.get(name)
            if not fam:
                continue
            score = (it["_w"], it["_cnt"])
            if fam not in fam_best or score > fam_best[fam][0]:
                fam_best[fam] = (score, name)
        for fam, (score, keep) in fam_best.items():
            dropped = [nm for nm in item_map if ITEM_FAMILY_OF.get(nm) == fam and nm != keep]
            if dropped:
                family_notes.append(f"{fam}类存在 {len(dropped)+1} 种材质/品牌变体，已按来源可信度保留「{keep}」，去掉：{'、'.join(dropped)}")
                for nm in dropped:
                    del item_map[nm]

        # 用矫正后的尺寸统一重算面积/长度类小项（按 method 判断，避免细分名匹配不到）
        for name, it in item_map.items():
            method = it.get("method", "")
            if method == "projection":
                it["width"], it["height"] = w_m, h_m
            elif method == "unfold":
                # 柜门/门板类用单独矫正后的柜门尺寸；没标注过门尺寸则回退柜体尺寸
                it["width"], it["height"] = (dw_m or w_m), (dh_m or h_m)
            elif method == "meter":
                it["width"] = w_m or d_m
            it.pop("_w", None)
            it.pop("_cnt", None)

        # ---- 取一个能匹配到原图的 filename ----
        img_filename = ""
        for _, r in members:
            if r.get("img"):
                img_filename = (r.get("_meta") or {}).get("filename", "")
                break
        if not img_filename:
            img_filename = (members[0][1].get("_meta") or {}).get("filename", "")

        # ---- 合并 meta ----
        first_meta = dict(members[0][1].get("_meta") or {})
        merged_meta = dict(first_meta)
        merged_meta.update({
            "filename": img_filename,
            "dim_mm": final_mm,
            "door_dim_mm": door_final_mm if any(door_final_mm.values()) else None,
            "detected": list(item_map.keys()),
            "linkage_notes": list(dict.fromkeys(
                [n for _, r in members for n in (r.get("_meta") or {}).get("linkage_notes", [])]
            )),
            "merged_from": [(r.get("_meta") or {}).get("filename", "") for _, r in members],
            "merge_count": n,
        })
        for _, r in members:
            m = r.get("_meta") or {}
            if not merged_meta.get("material") and m.get("material"):
                merged_meta["material"] = m["material"]
            if not merged_meta.get("color") and m.get("color"):
                merged_meta["color"] = m["color"]

        merged.append({
            "name": key,
            "img": next((r.get("img", "") for _, r in members if r.get("img")), ""),
            "items": list(item_map.values()),
            "_meta": merged_meta,
        })

        if n > 1 or dim_notes or family_notes:
            note = {
                "space": key,
                "count": n,
                "dims": final_mm,
                "notes": dim_notes + family_notes,
                "dedup": n > 1,
            }
            merge_notes.append(note)

    return merged, merge_notes


# ================= 空间描述解析与应用 =================
# 用户在上传前可写一段「空间描述」，如：
#   "主卧衣柜，柜体按多层，柜门按烤漆，增加6个门铰，有灯带"
# 系统据此自动选取对应的柜体/柜门材质项，并把描述中提到的构件（含数量）生成到报价表。
MATERIAL_ALIASES = {
    "颗粒": "颗粒板", "颗粒板": "颗粒板", "刨花板": "颗粒板", "实木颗粒": "颗粒板",
    "多层": "多层板", "多层板": "多层板", "夹板": "多层板", "胶合板": "多层板",
    "欧松": "欧松板", "欧松板": "欧松板", "osb": "欧松板",
    "进口pet": "进口PET", "进口": "进口PET", "pet": "PET",
    "吸塑": "吸塑", "膜压": "吸塑", "pvc": "吸塑",
    "烤漆": "烤漆", "玻璃": "玻璃铝框门", "铝框": "玻璃铝框门", "铝框门": "玻璃铝框门",
}
_MAT_KEYS = sorted(MATERIAL_ALIASES, key=lambda s: (-len(s), s))
_MAT_PAT = "|".join(re.escape(k) for k in _MAT_KEYS)

# (标准小项名, 关键词, 计价方式, 合理数量上限, 未写数量时的默认值)
DESC_ITEM_SPECS = [
    ("标配门铰", ["门铰", "铰链", "合页", "铰杯"], "piece", 100, 1),
    ("抽屉", ["抽屉", "抽面", "抽斗"], "piece", 50, 1),
    ("普通标配导轨", ["导轨", "滑轨", "三节轨", "托底轨"], "piece", 100, 1),
    ("灯带", ["灯带", "灯条", "led灯", "线性灯", "灯槽"], "meter", 20, None),
    ("电源适配器", ["电源适配器", "适配器", "变压器", "驱动电源", "电源盒"], "piece", 20, 1),
    ("触摸开关", ["触摸开关", "触控开关", "感应开关", "手扫开关", "开关"], "piece", 20, 1),
    ("衣通", ["衣通", "挂衣杆", "挂衣棍", "衣杆", "挂杆"], "meter", 20, None),
]
_QTY_BEFORE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:个|只|副|套|件|把|组|扇|樘|条|根|米|m)?\s*(?:的)?\s*$", re.I)
_QTY_AFTER = re.compile(r"^\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:个|只|副|套|件|把|组|扇|樘|条|根|米|m)?", re.I)
# 描述里各子句用这些符号分隔：数量只在同子句内取，避免"有灯带，2个抽屉"把2当成灯带米数
_DESC_CLAUSE_SEP = r"[,，、;；\n]"
# 标签与材质之间允许的连接词（不能含中文实词，避免跨到别的构件）
_SUBJECT_SEP_AFTER = r"(?:按|用|是|为|采用|做成|做|选|选用|取|:|：|=|的|\s){0,4}"
_SUBJECT_SEP_BEFORE = r"(?:的|\s|:|：|=){0,2}"
SPACE_HINT_WORDS = ("主卧", "次卧", "客卧", "儿童房", "老人房", "书房", "客厅", "餐厅",
                    "餐边柜", "橱柜", "衣柜", "衣帽间", "玄关", "阳台", "鞋柜",
                    "电视柜", "酒柜", "浴室柜", "卫生间", "榻榻米")


def _desc_text(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    return s.replace("\u3000", " ").strip()


def _find_subject_material(text, subject):
    """从 '柜体按多层' / '多层柜体' / '柜体：烤漆' 里取出材质，返回标准材质名。"""
    pats = [
        re.escape(subject) + _SUBJECT_SEP_AFTER + "(" + _MAT_PAT + ")",
        "(" + _MAT_PAT + ")" + _SUBJECT_SEP_BEFORE + re.escape(subject),
    ]
    for p in pats:
        m = re.search(p, text, re.I)
        if m:
            return MATERIAL_ALIASES[m.group(1).lower()]
    return ""


def _material_item(subject, mat):
    if not mat:
        return None
    if mat == "玻璃铝框门":
        return "玻璃铝框门" if subject == "柜门" else None
    return f"{subject}（{mat}）"


def _pick_qty(text, start, end, spec):
    _name, _kws, method, qmax, default = spec
    if method not in ("piece", "meter"):
        return None
    before = re.split(_DESC_CLAUSE_SEP, text[max(0, start - 14):start])[-1]
    after = re.split(_DESC_CLAUSE_SEP, text[end:end + 14], 1)[0]
    for m in (_QTY_BEFORE.search(before), _QTY_AFTER.search(after)):
        if not m:
            continue
        try:
            v = float(m.group(1))
        except ValueError:
            continue
        if 0 < v <= qmax:
            return v
    return default


def parse_space_desc(text):
    """解析空间描述，返回材质选择、需生成的构件（含数量）、空间名提示与联动说明。"""
    t = _desc_text(text)
    out = {"active": False, "cabinet_item": None, "door_item": None,
           "extras": [], "space_hint": "", "linkage_notes": [], "summary": ""}
    if not t:
        return out

    cab_mat = _find_subject_material(t, "柜体")
    door_mat = _find_subject_material(t, "柜门")
    out["cabinet_item"] = _material_item("柜体", cab_mat)
    out["door_item"] = _material_item("柜门", door_mat)

    for w in SPACE_HINT_WORDS:
        if w in t:
            out["space_hint"] = w
            break

    extras, linkage_notes = [], []
    names = set()

    def add_extra(name, method, qty, note=""):
        if name in names:
            return
        extras.append({"name": name, "method": method, "qty": qty})
        names.add(name)
        if note:
            linkage_notes.append(note)

    for spec in DESC_ITEM_SPECS:
        name, kws, method, qmax, default = spec
        hit = None
        for kw in kws:
            m = re.search(re.escape(kw), t, re.I)
            if m:
                hit = m
                break
        if hit:
            add_extra(name, method, _pick_qty(t, hit.start(), hit.end(), spec))

    # 空间级联动：餐边柜默认有灯带（链式触发电源/开关）
    if ("餐边柜" in t or "餐厅" in t) and "灯带" not in names:
        add_extra("灯带", "meter", None, "餐边柜/餐厅按行业惯例配灯带，已自动补充")

    # 业务联动：有灯带必配电源适配器与开关；有抽屉必配导轨
    if "灯带" in names:
        add_extra("电源适配器", "piece", 1, "有灯带→自动补电源适配器")
        add_extra("触摸开关", "piece", 1, "有灯带→自动补触摸开关")
    if "抽屉" in names:
        q = next((x["qty"] for x in extras if x["name"] == "抽屉"), 1) or 1
        add_extra("普通标配导轨", "piece", q, "有抽屉→自动补普通标配导轨")

    out["extras"] = extras
    out["linkage_notes"] = linkage_notes
    out["active"] = bool(out["cabinet_item"] or out["door_item"] or extras or out["space_hint"])
    if out["active"]:
        seg = []
        if out["cabinet_item"]:
            seg.append(f"柜体→{out['cabinet_item']}")
        if out["door_item"]:
            seg.append(f"柜门→{out['door_item']}")
        if extras:
            seg.append("生成小项：" + "、".join(
                f"{x['name']}" + (f" {x['qty']:g}{'米' if x['method']=='meter' else '个'}"
                                  if x["qty"] is not None else "（按柜宽/柜体尺寸）")
                for x in extras))
        if out["space_hint"]:
            seg.append(f"空间名提示：{out['space_hint']}")
        out["summary"] = "；".join(seg)
        if linkage_notes:
            out["summary"] += "；联动：" + "，".join(linkage_notes)
    return out


def _as_price_map(prices):
    """兼容两种预设格式：{name: price} 字典 或 前端 [{name,method,price}] 数组。"""
    if isinstance(prices, dict):
        return prices
    if isinstance(prices, list):
        return {str(x.get("name", "")).strip(): x.get("price", 0)
                for x in prices if isinstance(x, dict) and x.get("name")}
    return {}


def _price_of(name, prices):
    p = _as_price_map(prices).get(name)
    if p is None:
        p = DEFAULT_PRICES.get(name, 0)
    try:
        return float(p)
    except (TypeError, ValueError):
        return 0


def _is_weak_space(name):
    n = str(name or "").strip()
    return (not n or n in ("其他", "未命名")
            or bool(re.fullmatch(r"空间\d+", n))
            or bool(re.search(r"\.(png|jpe?g|dxf|pdf|webp|bmp|tiff?)$", n, re.I)))


def _room_width_m(room):
    for it in room.get("items", []):
        if it.get("method") == "projection" and it.get("width"):
            return float(it["width"])
    dm = (room.get("_meta") or {}).get("dim_mm") or {}
    return size_extract.mm_to_m(dm.get("width"))


def apply_space_description(rooms, desc_text, prices=None):
    """把空间描述应用到已归并的 rooms：材质选取 + 描述构件生成（含数量） + 联动补项。

    在 merge_rooms() 之后调用，保证描述优先级最高，且不破坏尺寸矫正与同类去重。
    返回 {"diagnostics": [...], "applied": bool}
    """
    parsed = parse_space_desc(desc_text)
    if not parsed["active"] or not rooms:
        return {"diagnostics": [], "applied": False}

    prices = _as_price_map(prices)
    used_names = set()
    applied_notes = []

    for room in rooms:
        items = room.setdefault("items", [])
        if parsed["space_hint"] and _is_weak_space(room.get("name", "")):
            room["name"] = parsed["space_hint"]

        # 材质选取：只替换主体柜体/柜门项，圆弧门等独立项不动
        for it in items:
            nm = str(it.get("name") or "")
            if parsed["cabinet_item"] and nm.startswith("柜体（"):
                it["name"] = parsed["cabinet_item"]
                it["method"] = "projection"
                it["price"] = _price_of(it["name"], prices)
                used_names.add(it["name"])
            elif parsed["door_item"] and nm.startswith("柜门（"):
                it["name"] = parsed["door_item"]
                it["method"] = "unfold"
                it["price"] = _price_of(it["name"], prices)
                used_names.add(it["name"])

        # 描述指定了柜门材质但表里没有柜门主体项时，补一行
        if parsed["door_item"] and not any(str(x.get("name") or "").startswith("柜门（") for x in items):
            dm = (room.get("_meta") or {}).get("door_dim_mm") or {}
            items.append({"name": parsed["door_item"], "method": "unfold",
                          "width": size_extract.mm_to_m(dm.get("width")) or _room_width_m(room),
                          "height": size_extract.mm_to_m(dm.get("height")) or 0,
                          "depth": 0, "qty": 1, "price": _price_of(parsed["door_item"], prices)})
            used_names.add(parsed["door_item"])

        # 描述提到的构件：已有项覆盖数量，没有则新增
        width_m = _room_width_m(room)
        for ex in parsed["extras"]:
            qty = ex["qty"]
            if ex["method"] == "meter" and qty is None:
                qty = round(width_m, 4) if width_m else 0
            existing = next((x for x in items if str(x.get("name") or "").strip() == ex["name"]), None)
            if existing:
                existing["method"] = ex["method"]
                if qty is not None:
                    existing["width"] = qty
                if not existing.get("price"):
                    existing["price"] = _price_of(ex["name"], prices)
            else:
                items.append({"name": ex["name"], "method": ex["method"],
                              "width": qty or 0, "height": 0, "depth": 0, "qty": 1,
                              "price": _price_of(ex["name"], prices)})
            used_names.add(ex["name"])

        applied_notes.append(room.get("name", ""))

    # 未定价项提示（用户价目表预设里补价后会自动同步）
    unpriced = [n for n in sorted(used_names) if _price_of(n, prices) == 0]
    summary = parsed["summary"]
    if unpriced:
        summary += ("。⚠ " + "、".join(unpriced)
                    + " 未在你的价目表预设中定价，单价暂为 0，请到「小项价格预设」补价（补价后会自动同步到报价表）")
    if applied_notes:
        summary += f"。已应用到 {len(applied_notes)} 个空间：" + "、".join(applied_notes)

    diag = [{"filename": "📝 空间描述（已应用）", "space": "全局",
             "confidence": "high", "detected": [], "source_note": summary}]
    return {"diagnostics": diag, "applied": True}


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "examples/客厅电视柜.png"), "rb") as f:
        room, diag = analyze_one("客厅电视柜.png", f.read(), 0)
    import json
    print(json.dumps(room, ensure_ascii=False, indent=2))
