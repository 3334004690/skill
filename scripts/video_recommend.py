"""Rank compatible live offers, without uploading assets or creating a task."""

import math
from decimal import Decimal

from video_catalog import INVALID_ROW, UNITS, cell, fields, is_reference, selection_params, validate_choices


PREFERENCES = {"price": "预计总价最低", "success": "24 小时成功率最高",
               "speed": "近期平均耗时最短", "recommended": "平台推荐优先"}


def money(value):
    return format(value.normalize(), "f")


def metric(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None


def quote_tier(tier, seconds, has_video):
    rate = tier.get("video_reference", tier) if has_video else tier
    long_rate = tier.get("long_duration")
    if long_rate and seconds is not None and seconds >= long_rate["min_seconds"]:
        if has_video and tier.get("video_reference"):
            raise ValueError("长时长与参考视频同时计价的规则不明确")
        rate = long_rate
    elif seconds is not None and seconds > tier.get("max_seconds", math.inf):
        raise ValueError("所选分辨率没有该时长的报价")
    unit = rate["billing_unit"]
    price = Decimal(str(rate["price_cny"]))
    total = price if unit == "request" else None
    if unit == "second" and seconds is not None and seconds > 0:
        total = price * Decimal(str(seconds))
    if seconds is None and long_rate:
        total = None
    return {"resolution": tier.get("resolution"), "billing_unit": unit, "price_cny": money(price),
            "estimated_cny": money(total) if total is not None else None}


def offer(row, needs, counts, prefer):
    schema = fields(row)
    caps = row.get("capabilities") or {}
    choices = selection_params(row, needs)
    seconds = needs.get("duration")
    if seconds is None and caps.get("min_seconds") == caps.get("max_seconds"):
        seconds = caps.get("min_seconds")
    size = needs.get("resolution")
    default = caps.get("default_resolution") or schema.get("resolution", {}).get("default")
    options = []
    last_error = None
    for tier in row["resolutions"]:
        res = tier.get("resolution")
        if size is not None and size != res:
            continue
        if not size and len(row["resolutions"]) > 1 and (prefer != "price" or "resolution" not in schema):
            if default and res != default:
                continue
            if not default and "resolution" not in schema:
                continue
        try:
            selected = dict(choices, resolution=res) if "resolution" in schema and res is not None else choices
            _, missing = validate_choices(row, selected, counts)
            for key in missing:
                if is_reference(schema[key]) and key not in counts:
                    raise ValueError(f"必须提供素材 {key}")
            if seconds is not None and seconds > caps.get("resolution_max_seconds", {}).get(res, math.inf):
                raise ValueError(f"{res} 时长超出限制")
            rate = quote_tier(tier, seconds, bool(counts.get("videos") or needs.get("videos")))
            options.append(dict(rate, missing_required=missing))
        except ValueError as exc:
            last_error = exc
            continue
    if not options:
        if last_error:
            raise last_error
        if size:
            sizes = "、".join(str(t["resolution"]) for t in row["resolutions"] if t.get("resolution"))
            raise ValueError(f"没有 {size} 的可用档位" + (f"，当前可选 {sizes}" if sizes else ""))
        raise ValueError("没有匹配的计费档位")
    selected = min(options, key=lambda x: Decimal(x["estimated_cny"] or "Infinity"))
    return {**selected, "model_name": row["model_name"], "display_name": row.get("display_name") or row["model_name"],
            "brand": row.get("brand"), "success_rate": metric(row.get("success_rate")),
            "recent_avg_latency_ms": metric(row.get("recent_avg_latency_ms")),
            "recent_latency_count": row.get("recent_latency_count"),
            "recommended": row.get("recommended") is True or "recommended" in (row.get("categories") or []),
            "fixed_specs": sorted(needs.keys() - choices.keys()), "model_doc": row}


def recommend(rows, needs, counts, brand, model, prefer, limit):
    if "model" in needs:
        raise ValueError("指定模型请使用 --model，以便不兼容时查找替代方案")
    if any(type(n) is not int or n < 1 for n in counts.values()) or counts.keys() & needs.keys():
        raise ValueError("素材数量需为正整数，不能与需求中的同名素材重复")
    candidates = []
    reason = "当前目录没有这个模型" if model else None
    for row in rows:
        try:
            if brand and not any(brand.casefold() == str(row.get(k) or "").casefold() for k in ("brand", "brand_id")):
                raise ValueError("不属于指定品牌")
            item = offer(row, needs, counts, prefer)
        except INVALID_ROW as exc:
            if row["model_name"] == model:
                reason = str(exc)
            continue
        if row["model_name"] == model:
            reason = None
        candidates.append(item)

    comparable = all(c["estimated_cny"] is not None for c in candidates)

    def rank(item):
        if prefer == "price" and comparable:
            return Decimal(item["estimated_cny"])
        if prefer == "speed":
            return item["recent_avg_latency_ms"] or math.inf
        if prefer == "recommended":
            return not item["recommended"]
        return -(item["success_rate"] or 0)

    # Stable ties preserve server order. Never switch a specified model automatically.
    candidates.sort(key=rank)
    if model and reason is None:
        candidates.sort(key=lambda item: item["model_name"] != model)
    note = None
    if prefer == "price" and not comparable:
        note = "请先确定成片时长再比较总价。当前按成功率展示，未混合比较按次与按秒单价。"
    if prefer == "speed" and candidates and not candidates[0]["recent_avg_latency_ms"] and not model:
        note = "缺少近期平均耗时，无法判定最快模型。"
    return {"preference": prefer, "requested_model": model, "incompatible_reason": reason,
            "note": note, "matched": len(candidates), "candidates": candidates[:limit]}


def recommendation_table(result):
    lines = []
    if result["incompatible_reason"]:
        lines.append(f"指定模型 {cell(result['requested_model'])} 不匹配。{cell(result['incompatible_reason'])}。"
                     "以下仅为替代建议，未切换或提交。")
    if result["note"]:
        lines.append(result["note"])
    if not result["candidates"]:
        return "\n".join(lines + ["暂无满足当前条件的模型，请核对最新目录与需求。"])
    lines.extend(["", "| 模型 | 完整模型 ID | 分辨率 | 计费单价 | 预估总价 | 24 小时成功率 | 近期平均耗时 | 平台推荐 |",
                  "|---|---|---|---:|---:|---:|---:|---|"])
    for item in result["candidates"]:
        ms, n = item["recent_avg_latency_ms"], item["recent_latency_count"]
        latency = f"{ms/1000:.1f} 秒" if ms else "—"
        if n and ms:
            latency += f"（近 {n} 次）"
        total = item["estimated_cny"]
        rate = item["success_rate"]
        values = [item["display_name"], item["model_name"], item["resolution"] or "统一价",
                  f"¥{item['price_cny']}/{UNITS[item['billing_unit']]}", "¥" + total if total is not None else "待定",
                  f"{rate}%" if rate else "—", latency, "推荐" if item["recommended"] else "—"]
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    return "\n".join(lines).strip()
