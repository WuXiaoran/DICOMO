# -*- coding: utf-8 -*-
"""交期订单看板：门店代码隔离 + 在线更新 + 自动隐藏 + 订单大图。

挂载到现有 Flask 应用（app.py 里 register_blueprint），共用 5000 端口与已发布域名。
数据持久化在 board_data.json，图片在 static/board_img/。
"""
import os
import io
import re
import json
import uuid
import shutil
import time
import threading
from functools import wraps
from datetime import datetime, timedelta

from flask import (Blueprint, current_app, request, jsonify, render_template, session,
                   send_from_directory, abort)
from itsdangerous import BadData, URLSafeSerializer

from chat_entry import parse_chat, snapshot

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE, "board_data.json")
IMG_DIR = os.path.join(BASE, "static", "board_img")
os.makedirs(IMG_DIR, exist_ok=True)

bp = Blueprint("board", __name__)

ADMIN_DEFAULT = "admin888"
ALLOWED_IMG = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
OWNER_FIELDS = ["customer", "address", "finance_date", "order_no", "cabinet",
                "estimate_date", "progress", "same_batch", "designer",
                "ship_date", "logistics"]
SUPP_FIELDS = ["seq", "customer", "address", "order_no", "cabinet",
               "progress", "ship_date", "logistics"]
ALL_FIELDS = ["id", "type", "store", "seq", "customer", "address", "finance_date",
              "order_no", "cabinet", "estimate_date", "progress", "same_batch",
              "designer", "ship_date", "logistics", "image", "hidden", "updated_at",
              "owe_items", "ship2_date", "logistics2", "short_ship",
              # 订单号解析/校验/同步字段
              "order_type", "parsed_store", "order_year", "order_month", "order_ym",
              "order_seq", "check_status", "check_time", "check_reason"]

# 订单号解析规则：首字母 + 店铺代码(8) + 年月(YYMM) + 顺序号(4)。首字母严格五种，不增加其他。
ORDER_TYPE_LETTERS = {"Y": "衣柜单", "C": "橱柜单", "M": "木门单", "R": "软装单", "B": "标品单"}
ORDER_NO_RE = re.compile(r"^([YCMRB])([A-Za-z0-9]{8})(\d{2})(\d{2})(\d{4})$")

# 分类标签库：业主订单（欠货类）/ 补单清单（流程类），管理端可自行增删
DEFAULT_TAGS = {
    "owner": ["欠门板", "欠背板", "欠圆弧", "欠玻璃门"],
    "supplement": ["审图中", "报价中", "生产中", "已发货"],
}
DEFAULT_IMAGE_TITLES = {
    "owner": "DICOMO 客户订单生产状态",
    "supplement": "DICOMO 补单清单状态",
}
DEFAULT_DESIGNERS = ["李光辉", "潘俊巾", "黄桂芬"]
BRAND = "DICOMO"
LOGO_FILE = os.path.join(BASE, "static", "dicomo_logo.png")
GEN_DIR = os.path.join(BASE, "static", "board_gen")
os.makedirs(GEN_DIR, exist_ok=True)
os.makedirs(os.path.dirname(LOGO_FILE), exist_ok=True)

# 状态别名：搜索框/快速同步里写「完工」「审图」等自动归一到规范状态
STATUS_ALIASES = {
    "完工": "已完工", "已完工": "已完工", "完成": "已完工", "全部完工": "已完工",
    "审图": "审图中", "审图中": "审图中", "待审图": "审图中",
    "报价": "报价中", "报价中": "报价中",
    "生产": "生产中", "生产中": "生产中",
    "发货": "已发货", "已发货": "已发货", "全部发货": "已发货",
    "欠门板": "欠门板", "欠背板": "欠背板", "欠圆弧": "欠圆弧",
    "欠玻璃门": "欠玻璃门", "欠玻璃精品门": "欠玻璃门",
}

# 订单组键：同一业主 + 同一小区（地址）归为一组，只显示一次业主/地址
def group_key(o):
    return (str(o.get("customer") or "未填写业主"), str(o.get("address") or ""))

# 客户分组配色（前端按 index 取色，同一业主同色）
PALETTE = [
    {"bg": "#e8f1fd", "bar": "#3b7ddd", "fg": "#1b4f96"},
    {"bg": "#e6f6f2", "bar": "#2fa88a", "fg": "#126c58"},
    {"bg": "#fff0e6", "bar": "#e8833c", "fg": "#a6521a"},
    {"bg": "#f0ebfa", "bar": "#8b6ad6", "fg": "#5b3fa0"},
    {"bg": "#fce9f0", "bar": "#d95f92", "fg": "#9c2f60"},
    {"bg": "#e9f4e4", "bar": "#69a544", "fg": "#416f28"},
    {"bg": "#fdf3d9", "bar": "#c9a227", "fg": "#836715"},
    {"bg": "#e5f3f7", "bar": "#3c9bb5", "fg": "#1c6679"},
]


# ---------------- 数据存取 ----------------
def _seed():
    """按用户提供的两张表整理的初始示例数据（可在管理端在线修改）。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    S = "KT2026"
    owners = [
        # 业主名称, 地址, 财务入账, 订单号, 柜型, 预估完工, 进度, 同发, 设计师, 发货时间, 物流信息
        ("左良", "亚欧68栋231号", "2026/11/9", "MD250042811009", "木门", "2026-12-8", "全部完工", "是", "李光辉", "2026/12/4", "26120401"),
        ("左良", "亚欧68栋231号", "2026/11/9", "YDX2500428110010", "入户衣帽柜", "2026-12-9", "全部完工", "", "", "", ""),
        ("左良", "亚欧68栋231号", "2026/11/9", "YDX2500428110011", "入户玄关隔板(Cad)", "2026-12-9", "全部完工", "", "", "", ""),
        ("左良", "亚欧68栋231号", "2026/11/9", "YDX2500428110019", "衣柜", "2026-11-30", "全部完工", "", "", "", ""),
        ("清华园91栋111号", "清华园91栋111号", "2026/11/14", "YDX25001426110017", "衣柜", "2026-12-14", "全部完工", "", "潘俊巾", "2026/12/16", "26121601"),
        ("孙总", "风建园26栋2112号", "2026/10/27", "MDX25001426110024", "木门", "2026-11-24", "已发货", "是", "黄桂芬", "2026/11/19", "26111901"),
        ("孙总", "风建园26栋2112号", "2026/10/27", "YDX25001426110025", "衣柜", "2026-11-24", "已发货", "", "", "", ""),
        ("苏女士", "清华园91栋182号", "2026/11/30", "CDX25001426110025", "橱柜(若瑞单)", "2026-11-24", "已发货", "", "李光辉", "", ""),
        ("苏女士", "清华园91栋182号", "2026/11/30", "YDX25001426110031", "衣柜", "2026-12-30", "差2门、1个顶", "", "", "", ""),
        ("苏女士", "清华园91栋182号", "2026/11/30", "YDX25001426110032", "大柜", "2026-12-30", "差门板，差圆弧板，差圆弧", "", "", "", ""),
        ("苏女士", "清华园91栋182号", "2026/11/30", "YDX25001426110033", "橱柜", "2026-12-29", "差玻璃精品门", "", "", "", ""),
        ("赵刚", "华锐华庭72栋141号", "2026/12/18", "MD2500428110097", "木门", "2026-12-3", "差门板，差套线、门框", "", "李光辉", "", ""),
        ("赵刚", "华锐华庭72栋141号", "2026/12/18", "MD2500428110098", "橱柜", "2027-1-6", "差门板", "", "", "", ""),
        ("赵刚", "华锐华庭72栋141号", "2026/12/18", "MD2500428110100", "橱柜", "2027-1-6", "差门板，差见光件", "", "", "", ""),
    ]
    supps = [
        # 序号, 业主名称, 地址, 订单号, 柜型名称, 进度, 发货时间, 物流单号
        (29, "王裴斐", "亚欧首府38栋361室", "YDX25001426110015", "", "全部发货", "2026/11/13", "26111301"),
        (30, "孙亮", "风建园29栋292号", "MDX25001426110020", "补柜转角柜门铰链", "全部发货", "2026/11/18", "(德邦)DPK204012521486"),
        (31, "孙亮", "风建园29栋292号", "CDX25001426110021", "补柜间矮柜", "全部发货", "2026/11/18", "(德邦)DPK204012521486"),
        (32, "孙亮", "风建园29栋292号", "MDX25001426110022", "补入户门铰", "全部发货", "2026/11/16", "26111601"),
        (33, "李总", "清华园88栋212号", "CDX25001426110023", "补两根灯带", "全部发货", "2026/11/18", "(德邦)DPK204012521486"),
        (34, "李总", "清华园88栋212号", "YDX25001426110024", "补骨骼柜门与见光面", "全部发货", "2026/11/25", "26112501"),
        (35, "孙总", "风建园29栋292号", "YDX25001426110025", "补风建园292号三块层板(暗影黑橡)", "全部发货", "2026/11/16", "26111601"),
        (36, "孙亮", "风建园29栋292号", "MDX25001426110026", "补单", "全部发货", "2026/11/16", "26111601"),
        (37, "丁先生", "东湖公园11栋122", "YDX25001426110027", "背板(月牙白)", "全部发货", "2026/11/16", "顺丰SF1575615165260"),
        (38, "王敏", "华芳园43栋1单元141号", "YDX25001426110028", "补烟机活动层板，两个独立板，一个封板(月牙白)", "全部发货", "2026/11/18", "26111801"),
        (39, "左良", "亚欧68栋231号", "YDX25001426110035", "三合一木纹贴", "全部发货", "2026/12/14", "26121301"),
        (40, "吴先生", "四季名城26栋232号", "YDX25001426110035", "补展示柜空调主体格(月牙白和比例同橱柜)", "全部发货", "2026/11/21", "26111601"),
        (41, "左良", "清华园88栋212号", "MDX25001426110029", "补室内门扇(烤漆)", "发货", "2026/11/21", "26112001"),
        (42, "孙亮", "风建园29栋292号", "MDX25001426110037", "暗影黑橡圆弧门+连接条", "全部发货", "2026/12/2", "26120201"),
        (43, "马总", "凤建园29栋262号", "MDX25001426110038", "铝合金透气网", "全部发货", "2026/12/2", "26120201"),
        (44, "丁先生", "东湖公园11栋122", "YDX25001426110039", "补抽层隔板", "全部发货", "2026/12/7", "26120701"),
        (45, "李总", "清华园88栋212号", "YDX25001426110040", "补李总抽导分隔板", "全部发货", "2026/12/7", "26120701"),
        (46, "祁总", "东湖公园11栋122", "YDX25001426110041", "补烟机层板", "全部发货", "2026/12/7", "26120701"),
        (47, "了先生", "东湖公园11栋172号", "CDX25001426110039", "补封板", "全部发货", "2026/12/7", "26120701"),
        (48, "孙亮", "风建园29栋292号", "MDX25001426110042", "补普拉达绿板", "全部发货", "2026/12/11", "空运"),
        (49, "孙总", "凤建园26栋1111号", "MDX25001426120001", "补门，补踢脚线(比利胡桃)", "全部发货", "2026/12/13", "SF1075611656824"),
        (50, "孙总", "凤建园26栋2112号", "MDX25001426120002", "踢脚线", "全部发货", "2026/12/13", "26121301"),
        (51, "孙总", "凤建园26栋1111号", "YDX25001426120003", "护墙板", "全部发货", "2026/12/14", "26121401"),
        (52, "孙总", "凤建园26栋1111号", "YDX25001426120004", "护墙板", "全部发货", "2026/12/16", "26121601"),
        (53, "罗玉忠", "穗丰园54栋391号", "YDX25001426120005", "补一块背板", "全部发货", "2026/12/14", ""),
        (54, "孙总", "凤建园26栋2112号", "YDX25001426120009", "补一块高柜侧板", "全部发货", "2026/12/14", "26121401"),
        (55, "孙总", "凤建园26栋2112号", "MDX25001426120010", "补木门线条7根", "全部发货", "2026/12/14", ""),
        (56, "孙总", "穗丰园54栋391号", "MDX25001426120011", "补木板", "全部发货", "2026/12/16", "26121601"),
        (57, "孙总", "清华园91栋111号", "YDX25001426120012", "补木纹贴", "全部发货", "2026/12/16", "(德邦)DPK204012521486"),
        (58, "孟先生", "风建园29栋292号", "YDX25001426120013", "洗衣柜", "生产中", "", ""),
        (59, "罗玉忠", "穗丰园54栋391号", "CDX25001426120014", "KS-018免拉手", "开始打包装", "", ""),
        (60, "罗玉忠", "穗丰园54栋391号", "YDX25001426120016", "客厅阳台柜", "生产中", "", ""),
        (61, "王裴斐", "亚欧首府38栋361室", "YDX25001426120018", "补王裴斐的美容贴", "", "", ""),
        (62, "王敏", "华芳园43栋1单元141号", "MDX25001426120019", "补黑点门板+门", "待审图", "", ""),
        (63, "王敏", "华芳园43栋1单元141号", "MDX25001426120019", "补黑点门板+门", "待审图", "", ""),
    ]
    orders = []
    for i, r in enumerate(owners):
        o = {k: "" for k in ALL_FIELDS}
        o.update(dict(zip(OWNER_FIELDS, r)))
        o.update({"id": "o%03d" % (i + 1), "type": "owner", "store": S,
                  "seq": "", "image": "", "hidden": False, "updated_at": now})
        orders.append(o)
    for i, r in enumerate(supps):
        o = {k: "" for k in ALL_FIELDS}
        o.update(dict(zip(SUPP_FIELDS, r)))
        o.update({"id": "s%03d" % (i + 1), "type": "supplement", "store": S,
                  "finance_date": "", "estimate_date": "", "same_batch": "",
                  "designer": "", "image": "", "hidden": False, "updated_at": now})
        orders.append(o)
    return {
        "admin_password": ADMIN_DEFAULT,
        "stores": [{"code": S, "name": "奎屯店", "note": "初始门店代码，可在管理端修改"}],
        "orders": orders,
        "store_images": {},   # 门店代码 -> [图片文件名]，用于放原始表格大图
        "palette": PALETTE,
        "tags": {k: list(v) for k, v in DEFAULT_TAGS.items()},
        "progress_tags": list(DEFAULT_TAGS["owner"] + DEFAULT_TAGS["supplement"]),
        "image_titles": dict(DEFAULT_IMAGE_TITLES),
        "designers": list(DEFAULT_DESIGNERS),
        "trash": [],          # 误删订单回收站，可在管理端还原
        "saved_at": now,
    }


def load_data():
    if not os.path.exists(DATA_FILE):
        d = _seed()
        save_data(d)
        return d
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("stores", [])
        d.setdefault("orders", [])
        d.setdefault("store_images", {})
        d.setdefault("admin_password", ADMIN_DEFAULT)
        d.setdefault("palette", PALETTE)
        d.setdefault("tags", {k: list(v) for k, v in DEFAULT_TAGS.items()})
        d.setdefault("progress_tags", list(DEFAULT_TAGS["owner"] + DEFAULT_TAGS["supplement"]))
        d.setdefault("image_titles", dict(DEFAULT_IMAGE_TITLES))
        d.setdefault("designers", list(DEFAULT_DESIGNERS))
        d.setdefault("trash", [])
        return d
    except Exception:
        d = _seed()
        save_data(d)
        return d


def save_data(d):
    d["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DATA_FILE)


# ---------------- 隐藏规则 ----------------
def _parse_date(s):
    if not s:
        return None
    s = str(s).strip().replace("-", "/").replace(".", "/")
    m = re.search(r"(\d{4})\s*/\s*(\d{1,2})\s*/\s*(\d{1,2})", s)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        return None


def ship_status(o):
    """按物流/发货信息派生发货状态（展示用，不改写原始 progress 完工标记）。

    规则：
      - 欠货发（short_ship=是 或 owe_items 非空）：
          * 已填补发物流/补发时间 → 已发货（剩下要发的已补齐）
          * 仅填第一次物流 → 已发货（欠货发）
      - 非欠货发：有发货时间或物流单号 → 已发货
      - 否则 → 空（保持原业务状态）
    """
    owe = (str(o.get("short_ship") or "").strip() == "是" or
           bool(str(o.get("owe_items") or "").strip()))
    d1 = str(o.get("ship_date") or "").strip()
    l1 = str(o.get("logistics") or "").strip()
    d2 = str(o.get("ship2_date") or "").strip()
    l2 = str(o.get("logistics2") or "").strip()
    if owe:
        if d2 or l2:
            return "已发货"
        if d1 or l1:
            return "已发货（欠货发）"
        return ""
    if d1 or l1:
        return "已发货"
    return ""


def is_shipped(o):
    p = str(o.get("progress") or "")
    if "发货" in p:
        return True
    if ship_status(o):
        return True
    if ("完工" in p or "完成" in p) and str(o.get("ship_date") or "").strip():
        return True
    return False


def group_hidden(items, now=None):
    """整组（同一门店/清单/业主）全部已发货，且最近发货/更新距今超过 2 个月 → 自动隐藏。"""
    now = now or datetime.now()
    if not items:
        return False, ""
    if not all(is_shipped(x) for x in items):
        return False, ""
    dates = []
    for x in items:
        d = _parse_date(x.get("ship_date")) or _parse_date(x.get("updated_at"))
        if d:
            dates.append(d)
    if not dates:
        return False, ""
    latest = max(dates)
    if (now - latest).days > 60:
        return True, "全部已发货且最后一单发货超过 2 个月（%s）" % latest.strftime("%Y-%m-%d")
    return False, ""


def color_index(name):
    s = str(name or "")
    h = 0
    for ch in s:
        h = (h * 31 + ord(ch)) & 0x7fffffff
    return h % len(PALETTE)


def assign_adjacent_colors(seeds, n, window=3):
    """按输出顺序为分组分配颜色索引：任意连续 4 个分组颜色互不重复
    （即当前分组不能与前面 3 个分组的颜色相同，window=3）。"""
    used = []
    out = []
    for seed in seeds:
        c = color_index(seed) % n
        guard = 0
        while c in used[-window:] and guard < n:
            c = (c + 1) % n
            guard += 1
        out.append(c)
        used.append(c)
    return out


def _clean(o):
    d = {k: o.get(k, "") for k in ALL_FIELDS}
    d["ship_status"] = ship_status(o)
    d["month"] = month_of(o.get("finance_date"))
    return d


def month_of(s):
    """从下单时间取「YYYY年M月」，用于按月份归类订单；无日期返回空。"""
    d = _parse_date(s)
    return "%d年%d月" % (d.year, d.month) if d else ""


def month_of_order(o):
    """图片月份筛选用：优先生效下单时间，其次订单号内嵌年月(YYMM)，再次发货时间。"""
    mk = month_of(o.get("finance_date"))
    if mk:
        return mk
    m = ORDER_NO_RE.match(str(o.get("order_no") or "").strip().upper())
    if m:
        return "%d年%d月" % (2000 + int(m.group(3)), int(m.group(4)))
    mk = month_of(o.get("ship_date"))
    return mk or "未填月份"


# ---------------- 页面 ----------------
@bp.route("/board")
def board_page():
    return render_template("board.html", palette=PALETTE)


@bp.route("/board/admin")
def board_admin_page():
    return render_template("board_admin.html", palette=PALETTE)


# ---------------- 鉴权 ----------------
@bp.route("/board/api/auth", methods=["POST"])
def api_auth():
    d = load_data()
    code = (request.get_json(silent=True) or {}).get("code", "").strip()
    hit = next((s for s in d["stores"] if str(s.get("code", "")).strip().upper() == code.upper()), None)
    if not hit:
        return jsonify({"ok": False, "error": "门店代码不正确，请联系门店获取"}), 403
    session["board_store"] = hit["code"]
    return jsonify({"ok": True, "store": {"code": hit["code"], "name": hit.get("name", "")}})


@bp.route("/board/api/logout", methods=["POST"])
def api_logout():
    session.pop("board_store", None)
    return jsonify({"ok": True})


@bp.route("/board/api/me")
def api_me():
    code = session.get("board_store")
    d = load_data()
    hit = next((s for s in d["stores"] if s.get("code") == code), None)
    return jsonify({"ok": bool(hit), "store": ({"code": hit["code"], "name": hit.get("name", "")} if hit else None)})


@bp.route("/board/api/admin/login", methods=["POST"])
def api_admin_login():
    d = load_data()
    pw = (request.get_json(silent=True) or {}).get("password", "")
    if pw != d.get("admin_password", ADMIN_DEFAULT):
        return jsonify({"ok": False, "error": "管理密码不正确"}), 403
    session["board_admin"] = True
    return jsonify({"ok": True})


@bp.route("/board/api/admin/logout", methods=["POST"])
def api_admin_logout():
    session.pop("board_admin", None)
    return jsonify({"ok": True})


# ---------------- 客户查看 ----------------
@bp.route("/board/api/view")
def api_view():
    code = session.get("board_store")
    d = load_data()
    hit = next((s for s in d["stores"] if s.get("code") == code), None)
    if not hit:
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    typ = request.args.get("type", "owner")
    if typ not in ("owner", "supplement"):
        typ = "owner"
    now = datetime.now()
    rows = [o for o in d["orders"] if o.get("store") == code and o.get("type") == typ]
    # 按「同一业主 + 同一小区」分组：同组只显示一次业主名/地址，单号规整到一起
    groups = {}
    for o in rows:
        groups.setdefault(group_key(o), []).append(o)
    out = []
    for (name, addr), items in groups.items():
        auto, reason = group_hidden(items, now)
        manual = any(bool(x.get("hidden")) for x in items)
        if typ == "supplement":
            # 补单清单沿用原始序号（seq），序号相同再按下单时间
            def sk(x):
                seq = str(x.get("seq") or "").strip()
                return (0, int(seq), "") if seq.isdigit() else (1, 0, str(x.get("order_no") or ""))
            items_sorted = sorted(items, key=sk)
        else:
            # 业主订单：按下单时间升序，同一天按单号，便于按月归类
            def ok(x):
                dt = _parse_date(x.get("finance_date"))
                return (0, dt, "") if dt else (1, datetime.max, str(x.get("order_no") or ""))
            items_sorted = sorted(items, key=ok)
        out.append({
            "key": name + "||" + addr,
            "customer": name,
            "address": addr,
            "color": color_index(name),
            "hidden": bool(auto or manual),
            "auto_hidden": auto,
            "hide_reason": reason if auto else ("手动隐藏" if manual else ""),
            "items": [_clean(x) for x in items_sorted],
        })
    out.sort(key=lambda g: (g["hidden"], g["customer"], g["address"]))
    imgs = d.get("store_images", {}).get(code, [])
    return jsonify({"ok": True, "store": {"code": code, "name": hit.get("name", "")},
                    "type": typ, "groups": out,
                    "hidden_count": sum(1 for g in out if g["hidden"]),
                    "palette": d.get("palette", PALETTE),
                    "tags": (d.get("tags") or DEFAULT_TAGS).get(typ, []),
                    "progress_tags": d.get("progress_tags", []),
                    "store_images": imgs,
                    "saved_at": d.get("saved_at", "")})


# ---------------- 管理端 ----------------
def _require_admin():
    if not session.get("board_admin"):
        return False
    return True


# The deployed Flask server is threaded. Keep read/check/write together for all
# routes sharing board_data.json and its temporary file.
_write_lock = threading.RLock()


def _serialized_write(handler):
    @wraps(handler)
    def locked(*args, **kwargs):
        with _write_lock:
            return handler(*args, **kwargs)
    return locked


@bp.route("/board/api/admin/data")
def api_admin_data():
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    d = load_data()
    now = datetime.now()
    # 统计各门店/清单/业主的自动隐藏情况
    stats = {}
    for code in [s["code"] for s in d["stores"]]:
        for typ in ("owner", "supplement"):
            rows = [o for o in d["orders"] if o.get("store") == code and o.get("type") == typ]
            g = {}
            for o in rows:
                g.setdefault(group_key(o), []).append(o)
            hidden = sum(1 for items in g.values() if group_hidden(items, now)[0])
            stats[code + "|" + typ] = {"groups": len(g), "orders": len(rows), "auto_hidden": hidden}
    return jsonify({"ok": True, "data": d, "stats": stats})


@bp.route("/board/api/admin/save", methods=["POST"])
@_serialized_write
def api_admin_save():
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    payload = request.get_json(silent=True) or {}
    nd = payload.get("data")
    if not isinstance(nd, dict):
        return jsonify({"ok": False, "error": "数据格式错误"}), 400
    old = load_data()
    # 保留不可由前端随意覆盖的字段
    nd["admin_password"] = payload.get("admin_password") or old.get("admin_password", ADMIN_DEFAULT)
    nd["palette"] = old.get("palette", PALETTE)
    nd.setdefault("stores", [])
    nd.setdefault("orders", [])
    nd.setdefault("store_images", {})
    # 分类进度标签库：业主订单 / 补单清单各自独立，可增删，客户端同步
    raw = nd.get("tags") if isinstance(nd.get("tags"), dict) else {}
    clean = {}
    for typ in ("owner", "supplement"):
        arr, seen = [], set()
        for t in (raw.get(typ) or []):
            t = str(t).strip()
            if t and t not in seen:
                seen.add(t); arr.append(t)
        clean[typ] = arr
    nd["tags"] = clean
    flat = []
    for typ in ("owner", "supplement"):
        for t in clean[typ]:
            if t not in flat:
                flat.append(t)
    nd["progress_tags"] = flat
    it = nd.get("image_titles") if isinstance(nd.get("image_titles"), dict) else {}
    nd["image_titles"] = {
        "owner": str(it.get("owner") or DEFAULT_IMAGE_TITLES["owner"]).strip(),
        "supplement": str(it.get("supplement") or DEFAULT_IMAGE_TITLES["supplement"]).strip(),
    }
    # 设计师标签库（可增删，订单行可点选）
    raw_dsg = nd.get("designers") if isinstance(nd.get("designers"), list) else old.get("designers", list(DEFAULT_DESIGNERS))
    clean_dsg = []
    for x in (raw_dsg or []):
        x = str(x).strip()
        if x and x not in clean_dsg:
            clean_dsg.append(x)
    nd["designers"] = clean_dsg
    # 回收站：误删订单可还原
    nd["trash"] = nd.get("trash") or []
    # 规范订单字段与 id
    def norm_order(o):
        for k in ALL_FIELDS:
            o.setdefault(k, "")
        if o.get("type") not in ("owner", "supplement"):
            o["type"] = "owner"
        if not o.get("updated_at"):
            o["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        o["hidden"] = bool(o.get("hidden"))
        return o
    seen = set()
    for o in nd["orders"]:
        norm_order(o)
        if not o.get("id"):
            o["id"] = "n" + uuid.uuid4().hex[:10]
        if o["id"] in seen:
            o["id"] = o["id"] + "_" + uuid.uuid4().hex[:4]
        seen.add(o["id"])
    for o in nd["trash"]:
        norm_order(o)
        if not o.get("id"):
            o["id"] = "t" + uuid.uuid4().hex[:10]
    # 门店代码唯一且不为空
    codes = set()
    for s in nd["stores"]:
        s["code"] = str(s.get("code") or "").strip().upper()
        if not s["code"] or s["code"] in codes:
            s["code"] = "S" + uuid.uuid4().hex[:6].upper()
        codes.add(s["code"])
    save_data(nd)
    return jsonify({"ok": True, "saved_at": nd["saved_at"],
                    "orders": len(nd["orders"]), "stores": len(nd["stores"])})


# ---------------- 聊天录入：仅修改已有订单进度 ----------------
@bp.route("/board/api/admin/chat/preview", methods=["POST"])
@bp.route("/board/api/admin/chat/apply", methods=["POST"])
@bp.route("/board/api/admin/chat/undo", methods=["POST"])
def api_admin_chat():
    if not _require_admin():
        return jsonify(ok=False, error="请先登录管理端"), 401
    p = request.get_json(silent=True)
    if not isinstance(p, dict) or p.get("type") not in ("owner", "supplement"):
        return jsonify(ok=False, error="请选择清单"), 400
    store, typ = p.get("store"), p["type"]
    action = request.path.rsplit("/", 1)[-1]
    with _write_lock:
        d = load_data()
        if not store or not any(s.get("code") == store for s in d["stores"]):
            return jsonify(ok=False, error="门店不存在"), 400
        orders = [o for o in d["orders"] if o.get("store") == store and o.get("type") == typ]
        if action == "preview":
            text = p.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 50000:
                return jsonify(ok=False, error="请粘贴 1 至 50000 字的订单内容"), 400
            return jsonify(ok=True, **parse_chat(text, orders))
        return _change_chat_progress(d, orders, p, action == "undo")


def _change_chat_progress(data, orders, payload, undo):
    # Keep the previous values in the caller's signed receipt, not in business data.
    signer = URLSafeSerializer(current_app.secret_key, salt="board-chat-undo")
    scope = [payload["store"], payload["type"]]
    if undo:
        try:
            receipt = signer.loads(payload.get("receipt") or "")
        except (BadData, TypeError, AttributeError):
            return jsonify(ok=False, error="撤销凭据无效"), 400
        if receipt["scope"] != scope:
            return jsonify(ok=False, error="请切换回原门店和清单"), 400
        changes = receipt["changes"]
    else:
        changes = payload.get("changes")
    if not isinstance(changes, list) or not changes:
        return jsonify(ok=False, error="请选择需要更新的订单"), 400
    by_id = {o["id"]: o for o in orders if o.get("id")}
    pending = []
    for change in changes:
        if not isinstance(change, dict) or not isinstance(change.get("before"), dict):
            return jsonify(ok=False, error="缺少原订单信息"), 400
        before = change["before"]
        order = by_id.pop(str(before.get("id") or ""), None)
        if not order or not order.get("order_no") or (order if undo else snapshot(order)) != before:
            return jsonify(ok=False, error="订单重复、已变更或已移除，本次未写入。请重新核对。"), 409
        status = change.get("progress")
        if not isinstance(status, str) or (not undo and not status.strip()):
            return jsonify(ok=False, error="新状态不能为空"), 400
        pending.append((order, status if undo else status.strip()))

    changed, reverse = [], []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
    for order, status in pending:
        old = order.get("progress") or ""
        if old == status:
            continue
        order.update(progress=status, updated_at=now)
        changed.append(snapshot(order))
        if not undo:
            reverse.append({"before": order, "progress": old})
    if changed:
        save_data(data)
    token = signer.dumps({"scope": scope, "changes": reverse}) if reverse else ""
    return jsonify(ok=True, changed=changed, receipt=token, saved_at=data.get("saved_at"))


# ---------------- 快速同步（搜索框/分类输入框直接改单） ----------------
def _parse_sync_line(line):
    """从一行自由文本中抽出 单号 / 状态 / 物流 / 发货日期。"""
    s = str(line or "").strip()
    if not s:
        return None
    m = re.search(r"[A-Za-z]{1,8}-?\d{8,}", s) or re.search(r"\b\d{9,}\b", s)
    if not m:
        return None
    no = m.group(0).upper()
    rest = s.replace(m.group(0), " ")
    dm = re.search(r"\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2}|\d{1,2}[-/\.]\d{1,2}", rest)
    ship_date = ""
    if dm:
        ship_date = dm.group(0)
        rest = rest.replace(dm.group(0), " ")
    lm = re.search(r"(?:SF|DPK|德邦|空运)[A-Za-z0-9()（）]*|\b\d{8,}\b", rest, re.I)
    logistics = ""
    if lm:
        logistics = lm.group(0)
        rest = rest.replace(lm.group(0), " ")
    status = ""
    for k in sorted(STATUS_ALIASES, key=len, reverse=True):
        if k in rest:
            status = STATUS_ALIASES[k]
            break
    return {"no": no, "status": status, "logistics": logistics, "ship_date": ship_date}


@bp.route("/board/api/admin/quick_sync", methods=["POST"])
@_serialized_write
def api_admin_quick_sync():
    """把「单号 状态 物流」自由文本 + 分类输入框一次性同步到门店已有订单（或新增）。"""
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    d = load_data()
    store = str(p.get("store") or "")
    typ = p.get("type", "owner")
    if typ not in ("owner", "supplement"):
        typ = "owner"
    if not any(s.get("code") == store for s in d["stores"]):
        return jsonify({"ok": False, "error": "门店不存在"}), 400
    add_status = STATUS_ALIASES.get(str(p.get("add_status") or "").strip(),
                                   str(p.get("add_status") or "").strip())
    remove_status = str(p.get("remove_status") or "").strip()
    ship_info = str(p.get("ship_info") or "").strip()
    ship_date = str(p.get("ship_date") or "").strip()
    allow_create = bool(p.get("allow_create", True))
    new_customer = str(p.get("new_customer") or "").strip()
    new_address = str(p.get("new_address") or "").strip()
    designer = str(p.get("designer") or "").strip()
    gk = str(p.get("group_key") or "")
    by_no = {str(o.get("order_no") or "").upper(): o
             for o in d["orders"] if o.get("store") == store and o.get("type") == typ}
    # 目标单号：自由文本解析 + 前端传来的搜索结果单号
    parsed, targets = [], []
    for line in str(p.get("text") or "").splitlines():
        r = _parse_sync_line(line)
        if r:
            parsed.append(r)
            targets.append(r["no"])
    for no in (p.get("target_nos") or []):
        no = str(no).strip().upper()
        if no and no not in targets:
            targets.append(no)
    if not targets:
        return jsonify({"ok": False, "error": "请先写单号，或在搜索框里筛出订单"}), 400
    pmap = {r["no"]: r for r in parsed}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    common = {}
    if gk:
        cand = [o for o in d["orders"] if o.get("store") == store and o.get("type") == typ
                and group_key(o) == gk]
        if cand:
            for k in ("customer", "address", "finance_date", "estimate_date", "designer",
                      "same_batch", "ship_date", "logistics"):
                common[k] = cand[0].get(k, "")
        else:
            parts = gk.split("||")
            common = {"customer": parts[0], "address": parts[1] if len(parts) > 1 else ""}
    else:
        common = {"customer": new_customer or "新客户"}
        if new_address:
            common["address"] = new_address
    updated, created, cleared = [], [], []
    for no in targets:
        r = pmap.get(no, {})
        o = by_no.get(no)
        if not o:
            if not allow_create:
                continue
            o = {k: "" for k in ALL_FIELDS}
            o.update({"id": "n" + uuid.uuid4().hex[:10], "type": typ, "store": store,
                      "order_no": no, "hidden": False, "updated_at": now})
            o.update(common)
            d["orders"].append(o)
            by_no[no] = o
            created.append(no)
        else:
            updated.append(no)
        st = r.get("status") or add_status
        if st:
            o["progress"] = st
        if remove_status and remove_status in str(o.get("progress") or "") and not st:
            o["progress"] = ""
            cleared.append(no)
        lg = r.get("logistics") or ship_info
        sd = r.get("ship_date") or ship_date
        if lg:
            o["logistics"] = lg
        if sd:
            o["ship_date"] = sd
        if designer:
            o["designer"] = designer
        o["updated_at"] = now
    if not (updated or created):
        return jsonify({"ok": False, "error": "没有可同步的订单（单号不存在且未允许新增）"}), 400
    save_data(d)
    msg = "已同步 %d 单" % (len(updated) + len(created))
    if created:
        msg += "，新增 %d 单" % len(created)
    if cleared:
        msg += "，清除未完工状态 %d 单" % len(cleared)
    if add_status:
        msg += "，状态统一为「%s」" % add_status
    if ship_info:
        msg += "，物流写入「%s」" % ship_info
    return jsonify({"ok": True, "message": msg, "updated": updated,
                    "created": created, "cleared": cleared})


# ---------------- 一键生成发给客户的订单状态图片 ----------------
def _font(size, bold=False):
    from PIL import ImageFont
    path = "/usr/share/fonts/opentype/noto/NotoSansCJK-%s.ttc" % ("Bold" if bold else "Regular")
    try:
        return ImageFont.truetype(path, size, index=2)
    except Exception:
        return ImageFont.load_default()


def _status_color(p):
    p = str(p or "")
    if "发货" in p or "完工" in p or "完成" in p:
        return "#137a51"
    if "欠" in p or "差" in p:
        return "#b3372f"
    return "#a2600f"


def _fit_text(dr, text, font, max_w):
    """按像素宽度截断文本并加省略号，防止长中文/物流单号溢出画布或与右侧标签重叠。"""
    text = str(text if text is not None else "")
    if not text:
        return ""
    try:
        if dr.textlength(text, font=font) <= max_w:
            return text
        ell = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if dr.textlength(text[:mid] + ell, font=font) <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ell
    except Exception:
        return text[:24]


def _wrap_text(dr, text, font, max_w):
    """按像素宽度自动换行，绝不省略。中文逐字断行，英文/数字尽量整词不拆。返回行列表。"""
    text = str(text if text is not None else "")
    if text == "":
        return [""]
    max_w = max(24, int(max_w))
    lines, cur = [], ""
    # 以空白/标点为优先断点，逐"词"累加；中文无空格时退化为逐字
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*|\s+|.", text)
    for tok in tokens:
        trial = cur + tok
        try:
            w = dr.textlength(trial, font=font)
        except Exception:
            w = len(trial) * 12
        if w <= max_w or not cur:
            cur = trial
        else:
            # 若当前仅空白且仍超宽，强制放下（极端长串）
            lines.append(cur.rstrip())
            cur = tok.lstrip() if tok.strip() else ""
    if cur.strip() or not lines:
        lines.append(cur.rstrip())
    return lines or [""]


def _draw_lines(dr, lines, x, y, font, fill, line_h):
    for i, ln in enumerate(lines):
        dr.text((x, y + i * line_h), ln, fill=fill, font=font)
    return len(lines) * line_h


def render_board_image(d, store, typ, months=None):
    """按门店/清单渲染手机易读长图：DICOMO logo + 可编辑标题，文字全量显示自动换行不省略。
    - 业主单：月份大项（居中）→ 业主卡片（业主名/地址/设计师）→ 订单
    - 补单：无月份、无圆形序号，按地址配色区分不同订单
    - 通用：已发货且发货时间距今超过 3 个月的订单自动隐藏，不显示
    - months：可选月份筛选（["2026年12月"]），只生成所选月份的订单
    """
    from PIL import Image, ImageDraw
    W, PAD = 820, 28
    palette = d.get("palette", PALETTE)
    rows = [o for o in d["orders"] if o.get("store") == store and o.get("type") == typ]
    # 图片自动隐藏：已发货 且 发货时间距今超过 3 个月的订单不显示（仅影响图片，不改数据）
    cutoff = datetime.now() - timedelta(days=90)
    def _too_old_shipped(o):
        if not ship_status(o):
            return False
        sd = _parse_date(o.get("ship_date"))
        return bool(sd and sd < cutoff)
    rows = [o for o in rows if not _too_old_shipped(o)]
    if months:
        mset = {str(x).strip() for x in months if str(x).strip()}
        if mset:
            rows = [o for o in rows if month_of_order(o) in mset]
    items = sorted({group_key(o) for o in rows})
    store_name = next((s.get("name", "") for s in d["stores"] if s.get("code") == store), store)
    title = (d.get("image_titles") or DEFAULT_IMAGE_TITLES).get(typ, "DICOMO 订单状态")

    def order_sort(x):
        if typ == "supplement":
            seq = str(x.get("seq") or "").strip()
            return (0, int(seq), str(x.get("order_no") or "")) if seq.isdigit() else (1, 0, "")
        dt = _parse_date(x.get("finance_date"))
        return (0, dt, str(x.get("order_no") or "")) if dt else (1, datetime.max, "")

    def month_key(mk):
        m = re.search(r"(\d{4})年(\d{1,2})月", mk)
        return (1, 0, 0) if not m else (0, int(m.group(1)), int(m.group(2)))

    # 构建绘图操作序列：month / group / order
    month_buckets = {}
    for o in rows:
        mk = month_of(o.get("finance_date")) or "未填月份"
        month_buckets.setdefault(mk, []).append(o)
    ops = [("top",)]

    def add_owner_groups(bucket_rows):
        mg = {}
        for o in bucket_rows:
            mg.setdefault(group_key(o), []).append(o)
        for key, lst in sorted(mg.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            # 补单图按「地址」配色区分不同订单；业主单仍按业主名配色
            ci_src = key[1] if (typ == "supplement" and key[1]) else key[0]
            # 业主组头部要显示设计师：取该组首个非空设计师（同组通常同一设计师）
            designer = ""
            for _o in lst:
                _dn = str(_o.get("designer") or "").strip()
                if _dn:
                    designer = _dn
                    break
            ops.append(("group", key, ci_src, designer))
            seq = 0
            for o in sorted(lst, key=order_sort):
                seq += 1
                ops.append(("order", o, seq))

    if typ == "supplement":
        add_owner_groups(rows)
    else:
        for mk in sorted(month_buckets, key=month_key):
            ops.append(("month", mk))
            add_owner_groups(month_buckets[mk])

    # 生成图片配色：按画面中分组出现顺序分配，相邻 4 个分组颜色不重复
    _gn = len(palette) or len(PALETTE)
    _gidx = [i for i, op in enumerate(ops) if op[0] == "group"]
    _gcolors = assign_adjacent_colors([ops[i][2] for i in _gidx], _gn)
    for i, c in zip(_gidx, _gcolors):
        ops[i] = ("group", ops[i][1], c, ops[i][3])

    # 字体
    f_title, f_group, f_no, f_txt, f_small = _font(36, True), _font(30, True), _font(28, True), _font(24), _font(22)
    LINE_H, SMALL_LINE_H = 34, 30
    MONTH_HEAD_H, GROUP_HEAD_H = 52, 82   # 业主头部加高：业主名 + 地址 + 设计师三行
    GAP_AFTER_CARD, CARD_PAD, FOOTER_H, TOP_Y = 16, 22, 96, 160
    X = PAD + 22                       # 卡片内文字左边距
    CARD_RIGHT = W - PAD - 20          # 卡片内文字右边距
    TEXT_W = CARD_RIGHT - X            # 明细可用宽度

    def order_lines(o):
        """返回该订单卡片所有明细行 [(text, font, color, line_h), ...]，全部不省略。"""
        out = []
        l1 = "下单 %s   预计完工 %s" % (o.get("finance_date") or "—", o.get("estimate_date") or "—")
        if typ == "supplement":
            l1 = "柜型 %s" % (o.get("cabinet") or "—")
        out.append((l1, f_txt, "#4a576c", LINE_H))
        out.append(("发货时间 %s   物流 %s" % (o.get("ship_date") or "—", o.get("logistics") or "—"),
                    f_txt, "#4a576c", LINE_H))
        if o.get("owe_items") or o.get("logistics2") or o.get("ship2_date"):
            l3 = "还欠 %s   补发 %s / %s" % (o.get("owe_items") or "—",
                                          o.get("ship2_date") or "—", o.get("logistics2") or "—")
            if o.get("short_ship"):
                l3 = "【欠货发·已发货】" + l3
            out.append((l3, f_txt, "#b3372f", LINE_H))
        return out

    # 画布尺寸用 PIL 临时 draw 预演，保证与实际绘制一致
    probe = Image.new("RGB", (W, 10))
    pd = ImageDraw.Draw(probe)
    TOP_EXTRA = 6                      # 首行顶部内边距
    def card_height(o):
        h = 14 + TOP_EXTRA             # 单号行 + 上边距
        for text, font, color, lh in order_lines(o):
            n = len(_wrap_text(pd, text, font, TEXT_W))
            h += n * lh + 6
        return h + CARD_PAD

    yh = TOP_Y
    for op in ops[1:]:
        if op[0] == "month":
            yh += MONTH_HEAD_H
        elif op[0] == "group":
            yh += GROUP_HEAD_H
        else:
            yh += card_height(op[1]) + GAP_AFTER_CARD
    H = yh + FOOTER_H
    img = Image.new("RGB", (W, H), "#ffffff")
    dr = ImageDraw.Draw(img)

    # 顶部品牌区
    try:
        logo = Image.open(LOGO_FILE).convert("RGB")
        lh = 62
        logo = logo.resize((int(logo.width * lh / logo.height), lh))
        img.paste(logo, (PAD, 22))
    except Exception:
        dr.text((PAD, 26), "DICOMO", fill="#1e293b", font=f_title)
    for i, ln in enumerate(_wrap_text(dr, title, f_title, (W - 2 * PAD) - 20)):
        dr.text((PAD, 98 + i * 44), ln, fill="#1e293b", font=f_title)
    dr.text((W - PAD - 300, 30), _wrap_text(dr, store_name, f_txt, 290)[0], fill="#7b879c", font=f_txt)
    dr.text((W - PAD - 300, 64), "更新 " + (d.get("saved_at") or datetime.now().strftime("%Y-%m-%d %H:%M")),
            fill="#7b879c", font=f_small)
    dr.line([(PAD, 146), (W - PAD, 146)], fill="#e3e8f0", width=2)

    y = TOP_Y
    for op in ops[1:]:
        if op[0] == "month":
            mlabel = op[1]
            dr.rounded_rectangle([(PAD, y), (W - PAD, y + 46)], radius=10, fill="#263b5e")
            dr.rounded_rectangle([(PAD, y), (PAD + 8, y + 46)], radius=4, fill="#7fb2f0")
            ml_w = dr.textlength(mlabel, font=f_group)
            dr.text(((W - ml_w) / 2, y + 8), mlabel, fill="#ffffff", font=f_group)
            y += MONTH_HEAD_H
            continue
        if op[0] == "group":
            name, addr, ci = op[1][0], op[1][1], op[2]
            designer = op[3] if len(op) > 3 else ""
            c = palette[ci % len(palette)]
            dr.rounded_rectangle([(PAD + 12, y), (W - PAD - 6, y + 70)], radius=9, fill=c["bg"])
            dr.rounded_rectangle([(PAD + 12, y), (PAD + 19, y + 70)], radius=4, fill=c["bar"])
            avail = (W - PAD - 20) - (PAD + 28) - 12
            # 第一行业主名（尽量完整）
            name_show = _wrap_text(dr, name, f_group, avail)[0]
            dr.text((PAD + 28, y + 6), name_show, fill=c["fg"], font=f_group)
            # 第二行：地址 · 设计师（地址在前，设计师在后）
            info_bits = []
            if addr and addr != name:
                info_bits.append("地址 " + addr)
            if designer:
                info_bits.append("设计师 " + designer)
            if info_bits:
                info_txt = "   ·   ".join(info_bits)
                info_show = _wrap_text(dr, info_txt, f_small, avail)[0]
                dr.text((PAD + 28, y + 42), info_show, fill=c["fg"], font=f_small)
            y += GROUP_HEAD_H
            continue
        o = op[1]
        ch = card_height(o)
        dr.rounded_rectangle([(PAD + 6, y), (W - PAD - 6, y + ch)], radius=9,
                             fill="#fafbfe", outline="#e3e8f0", width=1)
        # 不显示任何序号数字（表格与图片统一去掉序号）
        cx = X
        # 单号 + 状态标签（同一行，状态在右）
        ss = ship_status(o)
        ptxt = ss or str(o.get("progress") or "")
        status_right = CARD_RIGHT
        status_w = 0
        if ptxt:
            status_w = dr.textlength(ptxt, font=f_small)
        no_max = max(140, (status_right - status_w - 26) - cx)
        no_lines = _wrap_text(dr, str(o.get("order_no") or "(无单号)"), f_no, no_max)
        ny = y + TOP_EXTRA
        for i, ln in enumerate(no_lines):
            dr.text((cx, ny + i * 32), ln, fill="#1e293b", font=f_no)
        if ptxt:
            sx = status_right - status_w - 8
            dr.rounded_rectangle([(sx - 8, y + 10), (status_right, y + 38)], radius=12, fill="#eef2f8")
            dr.text((sx, y + 13), ptxt, fill=_status_color(ptxt), font=f_small)
        # 明细行（自动换行，全量显示）
        ly = y + 14 + 36 + (max(1, len(no_lines)) - 1) * 32
        for text, font, color, lh in order_lines(o):
            for ln in _wrap_text(dr, text, font, TEXT_W):
                dr.text((X, ly), ln, fill=color, font=font)
                ly += lh
            ly += 6
        y += ch + GAP_AFTER_CARD

    dr.line([(PAD, H - 70), (W - PAD, H - 70)], fill="#e3e8f0", width=2)
    footer = "DICOMO 迪科莫 · %s" % store_name
    dr.text((PAD, H - 56), footer, fill="#7b879c", font=f_small)
    name = "gen_%s_%s_%s.png" % (store, typ, uuid.uuid4().hex[:8])
    for f in os.listdir(GEN_DIR):
        if f.startswith("gen_%s_%s_" % (store, typ)):
            try:
                os.remove(os.path.join(GEN_DIR, f))
            except Exception:
                pass
    path = os.path.join(GEN_DIR, name)
    img.save(path, optimize=True)
    return "/static/board_gen/" + name, len(rows), len(month_buckets)

# ---------------- 订单号解析 / 校验 / 同步 ----------------
def parse_order_no(raw, cur_store=""):
    """按固定规则解析并校验订单号：首字母 + 店铺代码(8) + 年月(YYMM) + 顺序号(4)。

    严格五类首字母，不增加其他；不自动修改订单号或门店。返回结构供实时校验与批量检测共用。
    """
    no = str(raw or "").strip().upper()
    res = {"full": no, "order_type": "", "store": "", "year": "", "month": "",
           "ym": "", "seq": "", "status": "", "level": "", "reasons": [],
           "current": no, "expected": "", "type_note": "",
           "rule": "首字母1位(Y衣柜/C橱柜/M木门/R软装/B标品) + 店铺代码8位 + 年月4位(YYMM) + 顺序号4位，共17位"}
    if not no:
        res["status"] = "格式错误"; res["level"] = "error"; res["reasons"] = ["订单号为空"]
        return res
    m = ORDER_NO_RE.match(no)
    if not m:
        reasons = []
        first = no[0] if no else ""
        if first not in ORDER_TYPE_LETTERS:
            reasons.append("首字母「%s」无效，只允许 Y(衣柜单)/C(橱柜单)/M(木门单)/R(软装单)/B(标品单)" % (first or "空"))
        if len(no) != 17:
            reasons.append("位数错误：应为17位，当前%d位" % len(no))
        else:
            rest = no[1:]
            if not re.match(r"^[A-Za-z0-9]{8}$", rest[:8]):
                reasons.append("店铺代码(第2-9位)含非法字符，应为8位字母或数字")
            ymm = rest[8:12]
            if not ymm.isdigit():
                reasons.append("年月(第10-13位)含非法字符，应为4位数字YYMM")
            else:
                mm = int(ymm[2:])
                if mm < 1 or mm > 12:
                    reasons.append("年月无效：月份「%02d」不在01-12范围" % mm)
            seq = rest[12:]
            if not seq.isdigit():
                reasons.append("顺序号(第14-17位)缺失或含非法字符，应为4位数字")
            elif seq == "0000":
                reasons.append("顺序号无效：不能为0000")
        res["status"] = "格式错误"; res["level"] = "error"; res["reasons"] = reasons
        return res
    letter, store, yy, mm, seq = m.groups()
    year, month = 2000 + int(yy), int(mm)
    res.update({"order_type": ORDER_TYPE_LETTERS[letter], "store": store,
                "year": str(year), "month": str(month),
                "ym": "%d年%d月" % (year, month), "seq": seq})
    if month < 1 or month > 12:
        res["status"] = "格式错误"; res["level"] = "error"
        res["reasons"] = ["年月无效：月份「%02d」不在01-12范围" % month]
        return res
    if cur_store and store.upper() != str(cur_store).strip().upper():
        res["status"] = "门店不匹配"; res["level"] = "warn"
        res["reasons"] = ["订单店铺代码与当前录入门店不匹配。订单代码：%s；当前门店代码：%s。请确认是否录入错误，或该订单是否属于当前门店。" % (store, str(cur_store).strip().upper())]
        res["expected"] = "店铺代码应为当前门店代码：%s" % str(cur_store).strip().upper()
        return res
    res["status"] = "通过"; res["level"] = "ok"
    return res


def _type_conflict(order_type, cabinet):
    """订单类型与柜型的字面冲突检测；规则未给映射，仅作待人工确认提示，不自动改单。"""
    cab = str(cabinet or "")
    if not cab:
        return ""
    conflict = {
        "衣柜单": ("橱柜", "厨柜"), "橱柜单": ("衣柜", "衣帽"),
        "木门单": ("橱柜", "衣柜"), "软装单": ("橱柜", "衣柜", "木门"),
        "标品单": ("橱柜", "衣柜", "木门"),
    }.get(order_type, ())
    for w in conflict:
        if w in cab:
            return "柜型「%s」与订单类型「%s」可能不一致，请人工核对" % (cab, order_type)
    return ""


@bp.route("/board/api/admin/parse_no", methods=["POST"])
def api_admin_parse_no():
    """实时校验：解析单个订单号（不落库、不修改任何数据）。"""
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    store = str(p.get("store") or "")
    return jsonify({"ok": True,
                    "result": parse_order_no(p.get("no"), store)})


@bp.route("/board/api/admin/check_orders", methods=["POST"])
@_serialized_write
def api_admin_check_orders():
    """检测当前门店全部订单：逐条校验，通过后同步解析字段；异常只标注不覆盖原单号。"""
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    d = load_data()
    store = str(p.get("store") or "")
    if not any(s.get("code") == store for s in d["stores"]):
        return jsonify({"ok": False, "error": "门店不存在"}), 400
    rows = [o for o in d["orders"] if o.get("store") == store]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    # 重复：同店铺 + 同年月的顺序号（严格按用户规则，不看首字母）
    seen = set()
    results = []
    summary = {"total": len(rows), "异常": 0, "通过": 0, "门店不匹配": 0,
               "格式错误": 0, "重复订单": 0, "待人工确认": 0}
    for o in rows:
        r = parse_order_no(o.get("order_no"), store)
        conflict = _type_conflict(r.get("order_type"), o.get("cabinet")) if r["status"] == "通过" else ""
        dup = False
        if r["status"] == "通过":
            key = (r["store"], r["year"] + "-" + r["month"], r["seq"])
            if key in seen:
                dup = True
            else:
                seen.add(key)
        # 状态优先级：格式错误 > 门店不匹配 > 重复订单 > 待人工确认 > 通过
        if r["status"] == "格式错误":
            status = "格式错误"
        elif r["status"] == "门店不匹配":
            status = "门店不匹配"
        elif dup:
            status = "重复订单"
            r["reasons"] = ["该订单号可能重复：同店铺(%s)、同年月(%s)下顺序号「%s」已存在" % (r["store"], r["ym"], r["seq"])]
        elif conflict:
            status = "待人工确认"
            r["type_note"] = conflict
        else:
            status = "通过"
        reason = "；".join(r["reasons"]) if r["reasons"] else ("；".join([conflict]) if conflict else "校验通过")
        item = {"id": o.get("id"), "order_no": o.get("order_no", ""), "cabinet": o.get("cabinet", ""),
                "customer": o.get("customer", ""), "status": status, "level": r["level"],
                "reason": reason, "rule": r["rule"], "current": r["current"], "expected": r["expected"],
                "order_type": r["order_type"], "parsed_store": r["store"], "order_year": r["year"],
                "order_month": r["month"], "order_ym": r["ym"], "order_seq": r["seq"],
                "type_note": r.get("type_note", "")}
        results.append(item)
        summary[status] += 1
        # 同步字段：通过则写全部解析字段；异常只写检测状态/时间/原因，不覆盖原单号
        o["check_status"] = status; o["check_time"] = now; o["check_reason"] = reason
        if status == "通过":
            o["order_type"] = r["order_type"]; o["parsed_store"] = r["store"]
            o["order_year"] = r["year"]; o["order_month"] = r["month"]
            o["order_ym"] = r["ym"]; o["order_seq"] = r["seq"]
    summary["异常"] = summary["total"] - summary["通过"]
    save_data(d)
    return jsonify({"ok": True, "summary": summary, "results": results, "check_time": now})


EXPORT_COLS = [
    ("order_no", "订单号", 24),
    ("list_type", "清单类型", 12),
    ("cabinet", "柜型 / 柜型名称", 22),
    ("designer", "设计师", 12),
    ("progress", "板件状态", 18),
    ("finance_date", "下单/入账", 13),
    ("estimate_date", "预计完工", 13),
    ("ship_date", "发货时间", 13),
    ("logistics", "物流单号", 20),
    ("owe_items", "还欠什么", 16),
    ("ship2_date", "补发时间", 12),
    ("logistics2", "补发物流", 20),
    ("customer", "业主", 12),
    ("address", "小区地址", 22),
]


def _status_rank(o):
    """状态归类优先级：已发货 → 完工 → 生产中 → 欠/差 → 待审/报价 → 其他。"""
    p = str(o.get("progress") or "").strip()
    if ship_status(o) or "发货" in p:
        return 0
    if "完工" in p or "完成" in p:
        return 1
    if "生产" in p or "包装" in p or "组装" in p:
        return 2
    if "欠" in p or "差" in p or "缺" in p:
        return 3
    if "审" in p or "报价" in p or "待" in p or "排产" in p:
        return 4
    return 5


def _progress_cls(v):
    s = str(v or "")
    if "发货" in s or "完工" in s or "完成" in s:
        return "ok"
    if "欠" in s or "差" in s or "缺" in s:
        return "bad"
    return "wait"


def _export_sections(d, store):
    """业主订单 + 补单清单合并数据（同地址连续、组内按状态归类、按地址配色）。
    配色按导出顺序分配：相邻 4 个分组颜色互不重复。"""
    palette = d.get("palette", PALETTE)
    # 先整理出全部分组顺序（业主订单在前、补单在后），统一分配颜色
    order = []
    for typ in ("owner", "supplement"):
        rows = [o for o in d["orders"] if o.get("store") == store and o.get("type") == typ]
        groups = {}
        for o in rows:
            groups.setdefault(group_key(o), []).append(o)
        keys = sorted(groups, key=lambda k: (str(k[1] or ""), str(k[0] or "")))
        order.append((typ, rows, groups, keys))
    seeds = []
    for typ, rows, groups, keys in order:
        for key in keys:
            seeds.append(key[1] if key[1] else key[0])
    colors = assign_adjacent_colors(seeds, len(palette) or len(PALETTE))
    color_iter = iter(colors)
    sections = []
    for typ, rows, groups, keys in order:
        title = "客户订单生产状态（业主订单）" if typ == "owner" else "补单清单（补单）"
        gs = []
        for key in keys:
            grp = sorted(groups[key], key=lambda o: (_status_rank(o), str(o.get("order_no") or "")))
            ci = next(color_iter)
            pc = palette[ci % len(palette)]
            items = []
            for o in grp:
                ss = ship_status(o)
                prog = ss or str(o.get("progress") or "")
                items.append({
                    "order_no": o.get("order_no", ""),
                    "list_type": "客户订单" if typ == "owner" else "补单清单",
                    "cabinet": o.get("cabinet", ""),
                    "designer": o.get("designer", ""),
                    "progress": prog,
                    "progress_cls": _progress_cls(prog),
                    "finance_date": o.get("finance_date", ""),
                    "estimate_date": o.get("estimate_date", ""),
                    "ship_date": o.get("ship_date", ""),
                    "logistics": o.get("logistics", ""),
                    "owe_items": o.get("owe_items", ""),
                    "ship2_date": o.get("ship2_date", ""),
                    "logistics2": o.get("logistics2", ""),
                    "customer": o.get("customer", ""),
                    "address": o.get("address", ""),
                    "id": o.get("id", ""),
                })
            gs.append({"customer": key[0], "address": key[1], "color": ci,
                       "bg": pc["bg"], "fg": pc["fg"], "bar": pc["bar"], "rows": items})
        sections.append({"key": typ, "title": title, "count": len(rows), "groups": gs})
    return sections


@bp.route("/board/api/admin/preview_excel", methods=["POST"])
def api_admin_preview_excel():
    """导出前预览：返回合并后的业主订单 + 补单清单分组数据（不落盘）。"""
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    d = load_data()
    store = str(p.get("store") or "")
    hit = next((s for s in d["stores"] if s.get("code") == store), None)
    if not hit:
        return jsonify({"ok": False, "error": "门店不存在"}), 400
    sections = _export_sections(d, store)
    total = sum(x["count"] for x in sections)
    return jsonify({"ok": True, "store": store, "store_name": hit.get("name", ""),
                    "saved_at": d.get("saved_at", ""), "sections": sections, "total": total})


@bp.route("/board/api/admin/export_excel", methods=["POST"])
def api_admin_export_excel():
    """一键导出合并 Excel：业主订单 + 补单清单纳入同一个 sheet，可人工修改。"""
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    d = load_data()
    store = str(p.get("store") or "")
    if not any(s.get("code") == store for s in d["stores"]):
        return jsonify({"ok": False, "error": "门店不存在"}), 400
    try:
        url, n = render_board_excel(d, store, "merged")
    except Exception as e:
        return jsonify({"ok": False, "error": "导出失败：%s" % e}), 500
    return jsonify({"ok": True, "url": url, "orders": n})


def render_board_excel(d, store, typ="merged"):
    """业主订单 + 补单清单合并导出到一个 sheet：同地址连续并按地址配色，组内按状态归类。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    palette = d.get("palette", PALETTE)
    store_name = next((s.get("name", "") for s in d["stores"] if s.get("code") == store), store)
    sections = _export_sections(d, store)
    cols = EXPORT_COLS

    wb = Workbook()
    ws = wb.active
    ws.title = "业主订单+补单清单"

    thin = Side(style="thin", color="D7DEE8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="263B5E")
    head_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")

    ncol = len(cols)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    tcell = ws.cell(row=1, column=1, value="%s · %s · 业主订单 + 补单清单（合并导出，可人工修改）" % (BRAND, store_name))
    tcell.font = Font(name="微软雅黑", size=14, bold=True, color="FFFFFF")
    tcell.fill = head_fill
    tcell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 30

    hdr = 2
    for j, (_, label, width) in enumerate(cols, 1):
        c = ws.cell(row=hdr, column=j, value=label)
        c.font = head_font
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
        ws.column_dimensions[get_column_letter(j)].width = width
    ws.row_dimensions[hdr].height = 24

    r = hdr + 1
    total = 0
    for sec in sections:
        for g in sec["groups"]:
            pc = palette[g["color"] % len(palette)]
            grp_fill = PatternFill("solid", fgColor=pc["bg"].lstrip("#"))
            grp_font = Font(name="微软雅黑", size=10, color=pc["fg"].lstrip("#"), bold=True)
            for row in g["rows"]:
                total += 1
                for j, (field, _, _) in enumerate(cols, 1):
                    val = row.get(field, "")
                    c = ws.cell(row=r, column=j, value=val)
                    c.font = Font(name="微软雅黑", size=10)
                    c.alignment = Alignment(horizontal="center" if field in ("progress", "ship_date", "ship2_date", "list_type", "designer") else "left",
                                            vertical="center", wrap_text=True)
                    c.border = border
                    if field == "address":
                        c.fill = grp_fill
                        c.font = grp_font
                    if field == "customer":
                        c.font = grp_font
                    if field == "list_type":
                        c.fill = PatternFill("solid", fgColor="FFF3E0" if sec["key"] == "supplement" else "EAF3FE")
                        c.font = Font(name="微软雅黑", size=10, bold=True,
                                      color="A2600F" if sec["key"] == "supplement" else "1B4F96")
                    if field == "progress" and val:
                        sv = str(val)
                        if "发货" in sv or "完工" in sv or "完成" in sv:
                            c.font = Font(name="微软雅黑", size=10, bold=True, color="137A51")
                        elif "欠" in sv or "差" in sv or "缺" in sv:
                            c.font = Font(name="微软雅黑", size=10, bold=True, color="B3372F")
                ws.row_dimensions[r].height = 22
                r += 1

    ws.freeze_panes = "A3"
    if total:
        ws.auto_filter.ref = "A2:%s%d" % (get_column_letter(ncol), r - 1)

    name = "export_%s_merged_%s.xlsx" % (store, uuid.uuid4().hex[:8])
    for f in os.listdir(GEN_DIR):
        if f.startswith("export_%s_merged_" % store):
            try:
                os.remove(os.path.join(GEN_DIR, f))
            except Exception:
                pass
    path = os.path.join(GEN_DIR, name)
    wb.save(path)
    return "/static/board_gen/" + name, total


@bp.route("/board/api/admin/gen_image", methods=["POST"])
def api_admin_gen_image():
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    p = request.get_json(silent=True) or {}
    d = load_data()
    store, typ = str(p.get("store") or ""), p.get("type", "owner")
    if typ not in ("owner", "supplement"):
        typ = "owner"
    if not any(s.get("code") == store for s in d["stores"]):
        return jsonify({"ok": False, "error": "门店不存在"}), 400
    months = p.get("months") or []
    if isinstance(months, str):
        months = [months]
    if not isinstance(months, list):
        months = []
    months = [str(x).strip() for x in months if str(x).strip()]
    try:
        url, n, g = render_board_image(d, store, typ, months)
    except Exception as e:
        return jsonify({"ok": False, "error": "生成失败：%s" % e}), 500
    return jsonify({"ok": True, "url": url, "orders": n, "groups": g, "months": months,
                    "title": (d.get("image_titles") or DEFAULT_IMAGE_TITLES).get(typ, "")})


@bp.route("/board/api/admin/upload", methods=["POST"])
def api_admin_upload():
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "未收到文件"}), 400
    ext = os.path.splitext(f.filename.lower())[1]
    if ext not in ALLOWED_IMG:
        return jsonify({"ok": False, "error": "仅支持 png/jpg/jpeg/webp/bmp/gif"}), 400
    name = "bi_" + uuid.uuid4().hex[:12] + ext
    f.save(os.path.join(IMG_DIR, name))
    return jsonify({"ok": True, "name": name, "url": "/board/img/" + name})


@bp.route("/board/api/admin/delete_img", methods=["POST"])
@_serialized_write
def api_admin_delete_img():
    if not _require_admin():
        return jsonify({"ok": False, "error": "NO_AUTH"}), 401
    name = (request.get_json(silent=True) or {}).get("name", "")
    if not re.fullmatch(r"bi_[0-9a-f]{12}\.[a-z]+", name):
        return jsonify({"ok": False, "error": "文件名不合法"}), 400
    p = os.path.join(IMG_DIR, name)
    if os.path.exists(p):
        os.remove(p)
    d = load_data()
    for code, arr in d.get("store_images", {}).items():
        arr[:] = [x for x in arr if x != name]
    for o in d["orders"]:
        if o.get("image") == name:
            o["image"] = ""
    save_data(d)
    return jsonify({"ok": True})


# ---------------- 图片（门店隔离） ----------------
@bp.route("/board/img/<path:name>")
def board_img(name):
    if not re.fullmatch(r"bi_[0-9a-f]{12}\.[a-z]+", name):
        abort(404)
    d = load_data()
    allowed = set()
    code = session.get("board_store")
    if session.get("board_admin"):
        for o in d["orders"]:
            if o.get("image"):
                allowed.add(o["image"])
        for arr in d.get("store_images", {}).values():
            allowed.update(arr)
    elif code:
        for o in d["orders"]:
            if o.get("store") == code and o.get("image"):
                allowed.add(o["image"])
        allowed.update(d.get("store_images", {}).get(code, []))
    if name not in allowed:
        abort(403)
    return send_from_directory(IMG_DIR, name)
