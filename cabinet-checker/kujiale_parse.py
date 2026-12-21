# -*- coding: utf-8 -*-
"""酷家乐导出文件解析：
1) 酷家乐“定制报价清单/全屋家具清单”Excel（.xlsx/.xls/.csv）→ 结构化柜体尺寸
2) 酷家乐导出的图纸 DXF → 复用 ocr_extract.parse_dxf
3) 酷家乐分享链接 → 复用 fusion.parse_kujiale_link

目标：把酷家乐导出文件变成可与图片/CAD 交叉矫正尺寸的可信来源。
"""
import io
import re
import unicodedata

import size_extract
import fusion
import studio

# 酷家乐清单常见列名（做包含匹配，兼容“宽(mm)”“宽度”“W”等写法）
COL_SPACE = ["空间", "房间", "区域", "位置", "所属空间"]
COL_NAME = ["名称", "产品", "柜名", "单元柜", "类别", "品名", "产品名", "模型名"]
COL_W = ["宽", "宽度", "w", "width"]
COL_D = ["深", "深度", "进深", "d", "depth"]
COL_H = ["高", "高度", "h", "height"]
COL_MAT = ["材质", "基材", "材料", "颜色"]
COL_QTY = ["数量", "件数"]


def _norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    return s.replace("\u3000", " ").strip()


def _hit_col(header: str, candidates) -> bool:
    h = _norm(header).lower()
    for c in candidates:
        c = c.lower()
        if c == h:
            return True
        # 中文列做包含匹配；单字母/英文精确匹配加边界
        if len(c) >= 2 and c in h:
            return True
    return False


def _num(v):
    v = _norm(v).replace("mm", "").replace("MM", "").replace("米", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", v)
    if not m:
        return None
    try:
        f = float(m.group())
        return f if f > 0 else None
    except ValueError:
        return None


def parse_kujiale_sheet(file_bytes: bytes, filename: str) -> dict:
    """解析酷家乐导出的报价清单 Excel/CSV。
    返回 {ok, records:[{space,dims,source_type,...}], rows_count, note}
    """
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    try:
        if ext in ("xlsx", "xls"):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
            grid = []
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    grid.append(list(row))
        elif ext == "csv":
            import csv
            raw = file_bytes.decode("utf-8-sig", errors="ignore")
            grid = [r for r in csv.reader(io.StringIO(raw))]
        else:
            return {"ok": False, "error": "仅支持酷家乐导出的 .xlsx/.xls/.csv 清单"}
    except Exception as e:
        return {"ok": False, "error": f"清单读取失败：{e}"}

    if not grid:
        return {"ok": False, "error": "清单为空"}

    # 找表头行：含“宽/深/高”中至少两个，或含“名称+宽”
    header_idx, cols = None, {}
    for ri, row in enumerate(grid[:30]):
        cells = [_norm(c) for c in row]
        ci_w = next((i for i, c in enumerate(cells) if _hit_col(c, COL_W)), None)
        ci_d = next((i for i, c in enumerate(cells) if _hit_col(c, COL_D)), None)
        ci_h = next((i for i, c in enumerate(cells) if _hit_col(c, COL_H)), None)
        ci_n = next((i for i, c in enumerate(cells) if _hit_col(c, COL_NAME)), None)
        hits = sum(x is not None for x in (ci_w, ci_d, ci_h))
        if hits >= 2 or (ci_n is not None and ci_w is not None):
            header_idx = ri
            cols = {"w": ci_w, "d": ci_d, "h": ci_h, "name": ci_n,
                    "space": next((i for i, c in enumerate(cells) if _hit_col(c, COL_SPACE)), None),
                    "mat": next((i for i, c in enumerate(cells) if _hit_col(c, COL_MAT)), None),
                    "qty": next((i for i, c in enumerate(cells) if _hit_col(c, COL_QTY)), None)}
            break

    if header_idx is None:
        return {"ok": False, "error": "未找到尺寸表头（需含 宽/深/高 或 名称+宽 列）",
                "preview": [[str(c) for c in r] for r in grid[:5]]}

    records = []
    for row in grid[header_idx + 1:]:
        if not row or all(_norm(c) == "" for c in row):
            continue
        def cell(key):
            i = cols.get(key)
            return row[i] if i is not None and i < len(row) else None
        w, d, h = _num(cell("w")), _num(cell("d")), _num(cell("h"))
        if not any(x is not None for x in (w, d, h)):
            continue
        # 酷家乐清单顺序通常是 宽/深/高；若只有两个值，按 宽、高 兜底
        name = _norm(cell("name"))
        space_raw = _norm(cell("space")) or name or filename
        space = size_extract.guess_space(space_raw, "") or fusion.norm_space(space_raw)
        mat = _norm(cell("mat"))
        records.append({
            "space": space if space != "其他" else fusion.norm_space(name or filename),
            "cabinet": name,
            "dims": {"width": w, "height": h, "depth": d},
            "confidence": "high" if all(x is not None for x in (w, d, h)) else "medium",
            "source_type": "酷家乐清单",
            "filename": filename,
            "color": mat, "material": mat,
            "elements": {e: f"清单:{hit}" for e, hit in studio.detect_elements(name).items() if hit} if name else {},
        })

    if not records:
        return {"ok": False, "error": "表头已识别，但未读到有效尺寸行",
                "preview": [[str(c) for c in r] for r in grid[header_idx:header_idx + 5]]}
    return {"ok": True, "records": records, "rows_count": len(records),
            "header": [_norm(c) for c in grid[header_idx]], "note": "酷家乐清单尺寸列为结构化原始值，可信度最高"}


if __name__ == "__main__":
    # 造一个内存中的酷家乐清单做自测
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["空间", "名称", "宽", "深", "高", "材质", "数量"])
    ws.append(["主卧", "四门衣柜", 1800, 600, 2400, "暖白颗粒板", 1])
    ws.append(["餐厅", "餐边柜", 1600, 400, 900, "木纹多层板", 1])
    bio = io.BytesIO(); wb.save(bio)
    r = parse_kujiale_sheet(bio.getvalue(), "酷家乐全屋家具清单.xlsx")
    import json
    print(json.dumps(r, ensure_ascii=False, indent=2))
