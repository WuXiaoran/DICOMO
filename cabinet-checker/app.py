# -*- coding: utf-8 -*-
"""柜体报价纠错软件 - Web 服务"""
import os
import io
import uuid
import json
from datetime import datetime

from flask import Flask, request, jsonify, render_template, send_from_directory, Response, redirect
from werkzeug.utils import secure_filename

import core
import ocr_extract
import size_extract
import studio
import quote_ai
import fusion
import kujiale_parse
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024  # 80MB（支持批量传多张图）
app.secret_key = "cabinet-board-session-2026-v1"  # 交期订单看板的门店/管理员会话

# 交期订单看板：独立 Blueprint，共用 5000 端口与已发布域名，不影响智能报价
import board as board_module
app.register_blueprint(board_module.bp)

ALLOWED_PDF = {".pdf"}
ALLOWED_SHEET = {".xlsx", ".xls", ".csv"}
ALLOWED_IMAGE = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
ALLOWED_DXF = {".dxf"}

FIELD_NAMES = {"size": "尺寸", "color": "颜色", "material": "基材"}


def allowed(filename, exts):
    return os.path.splitext(filename.lower())[1] in exts


@app.route("/")
def index():
    # 只保留「智能报价」：打开根网址即为智能报价工具
    return render_template("quote.html")


@app.route("/quote")
def quote_page():
    return render_template("quote.html")


# 已下线的 4 个功能页：旧链接直接返回智能报价页面（200，不做 302 跳转），
# 避免发布代理改写 Location 导致 sharecode 丢失、出现「链接不完整」403。
# 后端共用的 Python 引擎（core / studio / fusion / kujiale_parse 等）全部保留，
# 因为智能报价的识别链路依赖它们，删页面不删引擎。
@app.route("/check")
@app.route("/all")
@app.route("/measure")
@app.route("/studio")
@app.route("/fusion")
def legacy_pages():
    return render_template("quote.html")


@app.route("/api/measure", methods=["POST"])
def api_measure():
    """上传尺寸图(图片)或CAD(DXF)，识别宽/高/深并返回可复制格式"""
    try:
        if "file" not in request.files:
            return jsonify({"error": "请上传文件"}), 400
        f = request.files["file"]
        if not f.filename:
            return jsonify({"error": "文件名不能为空"}), 400
        ext = os.path.splitext(f.filename.lower())[1]
        data = f.read()

        if ext in ALLOWED_IMAGE:
            result = ocr_extract.ocr_image(data)
        elif ext in ALLOWED_DXF:
            result = ocr_extract.parse_dxf(data)
        else:
            return jsonify({"error": "请上传图片(png/jpg)或CAD的DXF文件"}), 400

        result["filename"] = f.filename
        result["filetype"] = "图片" if ext in ALLOWED_IMAGE else "CAD/DXF"
        result["space"] = size_extract.guess_space(f.filename, result.get("ocr_text", ""))
        return jsonify(result)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"识别失败：{str(e)}"}), 500


def _measure_one(filename: str, data: bytes) -> dict:
    """处理单个文件（供批量接口线程池调用）"""
    ext = os.path.splitext(filename.lower())[1]
    try:
        if ext in ALLOWED_IMAGE:
            r = ocr_extract.ocr_image(data)
            ftype = "图片"
        elif ext in ALLOWED_DXF:
            r = ocr_extract.parse_dxf(data)
            ftype = "CAD/DXF"
        else:
            return {"ok": False, "filename": filename, "error": "格式不支持（仅图片或 .dxf）"}
        r["ok"] = True
        r["filename"] = filename
        r["filetype"] = ftype
        r["space"] = size_extract.guess_space(filename, r.get("ocr_text", ""))
        return r
    except Exception as e:
        return {"ok": False, "filename": filename, "error": f"识别失败：{str(e)}"}


@app.route("/api/measure_batch", methods=["POST"])
def api_measure_batch():
    """一次上传多张尺寸图 / CAD，并行识别，返回逐文件结果（含空间分类）"""
    try:
        files = request.files.getlist("files")
        if not files:
            return jsonify({"error": "请至少上传一张图片或 CAD 文件"}), 400
        files = [f for f in files if f and f.filename]
        if not files:
            return jsonify({"error": "文件名不能为空"}), 400
        if len(files) > 40:
            return jsonify({"error": "一次最多上传 40 个文件"}), 400

        payload = [(f.filename, f.read()) for f in files]
        workers = min(4, len(payload))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(lambda p: _measure_one(p[0], p[1]), payload))
        return jsonify({"count": len(results), "results": results})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"批量识别失败：{str(e)}"}), 500


@app.route("/api/studio/analyze", methods=["POST"])
def studio_analyze():
    """组合工作台：上传草图/图片/CAD/效果图，识别尺寸+构件+颜色基材，按空间整理成分列清单"""
    try:
        files = [f for f in request.files.getlist("files") if f and f.filename]
        if not files:
            return jsonify({"error": "请至少上传一个文件"}), 400
        if len(files) > 40:
            return jsonify({"error": "一次最多上传 40 个文件"}), 400

        def one(idx_file):
            idx, f = idx_file
            filename = f.filename
            ext = os.path.splitext(filename.lower())[1]
            data = f.read()
            try:
                if ext in ALLOWED_DXF:
                    r = ocr_extract.parse_dxf(data)
                    ftype = "CAD/DXF"
                elif ext in ALLOWED_IMAGE:
                    r = ocr_extract.ocr_image(data)
                    ftype = "图片"
                elif ext in ALLOWED_PDF:
                    # PDF：提取文字走 OCR 引擎的文字兜底（用 fitz 取文本）
                    import fitz
                    doc = fitz.open(stream=data, filetype="pdf")
                    txt = "\n".join(p.get_text("text") for p in doc)
                    doc.close()
                    dims = size_extract.infer_dimensions(txt)
                    r = {"ocr_text": txt, "dims": {k: dims[k] for k in ("width", "height", "depth")},
                         "confidence": dims["confidence"], "source": dims["source"],
                         "formats": size_extract.build_formats(dims)}
                    ftype = "PDF"
                else:
                    return {"ok": False, "filename": filename, "error": "格式不支持（图片/CAD/PDF）"}
                entry = studio.build_entry(
                    filename, r.get("ocr_text", ""), r.get("dims", {}),
                    r.get("confidence", "none"), r.get("source", ""), idx, ftype,
                )
                entry["ok"] = True
                entry["formats"] = r.get("formats", [])
                return entry
            except Exception as e:
                return {"ok": False, "filename": filename, "error": f"识别失败：{str(e)}"}

        with ThreadPoolExecutor(max_workers=min(4, len(files))) as ex:
            entries = list(ex.map(one, enumerate(files)))

        # 按空间分组，重新编号
        from collections import OrderedDict
        groups = OrderedDict()
        for e in entries:
            if e.get("ok"):
                groups.setdefault(e["space"], []).append(e)
            else:
                groups.setdefault("未识别", []).append(e)
        return jsonify({"count": len(entries), "entries": entries,
                        "spaces": {k: len(v) for k, v in groups.items()}})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"分析失败：{str(e)}"}), 500


ELEM_NAMES = ["柜体", "柜门", "门铰", "灯带", "电源适配器", "灯带开关", "圆弧板", "异形件"]


@app.route("/api/studio/export", methods=["POST"])
def studio_export():
    """工作台导出：Excel（内嵌图片）/ CSV。前端把编辑后的行以 JSON 提交"""
    try:
        payload = request.get_json(force=True)
        fmt = payload.get("format", "xlsx")
        rows = payload.get("rows", [])
        if not rows:
            return jsonify({"error": "没有可导出的数据"}), 400

        # 合并检测元素与手动勾选
        def elem_text(row):
            out = []
            for e in ELEM_NAMES:
                on = (row.get("manual_elements", {}).get(e) is True) or bool(row.get("elements", {}).get(e))
                if on:
                    out.append(e)
            return "、".join(out) if out else ""

        headers = ["空间", "柜名", "宽度(mm)", "高度(mm)", "深度(mm)", "颜色", "基材",
                   "柜体", "柜门", "门铰", "灯带", "电源适配器", "灯带开关", "圆弧板", "异形件",
                   "包含构件", "备注", "来源文件"]

        def row_values(r):
            em = r.get("manual_elements", {})
            detected = r.get("elements", {})
            def mark(e):
                return "√" if (em.get(e) is True or bool(detected.get(e))) else ""
            return [r.get("space", ""), r.get("cabinet", ""), r.get("width", ""),
                    r.get("height", ""), r.get("depth", ""), r.get("color", ""), r.get("material", "")] + \
                   [mark(e) for e in ELEM_NAMES] + [elem_text(r), r.get("note", ""), r.get("filename", "")]

        if fmt == "csv":
            import csv
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(headers)
            for r in rows:
                w.writerow(row_values(r))
            resp = Response(out.getvalue().encode("utf-8-sig"), mimetype="text/csv; charset=utf-8")
            resp.headers["Content-Disposition"] = "attachment; filename=cabinet_list.csv"
            return resp

        # Excel：内嵌图片
        import openpyxl
        from openpyxl.drawing.image import Image as XLImage
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "柜体清单"
        ws.append(headers)
        thin = Side(style="thin", color="C9D4E6")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        head_fill = PatternFill("solid", fgColor="2F5FE0")
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = border
        widths = [12, 14, 10, 10, 10, 12, 12, 8, 8, 8, 8, 12, 12, 10, 10, 30, 18, 22]
        for i, wd in enumerate(widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = wd
        ws.freeze_panes = "A2"

        import base64
        img_row = 2
        for r in rows:
            ws.append(row_values(r))
            for c in ws[img_row]:
                c.border = border
                c.alignment = Alignment(vertical="center", wrap_text=True)
            # 嵌图：放到"来源文件"右边一列
            dataurl = r.get("image", "")
            if dataurl and "," in dataurl:
                try:
                    b64 = dataurl.split(",", 1)[1]
                    raw = base64.b64decode(b64)
                    tmp = os.path.join(UPLOAD_DIR, f"img_{uuid.uuid4().hex}.png")
                    with open(tmp, "wb") as f:
                        f.write(raw)
                    xi = XLImage(tmp)
                    xi.width, xi.height = 90, 90
                    ws.add_image(xi, f"S{img_row}")
                except Exception:
                    pass
            img_row += 1
            ws.row_dimensions[img_row - 1].height = 68
        ws.column_dimensions["S"].width = 14

        bio = io.BytesIO()
        wb.save(bio)
        resp = Response(bio.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Content-Disposition"] = "attachment; filename=cabinet_list.xlsx"
        return resp
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"导出失败：{str(e)}"}), 500


@app.route("/api/quote/analyze", methods=["POST"])
def quote_analyze():
    """智能报价识别：上传草图/图片/CAD + 效果图链接 → 识别空间/尺寸/构件 → 返回报价器 rooms 结构"""
    try:
        files = [f for f in request.files.getlist("files") if f and f.filename]
        import re as _re
        # 效果图链接：既支持 form 字段 urls（JSON 数组），也支持逐条 url_N
        urls = []
        raw_urls = request.form.get("urls", "")
        if raw_urls:
            try:
                parsed = json.loads(raw_urls)
                if isinstance(parsed, list):
                    urls = [str(u).strip() for u in parsed if str(u).strip()]
            except Exception:
                urls = [u.strip() for u in _re.split(r"[\n,，]+", raw_urls) if u.strip()]
        for k in sorted(request.form.keys()):
            if k.startswith("url_"):
                urls.append(request.form[k].strip())

        if not files and not urls:
            return jsonify({"error": "请上传图片/CAD，或粘贴效果图链接"}), 400
        if len(files) + len(urls) > 40:
            return jsonify({"error": "一次最多处理 40 个文件/链接"}), 400

        # 酷家乐方案链接：单独字段 kujiale_urls；普通 urls 里若含酷家乐链接也归入。
        # 酷家乐分享页是 JS 渲染，尺寸在登录/授权接口后，无法直接抓取，仅作来源标注。
        kjl_raw = request.form.get("kujiale_urls", "")
        kjl_links = []
        if kjl_raw:
            try:
                p = json.loads(kjl_raw)
                if isinstance(p, list):
                    kjl_links = [str(u).strip() for u in p if str(u).strip()]
            except Exception:
                kjl_links = [u.strip() for u in _re.split(r"[\n,，]+", kjl_raw) if u.strip()]
        rest_urls = []
        for u in urls:
            if ("kujiale" in u.lower() or "酷家乐" in u
                    or _re.search(r"3FO[A-Za-z0-9]{8,}", u, _re.I)):
                kjl_links.append(u)
            else:
                rest_urls.append(u)
        urls = rest_urls
        kjl_links = [u for u in dict.fromkeys(kjl_links) if u]

        tasks = []  # (显示名, 数据bytes, 源url)
        for i, f in enumerate(files):
            tasks.append((f.filename, f.read(), None))
        for i, u in enumerate(urls):
            try:
                img = quote_ai.download_image(u)
                # 从 URL 推断文件名
                name = _re.sub(r"[?#].*$", "", u).rstrip("/").split("/")[-1] or f"效果图链接{i+1}"
                if not _re.search(r"\.(png|jpe?g|bmp|webp|tiff?)$", name, _re.I):
                    name += ".jpg"
                tasks.append((name, img, u))
            except Exception as e:
                tasks.append((f"链接{i+1}", None, u))
                # 记录为诊断错误
                pass

        # 图片单位选项（默认 mm）与空间描述（上传前提前选择材质/构件）
        unit = (request.form.get("unit") or "mm").strip().lower()
        if unit not in ("mm", "cm", "m"):
            unit = "mm"
        space_desc = (request.form.get("space_desc") or "").strip()[:1000]

        prices = None
        raw_prices = request.form.get("prices", "")
        if raw_prices:
            try:
                _p = json.loads(raw_prices)
                if isinstance(_p, list):
                    # 前端预设是 [{name,method,price}] 数组，后端需要 {name: price} 映射
                    prices = {str(x.get("name", "")).strip(): x.get("price", 0)
                              for x in _p if isinstance(x, dict) and x.get("name")}
                elif isinstance(_p, dict):
                    prices = _p
            except Exception:
                prices = None

        rooms, diag = [], []
        sheet_records = []
        for i, (name, data, src) in enumerate(tasks):
            if data is None:
                diag.append({"filename": name, "url": src, "error": "链接下载失败（不支持/超时/非图片）"})
                continue
            ext = os.path.splitext(name.lower())[1]
            # 酷家乐导出的报价清单（xlsx/xls/csv）：结构化尺寸，可信度最高
            if ext in ALLOWED_SHEET:
                kr = kujiale_parse.parse_kujiale_sheet(data, name)
                if kr.get("ok"):
                    sheet_records.extend(kr["records"])
                    diag.append({"filename": name, "space": "多行", "confidence": "high",
                                 "detected": [], "source_note":
                                 f"酷家乐清单：识别 {kr['rows_count']} 行结构化柜体尺寸，已参与同空间归并与自动矫正"})
                else:
                    diag.append({"filename": name, "error": kr.get("error", "清单解析失败")})
                continue
            room, d = quote_ai.analyze_one(name, data, i, prices, unit=unit)
            if room:
                if src:
                    d["url"] = src
                rooms.append(room)
                diag.append(d)
            else:
                diag.append(d)

        # 清单记录转成报价器 room，与图片/CAD 一起参与同空间归并
        if sheet_records:
            rooms.extend(quote_ai.rooms_from_kujiale_records(sheet_records, prices))

        # 酷家乐链接：解析方案ID/类型，仅作来源标注（如实说明限制）
        link_info = []
        for u in kjl_links:
            info = fusion.parse_kujiale_link(u)
            link_info.append(info)
            diag.append({"filename": "🔗 酷家乐方案 " + (info["design_id"] or "链接"),
                         "space": "来源标注", "confidence": "none", "detected": [],
                         "source_note": f"{info['type']}｜{info['limitation']}"})

        # 同空间归并去重：功能相同（同名）的小项与雷同 room 自动合并，尺寸交叉矫正
        rooms, merge_notes = quote_ai.merge_rooms(rooms)
        for mn in merge_notes:
            dim = mn.get("dims") or {}
            dtxt = "、".join(f"{k}={dim[k]}" for k in ("width", "height", "depth") if dim.get(k))
            if mn.get("dedup"):
                msg = f"「{mn['space']}」有 {mn['count']} 个来源识别为同一空间，已自动合并为 1 组并去除重复小项"
                if dtxt:
                    msg += f"；矫正后尺寸(mm)：{dtxt}"
                diag.append({"filename": "🔗 同空间去重", "space": mn["space"],
                             "confidence": "high", "detected": [], "merge_note": msg,
                             "dim_mm": dim})
            elif dtxt:
                diag.append({"filename": "🔗 尺寸矫正", "space": mn["space"],
                             "confidence": "high", "detected": [], "merge_note": f"尺寸交叉矫正(mm)：{dtxt}",
                             "dim_mm": dim})
            extra = [x for x in (mn.get("notes") or []) if "保留「" in x]
            if extra:
                diag.append({"filename": "🔗 同类项去重", "space": mn["space"],
                             "confidence": "high", "detected": [],
                             "source_note": "；".join(extra)})

        # 空间描述：在归并/尺寸矫正之后应用，保证「描述选啥就生成啥」优先级最高
        desc_res = quote_ai.apply_space_description(
            rooms, space_desc, prices or quote_ai.DEFAULT_PRICES)
        diag.extend(desc_res["diagnostics"])

        # 尺寸偏大检查：识别/矫正结果不符合现实家用柜尺寸时给出提示，方便人工更改
        size_warnings = []
        for r in rooms:
            dm = (r.get("_meta") or {}).get("dim_mm") or {}
            ws = quote_ai.check_size_plausibility(dm)
            if ws:
                size_warnings.append({"space": r.get("name"), "dims": dm, "warnings": ws})
                diag.append({"filename": "⚠ 尺寸偏大提示", "space": r.get("name"),
                             "confidence": "high", "detected": [],
                             "size_warning": "；".join(ws), "dim_mm": dm})

        return jsonify({
            "rooms": rooms,
            "diagnostics": diag,
            "count": len(rooms),
            "merged": len(merge_notes),
            "size_warnings": size_warnings,
            "kujiale_links": link_info,
            "prices": prices or quote_ai.DEFAULT_PRICES,
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"识别失败：{str(e)}"}), 500


@app.route("/api/fusion/analyze", methods=["POST"])
def fusion_analyze():
    """多源融合：图片 / CAD / 酷家乐导出清单 / 酷家乐链接 一起识别，
    按空间归并并交叉矫正尺寸。
    """
    try:
        files = [f for f in request.files.getlist("files") if f and f.filename]
        # 酷家乐链接：urls（JSON数组）或 url_N 或 kujiale_urls
        links = []
        raw = request.form.get("kujiale_urls", "") or request.form.get("urls", "")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    links = [str(u).strip() for u in parsed if str(u).strip()]
            except Exception:
                import re as _re
                links = [u.strip() for u in _re.split(r"[\n,，]+", raw) if u.strip()]
        for k in sorted(request.form.keys()):
            if k.startswith("url_"):
                links.append(request.form[k].strip())
        links = [u for u in links if u]

        if not files and not links:
            return jsonify({"error": "请至少上传图片/CAD/酷家乐清单，或粘贴酷家乐链接"}), 400

        records = []          # 供融合引擎的结构化记录
        diagnostics = []      # 前端逐项诊断
        link_info = []        # 酷家乐链接解析结果

        def add_record_from_rec(filename, r, source_type, ftype):
            dims = r.get("dims", {})
            space = size_extract.guess_space(filename, r.get("ocr_text", "")) or fusion.norm_space(filename)
            entry = studio.build_entry(filename, r.get("ocr_text", ""), dims,
                                       r.get("confidence", "none"), r.get("source", ""),
                                       len(records), ftype)
            records.append({
                "space": space if space != "其他" else entry["space"],
                "cabinet": entry["cabinet"],
                "dims": {k: dims.get(k) for k in ("width", "height", "depth")},
                "confidence": r.get("confidence", "none"),
                "source_type": source_type, "filename": filename,
                "color": entry["color"], "material": entry["material"],
                "elements": entry["elements"],
            })
            diagnostics.append({
                "filename": filename, "filetype": ftype, "source_type": source_type,
                "space": space, "dims": dims, "confidence": r.get("confidence", "none"),
                "linkage_notes": entry.get("linkage_notes", []),
            })

        for f in files:
            filename = f.filename
            ext = os.path.splitext(filename.lower())[1]
            data = f.read()
            try:
                if ext in ALLOWED_IMAGE:
                    r = ocr_extract.ocr_image(data)
                    add_record_from_rec(filename, r, "图片", "图片")
                elif ext == ".dxf":
                    r = ocr_extract.parse_dxf(data)
                    add_record_from_rec(filename, r, "CAD", "CAD/DXF")
                elif ext in ALLOWED_SHEET:
                    kr = kujiale_parse.parse_kujiale_sheet(data, filename)
                    if kr.get("ok"):
                        for rec in kr["records"]:
                            records.append(rec)
                        diagnostics.append({
                            "filename": filename, "filetype": "清单", "source_type": "酷家乐清单",
                            "space": "多行", "rows": kr["rows_count"], "confidence": "high",
                            "note": kr.get("note", ""),
                        })
                    else:
                        diagnostics.append({"filename": filename, "filetype": "清单",
                                            "error": kr.get("error", "清单解析失败")})
                elif ext in ALLOWED_PDF:
                    import fitz
                    doc = fitz.open(stream=data, filetype="pdf")
                    txt = "\n".join(p.get_text("text") for p in doc)
                    doc.close()
                    dims = size_extract.infer_dimensions(txt)
                    r = {"ocr_text": txt, "dims": {k: dims[k] for k in ("width", "height", "depth")},
                         "confidence": dims["confidence"], "source": dims["source"]}
                    add_record_from_rec(filename, r, "PDF", "PDF")
                else:
                    diagnostics.append({"filename": filename, "error": "格式不支持（图片/CAD/清单Excel/PDF）"})
            except Exception as e:
                diagnostics.append({"filename": filename, "error": f"识别失败：{str(e)}"})

        # 酷家乐链接：仅解析类型/ID，作为来源标注（不提供尺寸）
        for u in links:
            info = fusion.parse_kujiale_link(u)
            link_info.append(info)
            diagnostics.append({"filename": u, "filetype": "酷家乐链接", "source_type": "酷家乐链接",
                                "space": "待定", "confidence": "none", "link": info,
                                "note": info.get("limitation", "")})

        result = fusion.fuse_all(records)
        result["diagnostics"] = diagnostics
        result["kujiale_links"] = link_info
        result["source_weights"] = fusion.SOURCE_WEIGHT
        return jsonify(result)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"融合失败：{str(e)}"}), 500


@app.route("/api/compare", methods=["POST"])
def compare():
    try:
        if "pdf" not in request.files or "sheet" not in request.files:
            return jsonify({"error": "请同时上传 PDF 文件和报价表格"}), 400

        pdf_file = request.files["pdf"]
        sheet_file = request.files["sheet"]
        if not pdf_file.filename or not sheet_file.filename:
            return jsonify({"error": "文件名不能为空"}), 400
        if not allowed(pdf_file.filename, ALLOWED_PDF):
            return jsonify({"error": "PDF 文件格式不正确，请上传 .pdf 文件"}), 400
        if not allowed(sheet_file.filename, ALLOWED_SHEET):
            return jsonify({"error": "报价表格式不正确，请上传 .xlsx / .xls / .csv 文件"}), 400

        token = uuid.uuid4().hex
        pdf_path = os.path.join(UPLOAD_DIR, f"{token}_pdf.pdf")
        sheet_path = os.path.join(UPLOAD_DIR, f"{token}_sheet{os.path.splitext(sheet_file.filename)[1].lower()}")
        pdf_file.save(pdf_path)
        sheet_file.save(sheet_path)

        # 解析
        pdf_items = core.parse_pdf(pdf_path)
        sheet_items = core.parse_sheet(sheet_path)

        if not pdf_items and not sheet_items:
            return jsonify({
                "error": "未能从文件中识别出有效数据。请确认 PDF 含“尺寸/颜色/基材”表格，报价表含对应列。",
                "pdf_count": 0, "sheet_count": 0,
            }), 422

        results = core.match_and_compare(pdf_items, sheet_items)
        summary = core.summarize(results)
        data = [core.result_to_dict(r) for r in results]

        # 保留本次结果用于导出
        store = {
            "data": data,
            "summary": summary,
            "pdf_items": [i.to_dict() for i in pdf_items],
            "sheet_items": [i.to_dict() for i in sheet_items],
            "pdf_name": pdf_file.filename,
            "sheet_name": sheet_file.filename,
            "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        with open(os.path.join(UPLOAD_DIR, f"{token}_result.json"), "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, default=str)

        return jsonify({"token": token, "summary": summary, "data": data,
                        "pdf_items": store["pdf_items"], "sheet_items": store["sheet_items"],
                        "pdf_name": store["pdf_name"], "sheet_name": store["sheet_name"]})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"处理失败：{str(e)}"}), 500


@app.route("/api/export/<token>")
def export(token):
    """导出 CSV 报告"""
    path = os.path.join(UPLOAD_DIR, f"{token}_result.json")
    if not os.path.exists(path):
        return jsonify({"error": "结果不存在或已过期"}), 404
    with open(path, encoding="utf-8") as f:
        store = json.load(f)

    import csv
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["核对结果", "柜号/名称", "字段", "PDF值", "报价表值", "说明"])
    status_cn = {"match_ok": "一致", "diff": "差异", "only_pdf": "仅PDF有", "only_sheet": "仅报价表有"}
    for r in store["data"]:
        st = status_cn.get(r["status"], r["status"])
        if r["status"] in ("match_ok", "diff"):
            for fk, fname in FIELD_NAMES.items():
                fp = r["fields"].get(fk, {})
                if r["status"] == "diff" and fp.get("equal"):
                    continue
                note = "相同" if fp.get("equal") else "★ 不一致"
                w.writerow([st, r["key"], fname, fp.get("pdf", ""), fp.get("sheet", ""), note])
        elif r["status"] == "only_pdf":
            it = r.get("pdf_item") or {}
            w.writerow([st, r["key"], "整项", it.get("size_raw", ""),
                        "", "报价表中未找到该项"])
        else:
            it = r.get("sheet_item") or {}
            w.writerow([st, r["key"], "整项", "", it.get("size_raw", ""),
                        "PDF 中未找到该项"])

    resp = Response(out.getvalue().encode("utf-8-sig"), mimetype="text/csv; charset=utf-8")
    # Content-Disposition 头必须用 ASCII；中文文件名通过 filename* 的 UTF-8 编码传递
    resp.headers["Content-Disposition"] = (
        f"attachment; filename=report_{token[:8]}.csv; "
        f"filename*=UTF-8''%E6%A0%B8%E5%AF%B9%E6%8A%A5%E5%91%8A_{token[:8]}.csv"
    )
    return resp


@app.route("/api/health")
def health():
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True, use_reloader=False)
