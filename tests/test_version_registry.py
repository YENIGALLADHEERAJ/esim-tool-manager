import json
import tempfile
import unittest
from pathlib import Path

from esim_tool_manager.registry import Registry, RegistryError, Tool
from esim_tool_manager.version import compare, parse_version, satisfies, validate_spec


class VersionTests(unittest.TestCase):
    def test_parse_various_formats(self):
        self.assertEqual(parse_version("ngspice-42"), (42,))
        self.assertEqual(parse_version("8.0.4"), (8, 0, 4))
        self.assertEqual(parse_version("1:6.0.11+dfsg-1"), (6, 0, 11))
        self.assertEqual(parse_version("Verilator 5.020 2024-01-01"), (5, 20))
        self.assertIsNone(parse_version("no digits"))
        self.assertIsNone(parse_version(None))

    def test_compare_pads_with_zeros(self):
        self.assertEqual(compare("8.0", "8.0.0"), 0)
        self.assertEqual(compare("9", "8.99"), 1)
        self.assertEqual(compare("2.10", "2.9"), 1)  # numeric, not lexical

    def test_satisfies(self):
        self.assertTrue(satisfies("8.0.4", ">=6.0"))
        self.assertTrue(satisfies("8.0.4", ">=6,<9"))
        self.assertFalse(satisfies("9.0.1", ">=6,<9"))
        self.assertTrue(satisfies("8.0.4", "==8.*"))
        self.assertFalse(satisfies("9.0", "==8.*"))
        self.assertTrue(satisfies("9.0", "!=8.*"))
        self.assertTrue(satisfies("42", ""))
        self.assertTrue(satisfies("8.0.4", "8.0.4"))
        self.assertFalse(satisfies(None, ">=1"))

    def test_invalid_specs_rejected(self):
        for bad in ("~=1.0", ">=abc", ">=8.*"):
            with self.assertRaises(ValueError):
                validate_spec(bad)


def tool(name, deps=()):
    return Tool.from_dict({"name": name, "depends_on": list(deps)})


class RegistryTests(unittest.TestCase):
    def test_default_registry_loads(self):
        reg = Registry.load()
        self.assertIn("ngspice", reg.names())
        self.assertIn("kicad", reg.names())

    def test_resolve_puts_dependencies_first_without_duplicates(self):
        reg = Registry([tool("app", ["lib", "cc"]), tool("lib", ["cc"]), tool("cc")])
        self.assertEqual(reg.resolve(["app"]), ["cc", "lib", "app"])
        self.assertEqual(reg.resolve(["lib", "app"]), ["cc", "lib", "app"])

    def test_cycle_is_reported_with_path(self):
        with self.assertRaises(RegistryError) as ctx:
            Registry([tool("a", ["b"]), tool("b", ["a"])])
        self.assertIn("a -> b -> a", str(ctx.exception))

    def test_unknown_dependency_rejected(self):
        with self.assertRaises(RegistryError):
            Registry([tool("a", ["ghost"])])

    def test_lookup_is_case_insensitive(self):
        reg = Registry.load()
        self.assertEqual(reg.get("pyqt5").name, "PyQt5")
        with self.assertRaises(RegistryError):
            reg.get("not-a-tool")

    def test_user_registry_overrides_and_extends(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tools.json"
            path.write_text(json.dumps({"tools": [
                {"name": "kicad", "version_spec": ">=8,<9"},
                {"name": "iverilog", "executables": ["iverilog"], "packages": {"apt": "iverilog"}},
            ]}))
            reg = Registry.load(path)
        self.assertEqual(reg.get("kicad").version_spec, ">=8,<9")
        self.assertEqual(reg.get("kicad").packages["winget"], "KiCad.KiCad")  # merged, not replaced
        self.assertIn("iverilog", reg.names())

    def test_unknown_field_rejected(self):
        with self.assertRaises(RegistryError):
            Tool.from_dict({"name": "x", "colour": "red"})


if __name__ == "__main__":
    unittest.main()
