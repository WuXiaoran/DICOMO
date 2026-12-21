# -*- coding: utf-8 -*-
"""生成演示用样例：PDF 柜体清单 + 报价 Excel（含故意制造的差异）"""
import os
import fitz
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(BASE, "examples")
os.makedirs(EX, exist_ok=True)

# ---------------- PDF：柜体尺寸/颜色/基材清单 ----------------
pdf_data = [
    ["柜号", "名称", "尺寸(宽*深*高mm)", "颜色", "基材"],
    ["A-01", "上柜", "600*400*720", "暖白色", "颗粒板"],
    ["A-02", "下柜", "600*400*800", "白色", "颗粒板"],
    ["B-01", "高柜", "400*600*2000", "木纹色", "多层板"],
    ["B-02", "抽屉柜", "800*450*600", "灰色", "颗粒板"],
    ["C-01", "阳台柜", "500*500*900", "暖白色", "密度板"],
]

# 用 TrueType 中文字体嵌入（保证浏览器 pdf.js 与本地 Python 都能提取文本）
# 先做字体子集化，只保留样例用到的汉字，避免 PDF 体积过大
from fontTools import subset
from fontTools.ttLib import TTFont as FTFont

SRC_FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
_needed = set("".join(cell for row in pdf_data for cell in row) + "全屋定制柜体清单（PDF）0123456789*:() ")
FONT = os.path.join(EX, "_subset_font.ttf")
try:
    fnt = FTFont(SRC_FONT, fontNumber=2)  # SC subfont
    options = subset.Options()
    options.flavor = None
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text="".join(_needed))
    subsetter.subset(fnt)
    fnt.save(FONT)
    fnt.close()
except Exception as e:
    print("字体子集化失败，使用原字体:", e)
    FONT = SRC_FONT

doc = fitz.open()
page = doc.new_page(width=595, height=842)  # A4
page.insert_font(fontname="noto", fontfile=FONT)
page.insert_text((40, 50), "全屋定制柜体清单（PDF）", fontname="noto", fontsize=18)

x0, y0 = 40, 90
col_w = [70, 80, 160, 80, 80]
row_h = 30

for ri, row in enumerate(pdf_data):
    x = x0
    for ci, cell in enumerate(row):
        rect = fitz.Rect(x, y0 + ri * row_h, x + col_w[ci], y0 + (ri + 1) * row_h)
        page.draw_rect(rect, color=(0.5, 0.5, 0.5), width=0.6)
        if ri == 0:
            page.draw_rect(rect, color=None, fill=(0.19, 0.33, 0.59), width=0.6)
        page.insert_text((x + 6, y0 + ri * row_h + 20), cell,
                         fontname="noto", fontsize=11,
                         color=(1, 1, 1) if ri == 0 else (0, 0, 0))
        x += col_w[ci]

doc.save(os.path.join(EX, "柜体清单.pdf"))
doc.close()

# ---------------- Excel：报价单（含差异 + 单边项）----------------
# 差异点：
#  A-01 尺寸 600*450*720（深不一致）、基材 多层板（不一致）
#  A-02 颜色 暖白色（PDF是白色 -> 暖白 vs 白 不一致）
#  B-01 尺寸书写顺序不同但数值一致（2000*400*600）-> 应判为一致
#  B-02 完全一致
#  C-01 报价表缺失（only_pdf）
#  D-01 报价表多出一项（only_sheet）
sheet_data = [
    ["编号", "货品名称", "规格尺寸", "饰面颜色", "板材材质", "单价", "数量"],
    ["A-01", "上柜", "600*450*720", "暖白色", "多层板", 320, 1],
    ["A-02", "下柜", "600*400*800", "暖白色", "颗粒板", 280, 1],
    ["B-01", "高柜", "2000*400*600", "木纹色", "多层板", 880, 1],
    ["B-02", "抽屉柜", "800*450*600", "灰色", "颗粒板", 460, 1],
    ["D-01", "书桌柜", "1200*600*750", "白色", "颗粒板", 690, 1],
]
df = pd.DataFrame(sheet_data[1:], columns=sheet_data[0])
df.to_excel(os.path.join(EX, "报价单.xlsx"), index=False, header=True)

# 清理临时子集字体
if os.path.exists(FONT) and FONT.endswith("_subset_font.ttf"):
    try:
        os.remove(FONT)
    except Exception:
        pass

print("样例已生成：")
for f in os.listdir(EX):
    print("  ", os.path.join(EX, f))
