"""Offline contract tests for KILORAY plugin v1. No host, Node or third-party dependencies."""

import json
from pathlib import Path
import unittest

from plugin_format import authorize, validate_grants, validate_manifest, validate_params


STANDARD = Path(__file__).resolve().parents[1] / "plugin-standard"
PERMISSIONS = {
    "battery.read": ["battery"],
    "screen.hash": ["screenshot_hash", "wait_change"],
    "screen.read": ["page", "wait"],
    "input.touch": ["tap_point", "swipe", "swipe_points"],
    "input.key": ["press_key", "home", "back"],
    "input.text": ["input"],
    "app.open": ["open"],
}
IOS = ["screen.hash", "input.touch", "input.key"]


def example(**changes):
    m = {
        "sdkVersion": 1, "id": "app.kiloray.battery-check", "version": "1.0.0",
        "name": "电量巡检", "kind": "workflow", "platforms": ["android"], "permissions": ["battery.read"],
        "inputs": {"min": {"type": "integer", "default": 30, "min": 0, "max": 100, "label": "最低电量"}},
        "limits": {"timeoutMs": 15000, "maxCalls": 32},
    }
    return {**m, **changes}


class PluginFormatTests(unittest.TestCase):
    def test_contract_and_published_example(self):
        m = example()
        self.assertIs(validate_manifest(m), m)
        readme = (STANDARD / "README.md").read_text(encoding="utf-8")
        fence = chr(96) * 3
        self.assertEqual(json.loads(readme.split(fence + "json\n", 1)[1].split(fence, 1)[0]), m)
        schema = json.loads((STANDARD / "manifest.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema["properties"]), set(m))
        self.assertEqual(set(schema["required"]), set(m))
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["properties"]["permissions"]["items"]["enum"]), set(PERMISSIONS))
        self.assertEqual(set(schema["then"]["properties"]["permissions"]["items"]["enum"]), set(IOS))

    def test_exact_shape_and_type(self):
        m = example()
        for field in m:
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_manifest({k: v for k, v in m.items() if k != field})
            for value in (None, [{"x": False}], False, 1.0):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate_manifest({**m, field: value})
        for item in (None, [], {}, example(extra=42), example(constructor={}), example(kind="image"),
                     example(sdkVersion=2), example(limits={**m["limits"], "shell": True})):
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate_manifest(item)

    def test_ids_versions_labels(self):
        validate_manifest(example(id="org.my-domain.tool2", version="0.12.3", name="巡检 🔋"))
        for field, values in {
            "id": ["a.b", "app..tool", "App.example.t", "app.x.y-", "app.x.x--y", "a.b.c\n",
                   "app.abc../tool", "app.例.tool", "a.b." + "c" * 125],
            "version": ["01.2.3", "0.1", "1.2.3-beta", "1.0.0\n", "1.2.３", "1.0." + "9" * 61],
            "name": ["", "\t", "　", "a" * 81, "\u202eabc", "a\nb", "x\ud801"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate_manifest(example(**{field: value}))

    def test_platforms_and_permissions(self):
        for platforms in ([], ["android", "android"], ["linux"], [[]], "android"):
            with self.subTest(platforms=platforms), self.assertRaises(ValueError):
                validate_manifest(example(platforms=platforms))
        for permissions in (["shell"], ["input.key", "input.key"], ["*"], [None], {}):
            with self.subTest(permissions=permissions), self.assertRaises(ValueError):
                validate_manifest(example(permissions=permissions))
        for platforms in (["ios"], ["android", "ios"], ["ios", "android"]):
            validate_manifest(example(platforms=platforms, permissions=IOS))
            for permission in set(PERMISSIONS) - set(IOS):
                with self.subTest(platforms=platforms, permission=permission), self.assertRaises(ValueError):
                    validate_manifest(example(platforms=platforms, permissions=[permission]))

    def test_limits(self):
        for key, low, high in (("maxCalls", 1, 256), ("timeoutMs", 500, 120000)):
            for value in (low, high):
                validate_manifest(example(limits={**example()["limits"], key: value}))
            for value in (low - 1, high + 1, True, str(low), float(high), None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    validate_manifest(example(limits={**example()["limits"], key: value}))

    def test_parameter_defaults_and_overrides(self):
        m = example(kind="node")
        m["inputs"].update({
            "enabled": {"type": "boolean", "label": "启用", "default": True},
            "title": {"type": "string", "label": "标题", "default": "中文"},
        })
        params = {"enabled": False, "title": "", "min": 0}
        merged = validate_params(m, params)
        self.assertEqual(merged, params)
        self.assertIsNot(merged, params)
        self.assertEqual(validate_params(m, {"min": 100}), {"min": 100, "enabled": True, "title": "中文"})
        self.assertEqual(validate_params(m, {})["min"], 30)
        self.assertEqual(validate_params(example(inputs={}), {}), {})
        validate_params(m, {"title": "x" * 2048})
        for bad in ({"min": True}, {"min": 30.0}, {"min": 101}, {"min": -1}, {"min": "0"}, {"min": None},
                    {"title": "a" * 2049}, {"title": "\x00"}, {"title": "\udcff"}, {"title": []},
                    {"enabled": 1}, {"enabled": "true"}, {"unknown": 1}, [], None):
            with self.subTest(params=repr(bad)[:50]), self.assertRaises(ValueError):
                validate_params(m, bad)

    def test_default_size_includes_json_unicode_escapes_and_keys(self):
        spec = {"type": "string", "label": "标题", "default": "测" * 1364}
        validate_manifest(example(inputs={"t": spec}))
        with self.assertRaises(ValueError):
            validate_manifest(example(inputs={"tt": spec}))

    def test_bad_input_names_and_prototype_keys(self):
        spec = example()["inputs"]["min"]
        validate_manifest(example(inputs={f"x_{i}": spec for i in range(32)}))
        with self.assertRaises(ValueError):
            validate_manifest(example(inputs={f"x_{i}": spec for i in range(33)}))
        for key in ("__proto__", "prototype", "constructor", "hasOwnProperty", "toString", "valueOf",
                    "", "x.y", "0x", "x\n", "x" * 65, 1):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest(example(inputs={key: spec}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_params(example(), {key: 1})

    def test_input_schema_and_default_constraints(self):
        spec = example()["inputs"]["min"]
        variants = [{k: v for k, v in spec.items() if k != missing} for missing in spec]
        for bad in ({"type": "number"}, {"type": "string", "default": ""}, {"min": -2 ** 53},
                    {"max": 2 ** 53}, {"min": False}, {"min": 110}, {"default": 101}, {"default": False},
                    {"label": " "}, {"extra": True}, {"__proto__": {}}):
            variants.append({**spec, **bad})
        variants.extend([None, {"type": "boolean", "label": "标签", "default": 0},
                         {"type": "string", "label": "标签", "default": None}])
        for bad in variants:
            with self.subTest(spec=bad), self.assertRaises(ValueError):
                validate_manifest(example(inputs={"threshold": bad}))

    def test_exact_grants(self):
        m = example(permissions=["screen.read", "input.touch"])
        self.assertEqual(validate_grants(m, ["input.touch", "screen.read"]), m["permissions"])
        for grants in (None, "screen.read", [], ["input.touch"], ["input.touch", "input.touch"],
                       ["input.touch", "screen.read", "input.touch"], ["screen.read", []],
                       ["input.touch", "screen.read", "app.open"]):
            with self.subTest(grants=grants), self.assertRaises(ValueError):
                validate_grants(m, grants)

    def test_each_bridge_operation(self):
        m = example(kind="node", permissions=[], inputs={})
        self.assertEqual(validate_grants(m, []), [])
        for op in ("log", "sleep", "begin", "commit", "result", "failure"):
            authorize(m, op)
        for permission, ops in PERMISSIONS.items():
            for op in ops:
                authorize(example(permissions=[permission]), op)
                with self.subTest(op=op), self.assertRaises(ValueError):
                    authorize(example(permissions=sorted(set(PERMISSIONS) - {permission})), op)
        for op in (None, [], {}, "tapPoint", "shell", "fetch", "__proto__", "future_action"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                authorize(example(permissions=list(PERMISSIONS)), op)

    def test_selector_taps_require_both_permissions_on_every_call(self):
        m = example(permissions=["input.touch", "screen.read"])
        authorize(m, "tap")
        for grants in (["input.touch"], ["screen.read"], []):
            m["permissions"] = grants
            with self.subTest(grants=grants), self.assertRaises(ValueError):
                authorize(m, "tap")


if __name__ == "__main__":
    unittest.main()
