"""KILORAY plugin v1. Validate decoded JSON without coercion or extra dependencies."""

import json
import re


_FIELDS = {"sdkVersion", "id", "version", "name", "kind", "platforms", "permissions", "inputs", "limits"}
_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?:\.[a-z][a-z0-9]*(?:-[a-z0-9]+)*){2,}")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
_KEY = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,63}")
_RESERVED = {
    "__proto__", "prototype", "constructor", "toString", "toLocaleString",
    "valueOf", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable",
}
_SAFE_INT = (1 << 53) - 1
_BAD_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")
_BAD_STRING = re.compile(r"[\x00\ud800-\udfff]")

# Bridge operation names, not names supplied by the JavaScript plugin.
_REQUIRED = {
    "battery": ("battery.read",),
    "screenshot_hash": ("screen.hash",),
    "wait_change": ("screen.hash",),
    "page": ("screen.read",),
    "wait": ("screen.read",),
    "tap_point": ("input.touch",),
    "swipe": ("input.touch",),
    "swipe_points": ("input.touch",),
    "tap": ("input.touch", "screen.read"),
    "press_key": ("input.key",),
    "home": ("input.key",),
    "back": ("input.key",),
    "input": ("input.text",),
    "open": ("app.open",),
    "log": (), "sleep": (), "begin": (), "commit": (), "result": (), "failure": (),
}
_PERMISSIONS = frozenset(p for required in _REQUIRED.values() for p in required)
_IOS = {"screen.hash", "input.touch", "input.key"}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _label(value):
    return type(value) is str and 1 <= len(value) <= 80 and value.strip() and not _BAD_TEXT.search(value)


def _unique(values, allowed, field):
    _require(type(values) is list and len(values) <= len(allowed)
             and all(type(v) is str and v in allowed for v in values)
             and len(set(values)) == len(values), field + " 必须是无重复的有效选项列表")


def _validate_value(key, spec, value):
    kind = spec["type"]
    if kind == "integer":
        valid = _integer(value, spec["min"], spec["max"])
    elif kind == "boolean":
        valid = type(value) is bool
    else:
        valid = type(value) is str and len(value) <= 2048 and not _BAD_STRING.search(value)
    _require(valid, "插件参数 " + key + " 的类型或取值范围不符")


def _validate_inputs(inputs):
    _require(type(inputs) is dict and len(inputs) <= 32, "inputs 必须是最多 32 项的对象")
    for key, spec in inputs.items():
        _require(type(key) is str and _KEY.fullmatch(key) and key not in _RESERVED, "插件参数名无效")
        _require(type(spec) is dict and spec.get("type") in ("integer", "boolean", "string"),
                 "插件参数 " + key + " 的类型无效")
        fields = {"type", "label", "default"}
        if spec["type"] == "integer":
            fields.update(("min", "max"))
            _require(_integer(spec.get("min"), -_SAFE_INT, _SAFE_INT)
                     and _integer(spec.get("max"), spec["min"], _SAFE_INT),
                     "插件参数 " + key + " 的上下限无效")
        _require(spec.keys() == fields and _label(spec["label"]), "插件参数 " + key + " 的字段或标签无效")
        _validate_value(key, spec, spec["default"])
    defaults = {key: spec["default"] for key, spec in inputs.items()}
    # Match the queue's ASCII-escaped compact JSON budget, including keys and punctuation.
    _require(len(json.dumps(defaults, ensure_ascii=True, separators=(",", ":"))) <= 8192,
             "插件默认参数序列化后超过 8192 字节")


def validate_manifest(m):
    """Validate the complete v1 contract and return the original manifest."""
    _require(type(m) is dict and m.keys() == _FIELDS, "插件清单字段缺失或包含未知字段")
    _require(_integer(m["sdkVersion"], 1, 1), "仅支持插件 sdkVersion 1")
    _require(type(m["id"]) is str and len(m["id"]) <= 128 and _ID.fullmatch(m["id"]), "插件 id 无效")
    _require(type(m["version"]) is str and len(m["version"]) <= 64 and _VERSION.fullmatch(m["version"]),
             "插件 version 必须为三段数字版本号")
    _require(_label(m["name"]), "插件名称无效")
    _require(m["kind"] in ("workflow", "node"), "插件 kind 无效")
    _unique(m["platforms"], {"android", "ios"}, "platforms")
    _require(m["platforms"], "至少声明一个平台")
    _unique(m["permissions"], _IOS if "ios" in m["platforms"] else _PERMISSIONS, "permissions")
    _validate_inputs(m["inputs"])
    limits = m["limits"]
    _require(type(limits) is dict and limits.keys() == {"timeoutMs", "maxCalls"}, "插件 limits 字段无效")
    _require(_integer(limits["timeoutMs"], 500, 120000), "timeoutMs 需为 500–120000 的整数")
    _require(_integer(limits["maxCalls"], 1, 256), "maxCalls 需为 1–256 的整数")
    return m


def validate_params(m, params):
    """Fill only missing fields. Never coerce strings, booleans or numeric types."""
    specs = validate_manifest(m)["inputs"]
    _require(type(params) is dict and params.keys() <= specs.keys(), "插件参数须为对象且只含已声明的字段")
    result = {}
    for key, spec in specs.items():
        value = params.get(key, spec["default"])
        _validate_value(key, spec, value)
        result[key] = value
    return result


def validate_grants(m, grants):
    """Accept exactly the declared grants, independent of order."""
    declared = validate_manifest(m)["permissions"]
    _unique(grants, _PERMISSIONS, "grants")
    _require(set(grants) == set(declared), "插件授权必须与声明的权限完全一致")
    return list(declared)


def authorize(m, op):
    """Check every operation against the manifest after explicit grant validation."""
    permissions = validate_manifest(m)["permissions"]
    _require(type(op) is str and op in _REQUIRED, "插件动作未获支持")
    for permission in _REQUIRED[op]:
        _require(permission in permissions, "插件缺少权限 " + permission)
