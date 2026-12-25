import json
import unittest

from workspace_runner.contracts import (check_compatible, config_of, interface_contract, load_receipts, parse_config,
                                        project_entries, resolve_artifact, visible_guides)
from workspace_runner.errors import RunnerError
from workspace_runner.files import File, digest
from workspace_runner.templates import module_spec, starter_files

SPEC = {"checks": [["true"]]}


def raw_config(modules):
    return json.dumps({"formatVersion": 1, "modules": modules}).encode()


def guide(module, version="1.0.0", artifacts=None, body=""):
    contract = {"module": module, "version": version, "artifacts": artifacts or {"catalog": "catalog.json"}}
    return File(f"# {module}\n{body}\n```runner-interface\n{json.dumps(contract)}\n```\n".encode())


class ConfigTests(unittest.TestCase):
    def test_valid_config(self):
        parsed = parse_config(raw_config({"orders": {**SPEC, "readableModules": ["identity"]}, "identity": SPEC}))
        self.assertEqual(parsed["modules"]["orders"]["readableModules"], ["identity"])
        self.assertEqual(config_of({"runner.json": File(raw_config({"a": SPEC}))})["formatVersion"], 1)
        with self.assertRaisesRegex(RunnerError, "Missing runner.json"):
            config_of({})

    def test_invalid_configs(self):
        cases = {
            "version": json.dumps({"formatVersion": 2, "modules": {"a": SPEC}}).encode(),
            "no modules": raw_config({}),
            "name": raw_config({"Orders": SPEC}),
            "unknown key": raw_config({"a": {**SPEC, "network": True}}),
            "no checks": raw_config({"a": {**SPEC, "checks": []}}),
            "empty check": raw_config({"a": {**SPEC, "checks": [[]]}}),
            "self read": raw_config({"a": {**SPEC, "readableModules": ["a"]}}),
            "unknown read": raw_config({"a": {**SPEC, "readableModules": ["b"]}}),
            "case alias": raw_config({"ab": SPEC, "aB": SPEC}),
            "not json": b"{",
            "not object": b"[]",
        }
        for label, raw in cases.items():
            with self.subTest(label), self.assertRaises(RunnerError):
                parse_config(raw)


class InterfaceTests(unittest.TestCase):
    def tree(self, **kwargs):
        return {"interface.inquiry.md": guide("orders", **kwargs), "catalog.json": File(b"{}"), "other.json": File(b"{}")}

    def test_template_guide_is_a_valid_contract(self):
        self.assertEqual(interface_contract(starter_files("orders")["interface.inquiry.md"], "orders")["version"], "1.0.0")

    def test_compatible_changes(self):
        old = self.tree()
        check_compatible("orders", old, old)
        check_compatible("orders", old, self.tree(version="1.1.0", artifacts={"catalog": "catalog.json", "other": "other.json"}))

    def test_breaking_changes_are_refused(self):
        old = self.tree()
        cases = [
            ("Breaking", self.tree(version="1.1.0", artifacts={"renamed": "catalog.json"})),
            ("Breaking", self.tree(version="1.1.0", artifacts={"catalog": "other.json"})),
            ("version increment", self.tree(artifacts={"catalog": "catalog.json", "other": "other.json"})),
            ("nondecreasing", self.tree(version="2.0.0")),
            ("nondecreasing", self.tree(version="0.9.0")),
            ("cannot remove", {"catalog.json": File(b"{}")}),
        ]
        for pattern, new in cases:
            with self.subTest(pattern), self.assertRaisesRegex(RunnerError, pattern):
                check_compatible("orders", old, new)
        missing = self.tree(version="1.1.0")
        del missing["catalog.json"]
        with self.assertRaisesRegex(RunnerError, "missing"):
            check_compatible("orders", old, missing)

    def test_guides_must_be_portable(self):
        for body in ("[x](./catalog.json)", "[x](../identity.inquiry.md)", "[ref]: https://example.com"):
            with self.subTest(body), self.assertRaises(RunnerError):
                interface_contract(guide("orders", body=body), "orders")
        interface_contract(guide("orders", body="[a](module:identity:catalog) [b](https://x.y) [c](#top)"), "orders")

    def test_contract_block_rules(self):
        for content in (b"no block", b"```runner-interface\n{}\n```\n", b"\xff"):
            with self.subTest(content), self.assertRaises(RunnerError):
                interface_contract(File(content), "orders")
        with self.assertRaises(RunnerError):
            interface_contract(guide("identity"), "orders")


class ProjectViewTests(unittest.TestCase):
    def setUp(self):
        self.config = {"formatVersion": 1, "modules": {
            "orders": module_spec("orders", ["identity"]),
            "identity": module_spec("identity", []),
            "payments": module_spec("payments", [])}}
        self.files = {}
        for name in self.config["modules"]:
            self.files.update(project_entries(name, starter_files(name)))
        self.files["identity/private.txt"] = File(b"PRIVATE")

    def test_visible_guides_are_own_and_readable_only(self):
        self.assertEqual(set(visible_guides(self.files, self.config, "orders")), {"orders.inquiry.md", "identity.inquiry.md"})
        self.assertEqual(set(visible_guides(self.files, self.config, "identity")), {"identity.inquiry.md"})

    def test_inconsistent_public_guide_is_refused(self):
        self.files["identity.inquiry.md"] = File(self.files["identity.inquiry.md"].content + b"\n")
        with self.assertRaisesRegex(RunnerError, "inconsistent"):
            visible_guides(self.files, self.config, "orders")

    def test_artifacts_resolve_only_when_declared_and_permitted(self):
        file, receipt = resolve_artifact(self.files, self.config, "orders", "identity:catalog")
        self.assertEqual(receipt, {"module": "identity", "artifact": "catalog", "version": "1.0.0",
                                   "sourcePath": "identity/catalog.json", "sha256": digest(file.content)})
        for request, message in (("identity:private", "Unknown public artifact"), ("payments:catalog", "cannot call"),
                                 ("orders:catalog", "cannot call"), ("identity", "module:artifactId")):
            with self.subTest(request), self.assertRaisesRegex(RunnerError, message):
                resolve_artifact(self.files, self.config, "orders", request)

    def test_persisted_receipts_must_match_their_inputs(self):
        _, receipt = resolve_artifact(self.files, self.config, "orders", "identity:catalog")
        receipt.update(providerCommit="abc", destination="inputs/identity/catalog")
        workspace = {"inputs/identity/catalog": self.files["identity/catalog.json"],
                     "dependencyReceipts.json": File(json.dumps([receipt]).encode())}
        self.assertEqual(load_receipts(workspace), [receipt])
        workspace["inputs/identity/catalog"] = File(b"tampered")
        with self.assertRaisesRegex(RunnerError, "does not match"):
            load_receipts(workspace)
        workspace["dependencyReceipts.json"] = File(json.dumps([{**receipt, "destination": "elsewhere"}]).encode())
        with self.assertRaisesRegex(RunnerError, "destination"):
            load_receipts(workspace)

class EarlierProjectTests(unittest.TestCase):
    def test_a_config_that_still_names_an_image_is_accepted(self):
        self.assertIn("a", parse_config(raw_config({"a": {**SPEC, "image": "python:3.14"}}))["modules"])


if __name__ == "__main__":
    unittest.main()
