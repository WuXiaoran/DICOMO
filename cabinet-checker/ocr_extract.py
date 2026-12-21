# -*- coding: utf-8 -*-
"""图片 OCR 与 DXF 文字提取，供尺寸识别使用"""
import os
import io
import re
import tempfile

# tesseract 默认用 OpenMP 多线程，批量并发时会线程数爆炸互相抢占导致卡死
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
import ezdxf

import size_extract


def extract_drawing_dims(image_bytes: bytes) -> dict:
    """从工程结构图提取总尺寸（宽度横排、高度竖排）。

    普通 OCR 读不到竖排数字（用户案例里 2375.0 / 2393.0 完全丢失），
    把图旋转 270° 后竖排变横排即可识别。宽度取原图最靠上的一组横向标注
    中的最大值（顶部总宽），高度取旋转图里横向标注的最大值（右侧总高）。

    返回 {"width":..,"height":..,"source":..,"notes":[...]}，失败返回 {}。
    """
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return {}

    def collect(im):
        try:
            data = pytesseract.image_to_data(
                im, lang="chi_sim+eng", config="--psm 11",
                output_type=pytesseract.Output.DICT, timeout=30)
        except Exception:
            return []
        out = []
        for i, t in enumerate(data.get("text", [])):
            t = (t or "").strip()
            try:
                v = float(t)
            except ValueError:
                continue
            # 只取横排的、尺寸合理范围的标注；18.0 板厚、190388 状态栏时间都排除
            if 100 <= v <= 6000 and data["width"][i] > data["height"][i] * 1.2:
                out.append((v, data["top"][i]))
        return out

    raw = collect(img)
    rot = collect(img.rotate(270, expand=True))
    result = {}
    notes = []
    if raw:
        # 顶部标注区：最靠上的一组（图高 14% 以内），取其中最大值作为总宽
        min_top = min(r[1] for r in raw)
        group = [r[0] for r in raw if r[1] <= min_top + 0.14 * img.height]
        result["width"] = max(group)
        notes.append(f"顶部横向总宽标注 {max(group):g}mm")
    if rot:
        result["height"] = max(r[0] for r in rot)
        notes.append(f"旋转识别竖排总高标注 {max(r[0] for r in rot):g}mm")
    if result:
        result["source"] = "工程图总尺寸(顶部横宽/右侧竖高)"
        result["notes"] = notes
    return result


def ocr_image(image_bytes: bytes) -> dict:
    """对图片做 OCR，返回识别出的文字与尺寸结果"""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")

    # 尺寸标注图通常文字较大，先按原尺寸识别（盲目放大反而使字符变形、识别更差）
    variants = [("orig", img)]
    gray = ImageOps.grayscale(img)
    variants.append(("gray", gray))

    def score_text(t):
        """打分：宽的中文标签权重最高，其次是尺寸数字数量，最后是字符数"""
        label_hits = sum(t.count(x) for x in ("宽", "高", "深", "厚"))
        num_count = len(re.findall(r"\d{3,4}", t))  # 尺寸数值通常 3-4 位
        char_count = len(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", t))
        return label_hits * 100 + num_count * 10 + char_count

    best_text, best_score = "", -1
    # 收集所有变体的识别文本，用于合并“构件词”——不同预处理/psm 各能认出不同字符，
    # 尺寸取最优那次，但构件词取并集，避免草图上“柜门/抽屉/门铰”被某次识别丢失。
    all_texts = []
    for name, v in variants:
        for psm in (11, 3, 6):  # 11=稀疏文本，最适合分散的尺寸标注
            try:
                txt = pytesseract.image_to_string(
                    v, lang="chi_sim+eng",
                    config=f"--psm {psm} -c preserve_interword_spaces=1",
                    timeout=15,  # 单次最多 15 秒，绝不无限卡住
                )
                if txt and txt.strip():
                    all_texts.append(txt)
                sc = score_text(txt)
                if sc > best_score:
                    best_score, best_text = sc, txt
                # 高置信度命中即提前结束，不再重复试其他变体
                probe = size_extract.infer_dimensions(best_text)
                if probe["confidence"] == "high":
                    break
            except Exception:
                continue
        if best_score >= 100 and size_extract.infer_dimensions(best_text)["confidence"] == "high":
            break

    # 合并所有文本里的中文构件片段：按行切，逐行去重，拼到主文本后面供构件识别。
    # 只补充含中文的行（构件/颜色/基材词），数字尺寸仍以 best_text 为准，避免干扰尺寸解析。
    import re as _re
    cn_line_re = _re.compile(r"[\u4e00-\u9fa5]{2,}")
    seen_frag, extra = set(), []
    for t in all_texts:
        for line in t.splitlines():
            for frag in cn_line_re.findall(line):
                if frag not in seen_frag:
                    seen_frag.add(frag)
                    extra.append(frag)
    if extra:
        merged = best_text.rstrip() + "\n" + " ".join(extra)
    else:
        merged = best_text

    dims = size_extract.infer_dimensions(best_text)
    src = dims["source"]
    conf = dims["confidence"]
    drawing_notes = []
    # 工程结构图：竖排总高普通 OCR 读不到、横排总宽易被板厚/状态栏干扰，
    # 用旋转 OCR + 坐标定位的结果覆盖（仅当与标签解析差异明显时）
    drawing = extract_drawing_dims(image_bytes)
    if drawing.get("width") and drawing.get("height"):
        cw, ch = dims.get("width"), dims.get("height")
        def ok(v):
            return v is not None and 100 <= v <= 6000
        differ = (not (ok(cw) and ok(ch))
                  or abs(float(cw) - drawing["width"]) > 0.12 * drawing["width"]
                  or abs(float(ch) - drawing["height"]) > 0.12 * drawing["height"])
        if differ:
            dims["width"], dims["height"] = drawing["width"], drawing["height"]
            # 工程图没有明确「深/D」标注时不要把某个横宽数字硬塞成深度
            if not size_extract.extract_labeled(best_text).get("depth"):
                dims["depth"] = None
            src = drawing["source"]
            conf = "high"
            drawing_notes = drawing.get("notes", [])

    formats = size_extract.build_formats(dims)
    return {
        "ocr_text": merged.strip(),
        "dims": {k: dims[k] for k in ("width", "height", "depth")},
        "confidence": conf,
        "source": src,
        "drawing_notes": drawing_notes,
        "formats": formats,
    }


def parse_dxf(file_bytes: bytes) -> dict:
    """从 DXF 提取 TEXT/MTEXT/DIMENSION 标注文字，再解析尺寸"""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as f:
            f.write(file_bytes)
            tmp = f.name
        doc = ezdxf.readfile(tmp)
        msp = doc.modelspace()
        texts = []

        for e in msp:
            etype = e.dxftype()
            if etype == "TEXT":
                texts.append(e.dxf.text)
            elif etype == "MTEXT":
                texts.append(e.text)
            elif etype in ("DIMENSION",):
                # 标注实体：取测量值文本
                try:
                    t = e.dxf.get("text", "")
                    if t and t != "<>":
                        texts.append(t)
                    else:
                        measurement = e.get_measurement()
                        texts.append(str(round(measurement, 1)))
                except Exception:
                    pass

        # 也扫描所有 block（有些标注在块里）
        for block in doc.blocks:
            for e in block:
                if e.dxftype() == "TEXT":
                    texts.append(e.dxf.text)
                elif e.dxftype() == "MTEXT":
                    texts.append(e.text)

        full_text = "\n".join(t for t in texts if t)
        dims = size_extract.infer_dimensions(full_text)
        formats = size_extract.build_formats(dims)
        return {
            "ocr_text": full_text.strip(),
            "dims": {k: dims[k] for k in ("width", "height", "depth")},
            "confidence": dims["confidence"],
            "source": dims["source"],
            "formats": formats,
            "text_count": len(texts),
        }
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


if __name__ == "__main__":
    # 自测：用已生成的样例
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "examples/尺寸图样例.png"), "rb") as f:
        print("=== 图片OCR ===", ocr_image(f.read()))
    with open(os.path.join(base, "examples/柜子样例.dxf"), "rb") as f:
        print("=== DXF ===", parse_dxf(f.read()))
