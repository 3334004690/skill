"""Live public video catalog, Markdown menus and schema-driven request validation."""

import base64
import binascii
import json
import math
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from shared_client import require_requests
from video_duration import media_url


CATALOG_URL = "https://apis.aimaxhug.cloud/v1/video-models"
UNITS = {"second": "秒", "request": "次"}


def anonymous(request):
    """Keep this GET public even when requests finds a host entry in .netrc."""
    request.headers.pop("Authorization", None)
    return request


def fetch_models():
    """The public endpoint already caches and ranks models. Never send a bearer token here."""
    requests = require_requests()
    try:
        response = requests.get(CATALOG_URL, timeout=25, allow_redirects=False, auth=anonymous)
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        rows = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(f"视频目录请求失败，请稍后重查。{exc}") from exc
    if not isinstance(rows, list):
        raise ValueError("视频目录格式异常，无法获取模型列表")
    seen = set()
    for row in rows:
        name = row.get("model_name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError("视频目录的模型 ID 缺失或重复，请稍后重查")
        seen.add(name)
    return rows


def select_model(rows, model):
    for row in rows:
        if row["model_name"] == model:
            return row
    raise ValueError(f"当前目录中没有 {model}，请重新查询可用模型。未自动替换。")


def fields(row):
    docs = row.get("docs")
    if not isinstance(docs, dict) or not all(isinstance(docs.get(g), list) for g in ("required", "optional")):
        raise ValueError("模型缺少完整的必填与可选参数文档")
    schema = {}
    for group in ("required", "optional"):
        for field in docs[group]:
            name = field.get("name") if isinstance(field, dict) else None
            if (not isinstance(name, str) or not name.strip() or name in schema
                    or not isinstance(field.get("type"), str)
                    or not isinstance(field.get("constraints", {}), dict)
                    or not isinstance(field.get("values", []), list)):
                raise ValueError("模型参数文档有重复或无效字段")
            schema[name] = field
    if "model" not in schema:
        raise ValueError("参数文档未声明 model，无法提交")
    return schema


def cell(value):
    if value is None:
        return "—"
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    return " ".join(value.split()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", r"\|")


def price_options(row):
    for tier in row.get("resolutions") or []:
        label = tier.get("resolution") or "统一价"
        base = f"{label} ≤{tier['max_seconds']} 秒" if tier.get("max_seconds") is not None else label
        yield base, tier
        if tier.get("video_reference"):
            yield f"{label} 含参考视频", tier["video_reference"]
        if tier.get("long_duration"):
            longer = tier["long_duration"]
            yield f"{label} {longer['min_seconds']} 秒起", longer


def price_columns(row):
    units, prices = [], []
    for label, rate in price_options(row):
        unit = UNITS.get(rate.get("billing_unit"))
        amount = rate.get("price_cny")
        if not unit or type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
            raise ValueError("存在无法识别的计费方式或金额")
        if unit not in units:
            units.append(unit)
        prices.append(f"{cell(label)} ¥{amount}/{unit}")
    if not prices:
        raise ValueError("模型暂无有效报价")
    return " / ".join("按" + unit for unit in units), "；".join(prices)


def menu(rows):
    if not rows:
        return "当前没有符合条件的视频模型。"
    lines = ["| 模型 | 完整模型 ID | 24 小时成功率 | 计费方式 | 分辨率与价格（人民币） |",
             "|---|---|---:|---|---|"]
    for row in rows:
        name = cell(row.get("display_name") or row.get("brand") or row["model_name"])
        rate = row.get("success_rate")
        success = f"{rate}%" if type(rate) in (int, float) and 0 <= rate <= 100 else "—"
        try:
            unit, prices = price_columns(row)
            fields(row)
        except (ValueError, TypeError, KeyError, AttributeError):
            unit, prices = "—", "报价或参数文档不完整，暂停提交"
        lines.append(f"| {name} | {cell(row['model_name'])} | {success} | {unit} | {prices} |")
    return "\n".join(lines)


def details(row):
    fields(row)
    lines = [menu([row]), ""]
    for text in [row.get("description"), *(row.get("notes") or [])]:
        if text:
            lines.append("> " + cell(text))
    lines.extend(["", "| 参数 | 要求 | 类型 | 文档默认值 | 取值与约束 | 说明 |", "|---|---|---|---|---|---|"])
    for group, label in (("required", "必填"), ("optional", "可选")):
        for field in row["docs"][group]:
            rules = {k: field[k] for k in ("values", "min", "max", "step", "constraints") if k in field}
            usage = "禁用" if field.get("constraints", {}).get("max_items") == 0 else label
            parts = [field["name"], usage, field["type"], field.get("default"), rules or None, field.get("description")]
            lines.append("| " + " | ".join(map(cell, parts)) + " |")
    if row.get("capabilities"):
        lines.extend(["", "生成规格", "", cell(row["capabilities"])])
    return "\n".join(lines)


def validate_media(value, name, rules):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 需要有效素材链接")
    if value.startswith("data:") and rules.get("allow_data_url") is True:
        header, _, encoded = value.partition(",")
        mime, _, encoding = header[5:].partition(";")
        if encoding != "base64" or not encoded or (rules.get("mime_types") and mime not in rules["mime_types"]):
            raise ValueError(f"{name} 素材格式不符合文档要求")
        try:
            size = len(base64.b64decode(encoded, validate=True))
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"{name} 素材编码无效") from exc
        if "max_bytes" in rules and size > rules["max_bytes"]:
            raise ValueError(f"{name} 素材超过 {rules['max_bytes']} 字节")
        return
    schemes = rules.get("url_schemes", ["https"])
    if value != value.strip() or urlsplit(media_url(value, name)).scheme not in schemes:
        raise ValueError(f"{name} 只接受 {', '.join(schemes)} 链接")


def validate_field(field, value):
    name, kind = field["name"], field["type"]
    rules = field.get("constraints", {})
    # JSON booleans are not integers. Never turn strings into numbers or arrays.
    kinds = {"string": (str,), "boolean": (bool,), "integer": (int,), "number": (int, float),
             "array": (list,), "object": (dict,), "enum": (str, int, float, bool)}
    if kind not in kinds or (kind == "enum" and not field.get("values")):
        raise ValueError(f"{name} 的类型或枚举文档不完整，无法校验")
    if type(value) not in kinds[kind] or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{name} 需要有效的 {kind} 值")
    if field.get("values") and not any(type(v) is type(value) and value == v for v in field["values"]):
        raise ValueError(f"{name} 仅允许 {field['values']}")
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} 必须是有限数值")
        low, high, step = field.get("min"), field.get("max"), field.get("step")
        if (low is not None and value < low) or (high is not None and value > high):
            raise ValueError(f"{name} 超出范围 {low} – {high}")
        if step is not None and (step <= 0 or (Decimal(str(value)) - Decimal(str(low or 0))) % Decimal(str(step))):
            raise ValueError(f"{name} 不符合步长 {step}")
    if isinstance(value, list):
        if rules.get("max_items") == 0:
            raise ValueError(f"当前模型禁用 {name}，请勿传入")
        if not value or len(value) < rules.get("min_items", 0) or len(value) > rules.get("max_items", math.inf):
            raise ValueError(f"{name} 素材数量不符合文档要求")
    if "url_schemes" in rules or rules.get("allow_data_url"):
        for item in value if isinstance(value, list) else [value]:
            validate_media(item, name, rules)


def validate_combination(row, schema, body, reference_counts):
    caps = row.get("capabilities") or {}
    # Recognize capabilities by their metadata, never use them to add request fields.
    for name, value in body.items():
        maximum = caps.get(f"max_{name}_chars")
        if maximum is not None and isinstance(value, str) and len(value) > maximum:
            raise ValueError(f"{name} 超过 {maximum} 字符")
        allowed = caps.get(f"allowed_{name}s")
        if allowed and value not in allowed:
            raise ValueError(f"{name} 不符合可选规格 {allowed}")
    resolution = body.get("resolution") or caps.get("default_resolution") or schema.get("resolution", {}).get("default")
    if not resolution and len(row["resolutions"]) == 1:
        resolution = row["resolutions"][0].get("resolution")
    if "resolution" in body and resolution not in {tier.get("resolution") for tier in row["resolutions"]}:
        raise ValueError("所选分辨率没有对应报价")
    if "duration" in body and type(body["duration"]) in (int, float):
        seconds = body["duration"]
        if not caps.get("min_seconds", 0) <= seconds <= caps.get("max_seconds", math.inf):
            raise ValueError("时长不符合该模型的生成规格")
        limit = caps.get("resolution_max_seconds", {}).get(resolution)
        if limit is not None and seconds > limit:
            raise ValueError(f"{resolution} 最长 {limit} 秒")
        for tier in row["resolutions"]:
            if tier.get("resolution") != resolution or seconds <= tier.get("max_seconds", math.inf):
                continue
            if seconds < tier.get("long_duration", {}).get("min_seconds", math.inf):
                raise ValueError("所选分辨率没有该时长的报价")
    counts = {}
    for name, field in schema.items():
        key = "max_reference_" + name
        if not is_reference(field) and key not in caps:
            continue
        value = body.get(name)
        count = reference_counts.get(name, len(value) if isinstance(value, list) else int(value is not None))
        if not caps.get("min_reference_" + name, 0) <= count <= caps.get(key, math.inf):
            raise ValueError(f"{name} 数量不符合该模型的生成规格")
        counts[name] = count
    if sum(counts.values()) > caps.get("max_reference_total", math.inf):
        raise ValueError("参考素材总数超出模型限制")
    for rule, dependency in caps.items():
        if not rule.endswith("_requires") or not isinstance(dependency, str):
            continue
        def present(key):
            return any(body.get(k) or counts.get(k) for k in (key, key + "s"))
        if present(rule[:-9]) and not any(present(key) for key in dependency.split("_or_")):
            raise ValueError(f"{rule[:-9]} 需搭配 {dependency}")


def is_reference(field):
    rules = field.get("constraints", {})
    return field.get("group") == "reference" or bool(rules.get("url_schemes") or rules.get("mime_types"))


def selection_params(row, params):
    """A fixed spec can satisfy a search without being a writable parameter."""
    schema = fields(row)
    caps = row.get("capabilities") or {}
    choices = dict(params)
    fixed = {key[8:-1]: values for key, values in caps.items()
             if key.startswith("allowed_") and key.endswith("s") and isinstance(values, list)}
    fixed["resolution"] = [t.get("resolution") for t in row["resolutions"]]
    if caps.get("min_seconds") is not None and caps.get("min_seconds") == caps.get("max_seconds"):
        fixed["duration"] = [caps["min_seconds"]]
    for name, values in fixed.items():
        if (name not in schema and name in choices and choices[name] is not None and values
                and all(type(v) is type(choices[name]) and v == choices[name] for v in values)):
            del choices[name]
    return choices


INVALID_ROW = (ValueError, KeyError, TypeError, AttributeError, OverflowError, InvalidOperation)


def matching_models(rows, params):
    matches = []
    for row in rows:
        try:
            build_body(row, selection_params(row, params))
        except INVALID_ROW:
            continue
        matches.append(row)
    return matches


def validate_choices(row, params, counts=None):
    """Validate supplied values. Selection can also check asset counts before upload."""
    if not isinstance(params, dict):
        raise ValueError("参数必须为一个 JSON 对象")
    schema = fields(row)
    price_columns(row)
    body = {"model": row["model_name"], **params}
    if body["model"] != row["model_name"]:
        raise ValueError("参数中的 model 与所选完整模型 ID 不一致")
    unknown = sorted((body.keys() | (counts or {}).keys()) - schema.keys())
    if unknown:
        raise ValueError("当前模型未声明参数 " + ", ".join(unknown))
    for name, value in body.items():
        validate_field(schema[name], value)
    for name, count in (counts or {}).items():
        field = schema[name]
        rules = field.get("constraints", {})
        if name in body or field["type"] not in ("array", "string") or not is_reference(field):
            raise ValueError(f"{name} 不是可单独指定数量的参考素材")
        maximum = rules.get("max_items", 1 if field["type"] == "string" else math.inf)
        if type(count) is not int or count < max(1, rules.get("min_items", 0)) or count > maximum:
            raise ValueError(f"{name} 数量超出范围")
    validate_combination(row, schema, body, counts or {})
    missing = [p["name"] for p in row["docs"]["required"] if p["name"] not in body]
    return body, missing


def build_body(row, params):
    """Only send declared fields. Never fill optional values from other sources."""
    body, missing = validate_choices(row, params)
    if missing:
        raise ValueError("缺少必填参数 " + ", ".join(missing))
    return body


def corrected_body(row, original):
    """Only normalize representations proven equivalent by the refreshed schema."""
    schema = fields(row)
    updated = dict(original)
    for key, value in original.items():
        if key == "model" or key not in schema:
            continue
        field = schema[key]
        kind = field["type"]
        if isinstance(value, str):
            values = field.get("values") or []
            equivalent = [v for v in values if isinstance(v, str) and v.casefold() == value.casefold()]
            if value not in values and len(equivalent) == 1:
                updated[key] = equivalent[0]
            elif kind == "integer" and value.isascii() and value.isdecimal() and str(int(value)) == value:
                updated[key] = int(value)
            elif kind == "boolean" and value.lower() in ("true", "false"):
                updated[key] = value.lower() == "true"
            elif kind == "array" and is_reference(field):
                updated[key] = [value]
        elif kind == "string" and type(value) is int:
            updated[key] = str(value)
        elif kind == "string" and is_reference(field) and isinstance(value, list) and len(value) == 1:
            updated[key] = value[0]
    return build_body(row, updated)
