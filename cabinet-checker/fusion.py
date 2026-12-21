# -*- coding: utf-8 -*-
"""多源融合引擎：把图片OCR / CAD / 酷家乐导出清单 / 酷家乐链接 的识别结果，
按空间归并，对同一空间的宽高深做交叉矫正，输出最终采纳值与逐项归因。

设计要点：
- 来源可信度：酷家乐导出清单、CAD(DIMENSION) > 图片OCR > 酷家乐链接(仅参考,不提供尺寸)
- 空间按别名归一化归并（主卧衣柜/主卧/衣帽间 → 同一空间分组键）
- 尺寸矫正：按可信度加权，同一维度取“众数优先 + 加权中位数兜底”，
  明显离群值（偏差>15%且低可信）剔除；记录每个来源的原始值与采纳原因。
- 所有结论标注来源与类型，绝不臆造；冲突时保留分歧并提示人工核对。
"""
import re
import unicodedata
from collections import defaultdict

import size_extract

# ---------------- 来源可信度 ----------------
# 数值越大越可信。酷家乐链接不提供尺寸，单独标注。
SOURCE_WEIGHT = {
    "酷家乐清单": 4,   # 酷家乐导出的报价清单 Excel —— 结构化原始尺寸
    "CAD": 3,          # CAD 图纸的 DIMENSION 标注
    "酷家乐图纸": 3,    # 酷家乐导出的 DXF 图纸
    "图片": 2,          # 草图/尺寸图 OCR
    "PDF": 2,
    "酷家乐链接": 0,    # 仅作来源标注，不参与尺寸矫正
}

# ---------------- 空间别名归一化 ----------------
# 把不同来源写法的空间名归并到同一分组键
SPACE_ALIAS = {
    "主卧": ["主卧", "主人房", "主卧室", "大床房", "主卧衣柜", "主卧衣帽间"],
    "次卧": ["次卧", "客卧", "卧室", "老人房", "客房", "次卧衣柜"],
    "儿童房": ["儿童房", "儿童", "男孩房", "女孩房", "青少年"],
    "书房": ["书房", "书桌", "书柜", "办公"],
    "厨房": ["厨房", "橱柜", "吊柜", "地柜", "灶台", "灶"],
    "卫生间": ["卫生间", "卫浴", "浴室", "洗手台", "镜柜", "洗漱", "马桶"],
    "阳台": ["阳台", "洗衣", "晾衣", "生活阳台", "阳台洗衣柜"],
    "衣帽间": ["衣帽间", "衣柜", "步入式"],
    "客厅": ["客厅", "电视柜", "茶几", "沙发", "背景墙"],
    "餐厅": ["餐厅", "餐边柜", "酒柜", "餐桌", "吧台"],
    "玄关": ["玄关", "入户", "鞋柜", "门厅"],
}


def norm_space(name: str) -> str:
    """把空间名归一化到标准分组键；归并优先级与主引擎 SPACE_RULES 一致。"""
    s = size_extract.clean(name or "")
    # 按别名表顺序匹配（长的优先，避免"主卧衣柜"被"衣柜"吞掉）
    pairs = []
    for std, aliases in SPACE_ALIAS.items():
        for a in aliases:
            pairs.append((a, std))
    pairs.sort(key=lambda x: -len(x[0]))
    for alias, std in pairs:
        if alias in s:
            return std
    return s or "其他"


# ---------------- 酷家乐链接解析 ----------------
def parse_kujiale_link(url: str) -> dict:
    """解析酷家乐分享链接，返回方案ID与类型。
    注意：普通分享页是 JS 渲染，尺寸在需登录/授权的 API 后，无法直接抓取；
    本函数只做“来源标注”，不产出尺寸（如实标注 limitation）。
    """
    s = (url or "").strip()
    out = {"url": s, "valid": False, "design_id": "", "type": "未知", "limitation": ""}
    if not s:
        return out
    # 方案ID：形如 3FO4MKC713A7 / 3FO3461K81DC
    m = re.search(r"(3FO[A-Za-z0-9]{8,})", s)
    if m:
        out["design_id"] = m.group(1)
    # 类型判断
    if re.search(r"design/[^/]+/show|pano|panorama|全景", s, re.I):
        out["type"] = "全景/效果图"
    elif re.search(r"design/[^/]+", s, re.I):
        out["type"] = "设计方案"
    elif re.search(r"ting|模型|model", s, re.I):
        out["type"] = "模型"
    out["valid"] = bool(out["design_id"]) or "kujiale" in s.lower() or "酷家乐" in s
    out["limitation"] = (
        "酷家乐分享链接为动态渲染页面，柜体尺寸数据在登录/授权接口后，无法从链接直接提取。"
        "请补充上传：酷家乐导出的报价清单(Excel)或图纸(DXF)，或柜体尺寸图，用于交叉矫正尺寸。"
    )
    return out


# ---------------- 尺寸交叉矫正 ----------------
def _num(v):
    try:
        if v is None or v == "":
            return None
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def _tolist_observations(records: list, dim: str) -> list:
    """收集某维度所有来源的观测值 [(value, weight, source, filename)]"""
    obs = []
    for r in records:
        d = r.get("dims") or {}
        v = _num(d.get(dim))
        if v is None:
            continue
        w = SOURCE_WEIGHT.get(r.get("source_type", ""), 1)
        obs.append((v, w, r.get("source_type", ""), r.get("filename", "")))
    return obs


def _fuse_dimension(obs: list, dim_label: str) -> dict:
    """对单一维度的多来源观测做矫正。"""
    result = {
        "value": None, "unit": "mm", "method": "", "confidence": "none",
        "observations": [{"value": v, "source": src, "weight": w, "file": fn}
                         for v, w, src, fn in obs],
        "note": "",
    }
    if not obs:
        result["note"] = "无来源提供该维度"
        return result

    # 按来源权重降序
    obs_sorted = sorted(obs, key=lambda x: -x[1])
    # 高可信来源（权重>=3）优先：若存在，以其为准（取加权中位数）
    high = [o for o in obs if o[1] >= 3]
    pool = high if high else obs

    values = [o[0] for o in pool]
    # 众数（四舍五入到 1mm 后统计）
    rounded = [round(v) for v in values]
    counts = defaultdict(int)
    for rv in rounded:
        counts[rv] += 1
    max_count = max(counts.values())
    modes = [rv for rv, c in counts.items() if c == max_count]

    # 离群检测：以候选中心为基准，±15%
    center = sorted(values)[len(values) // 2]
    inliers = [v for v in values if abs(v - center) <= max(30, center * 0.15)]
    outliers = [o for o in obs if o[0] not in inliers]

    if len(modes) == 1 and max_count >= 2:
        # 多来源一致（众数）
        result["value"] = modes[0]
        result["method"] = f"{max_count}个来源一致（众数）"
        result["confidence"] = "high" if high else "medium"
    elif inliers:
        # 加权中位数：按权重展开后取中位
        expanded = []
        for v, w, src, fn in obs:
            expanded.extend([v] * max(1, w))
        expanded.sort()
        result["value"] = expanded[len(expanded) // 2]
        result["method"] = "加权中位数" + ("（高可信来源优先）" if high else "")
        result["confidence"] = "medium" if high else "low"
    else:
        result["value"] = obs_sorted[0][0]
        result["method"] = "取最高可信来源"
        result["confidence"] = "low"

    if outliers:
        ol = "、".join(f"{o[0]:.0f}mm({o[2]})" for o in outliers)
        result["note"] = f"已剔除离群值：{ol}；请人工核对"
    elif len(set(rounded)) > 1:
        # 有分歧但最终采纳
        allv = "、".join(f"{v:.0f}" for v in values)
        result["note"] = f"各来源略有差异（{allv}mm），已按可信度采纳，请核对"
    return result


def fuse_space(space_key: str, records: list) -> dict:
    """融合同一空间下的多条来源记录。"""
    fused = {
        "space": space_key,
        "sources": [{"source_type": r.get("source_type", ""), "filename": r.get("filename", ""),
                     "confidence": r.get("confidence", ""), "dims": r.get("dims", {})}
                    for r in records],
        "dims": {},
        "confidence": "none",
        "notes": [],
        "cabinet": records[0].get("cabinet", "") if records else "",
        "elements": {},
        "color": "",
        "material": "",
    }
    for dim, label in (("width", "宽"), ("height", "高"), ("depth", "深")):
        obs = _tolist_observations(records, dim)
        fr = _fuse_dimension(obs, label)
        fused["dims"][dim] = fr["value"]
        fused.setdefault("dim_detail", {})[dim] = fr
        if fr["note"]:
            fused["notes"].append(f"{label}：{fr['note']}")

    # 置信度：三维度都有值且至少一维 high
    got = sum(1 for v in fused["dims"].values() if v is not None)
    details = fused.get("dim_detail", {})
    any_high = any(d["confidence"] == "high" for d in details.values())
    if got == 3 and any_high:
        fused["confidence"] = "high"
    elif got == 3:
        fused["confidence"] = "medium"
    elif got >= 1:
        fused["confidence"] = "low"

    # 合并颜色/基材/构件（取第一个非空，构件取并集）
    for r in records:
        if not fused["color"] and r.get("color"):
            fused["color"] = r["color"]
        if not fused["material"] and r.get("material"):
            fused["material"] = r["material"]
        for e, hit in (r.get("elements") or {}).items():
            if hit and not fused["elements"].get(e):
                fused["elements"][e] = f"{r.get('source_type','')}:{hit}"
    return fused


def fuse_all(records: list) -> dict:
    """主入口：把多来源记录按空间归并并融合。
    records: [{space, dims:{width,height,depth}, confidence, source_type, filename,
               color, material, cabinet, elements:{}}]
    """
    groups = defaultdict(list)
    for r in records:
        key = norm_space(r.get("space", ""))
        groups[key].append(r)

    # 按家装动线排序
    order = {s: i for i, s in enumerate(size_extract.SPACE_ORDER)}
    sorted_keys = sorted(groups.keys(), key=lambda k: order.get(k, 99))

    fused_spaces = [fuse_space(k, groups[k]) for k in sorted_keys]
    conflicts = [s["space"] for s in fused_spaces if s["notes"]]
    return {
        "spaces": fused_spaces,
        "source_count": len(records),
        "space_count": len(fused_spaces),
        "conflict_spaces": conflicts,
    }


if __name__ == "__main__":
    recs = [
        {"space": "主卧衣柜", "source_type": "图片", "filename": "主卧衣柜草图.png",
         "confidence": "high", "dims": {"width": 1820, "height": 2410, "depth": 580},
         "color": "暖白色", "material": "颗粒板", "elements": {"衣柜": "衣柜", "抽屉": "抽屉"}},
        {"space": "主卧", "source_type": "CAD", "filename": "主卧.dxf",
         "confidence": "high", "dims": {"width": 1800, "height": 2400, "depth": 600},
         "color": "", "material": "", "elements": {"衣柜": "衣柜"}},
        {"space": "主卧", "source_type": "酷家乐清单", "filename": "酷家乐清单.xlsx",
         "confidence": "high", "dims": {"width": 1800, "height": 2400, "depth": 600},
         "color": "暖白", "material": "颗粒板", "elements": {}},
        {"space": "餐厅", "source_type": "酷家乐链接", "filename": "kujiale link",
         "confidence": "none", "dims": {}, "elements": {}},
    ]
    import json
    print(json.dumps(fuse_all(recs), ensure_ascii=False, indent=2))
