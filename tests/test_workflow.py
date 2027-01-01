"""Offline contract, real local I/O and negative tests with synthetic data."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from trona import builder, contract as c, example, installer, local
from trona.__main__ import main


def private_record(mode):
    """Fake record, no images. Suitable for metadata checks only."""
    ref = c.parse(example.files("upgrade")["reference.json"])
    ref["mode"] = mode
    ref["evidence"] = None
    for table in (ref["before"], ref["after"]):
        for role, size in c.SIZES.items():
            table[role]["bytes"] = size
    ref["inputs"] = {k: c.record(k.encode()[:limit]) for k, limit in c.limits(mode).items()}
    for role, size in {"token": 8, "filesystem": 32, "profile_id": 32, "header": 2048,
                       "lineage_image": 36753408, "effective": 36753408,
                       "lineage_initrd": 946318}.items():
        if role in ref["inputs"]:
            ref["inputs"][role]["bytes"] = size
    for k in set(c.MATCHED) & ref["inputs"].keys():
        ref["inputs"][k] = ref["before"][k]
    ref["unit"] = ref["inputs"]["original_tree"]["sha256"]
    return ref


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=local.temp_parent())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.case = self.root / "case"
        self.out = self.root / "out"
        self.manifest = self.out / "manifest.json"
        self.example = example.files("upgrade")
        self.ref = c.parse(self.example["reference.json"])
        self.inventory = c.parse(self.example["inventory.json"])
        self.backup = c.parse(self.example["backup.json"])

    def invoke(self, *args, status=0):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(list(map(str, args))), status, stderr.getvalue())
        if status:
            self.assertIn("STOP", stderr.getvalue())
            self.assertNotIn(str(self.root), stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")
        return stdout.getvalue()

    def test_examples_are_repeatable_and_redacted(self):
        for scenario in c.SCENARIOS:
            case = self.root / scenario
            self.invoke("example", scenario, case)
            outputs = [self.root / (scenario + suffix) for suffix in ("-a", "-b")]
            for out in outputs:
                self.invoke("build", case, out)
            def snapshot(path):
                return {p.name: p.read_bytes() for p in path.iterdir()}
            self.assertEqual(snapshot(outputs[0]), snapshot(outputs[1]))
            self.assertEqual(snapshot(case), example.files(scenario))
            args = ["simulate", case, outputs[0] / "manifest.json", "--json"]
            first = self.invoke(*args)
            self.assertEqual(first, self.invoke(*args))
            self.assertNotIn(str(case), first)
            self.assertNotIn(c.digest(example.files(scenario)["reference.json"]), first)
            result = json.loads(first)
            self.assertEqual(result["scenario"], scenario)
            self.assertEqual(result["install_order"][-1], "boot")
            self.assertEqual(result["counts"]["matched_rollbacks"], 7)
            self.assertGreater(result["counts"]["fault_cases"], 1000)
            self.assertEqual(result["budget"]["reserve_bytes"], 4 * c.GIB)
            self.assertEqual(result["budget"]["profile_capacity"], 2 * c.GIB)

    def test_missing_case_existing_output_and_nested_output(self):
        self.invoke("build", self.case, self.out, status=1)
        self.assertFalse(self.out.exists())
        local.write_set(self.case, self.example)
        self.invoke("build", self.case, self.case / "other", status=1)
        self.assertFalse((self.case / "other").exists())
        self.out.mkdir()
        (self.out / "retain").write_bytes(b"untouched")
        self.invoke("build", self.case, self.out, status=1)
        self.assertEqual([p.read_bytes() for p in self.out.iterdir()], [b"untouched"])

    def test_existing_input_directory_via_an_alias(self):
        local.write_set(self.case, self.example)
        alternate = self.root / "alternate"
        alternate.mkdir()
        nested = alternate / "inputs"
        nested.mkdir()
        # Model the same directory under a second spelling, e.g. a Windows short name.
        original = local._chain
        case_id = original(self.case)[-1]

        def alias(path, **options):
            ids = original(path, **options)
            if path.is_relative_to(alternate):
                ids[len(alternate.parts) - 1] = case_id
            return ids

        with patch("trona.local._chain", side_effect=alias), patch("trona.local.write_set") as writer:
            with self.assertRaises(ValueError):
                builder.build(self.case, nested / "result")
            writer.assert_not_called()

    def test_independent_pin_and_private_case_with_no_backup(self):
        for mode in ("replay", "components"):
            ref = private_record(mode)
            raw = c.encode(ref)
            case = self.root / mode
            local.write_set(case, {"reference.json": raw, "manifest.json": c.encode(c.manifest(ref))})
            pin = c.digest(raw)
            self.assertEqual(builder.reference(case, pin), ref)
            for wrong in (None, c.digest(b"wrong")):
                with self.assertRaises(c.Stop):
                    builder.reference(case, wrong)
            with self.assertRaisesRegex(c.Stop, "Missing independent"):
                installer.rehearse(case, case / "manifest.json", pin)
            self.invoke("build", case, self.out, "--pin", pin, status=1)
            self.assertFalse(self.out.exists())

    def test_manifest_changes_never_reach_simulation(self):
        local.write_set(self.case, self.example)
        builder.build(self.case, self.out)
        with patch("trona.simulator.simulate") as model:
            for field in c.manifest(self.ref):
                revised = c.manifest(self.ref)
                revised[field] = None
                self.manifest.write_bytes(c.encode(revised))
                self.invoke("simulate", self.case, self.manifest, status=1)
            self.manifest.write_bytes(b"PK\x03\x04inert")
            self.invoke("simulate", self.case, self.manifest, status=1)
            model.assert_not_called()

    def test_evidence_swaps_and_missing_files(self):
        local.write_set(self.case, self.example)
        builder.build(self.case, self.out)
        for key in ("inventory.json", "backup.json"):
            path = self.case / key
            path.write_bytes(example.files("first-install")[key])
            with self.assertRaisesRegex(c.Stop, "Stale"):
                installer.rehearse(self.case, self.manifest)
            path.unlink()
            self.invoke("simulate", self.case, self.manifest, status=1)
            path.write_bytes(self.example[key])

    def test_invalid_claims_stop_even_with_matching_pins(self):
        bad = {"links": True, "mounted": True, "dirty": True, "leftovers": True,
               "charging_verified": False, "battery_percent": 59, "free_bytes": 4 * c.GIB,
               "external_free_bytes": 1, "unit": c.digest(b"other"), "snapshot": c.digest(b"stale"),
               "before": {}, "other": 1}
        for key, value in list(bad.items()) + [("battery_percent", True), ("battery_percent", 101),
                                             ("free_bytes", 32 * c.GIB), ("mounted", 0)]:
            changed = self.inventory | {key: value}
            self.ref["evidence"]["inventory"] = c.digest(c.encode(changed))
            with self.subTest(key=key), self.assertRaises(c.Stop):
                c.evidence(self.ref, changed, self.backup)
        self.ref["evidence"]["inventory"] = c.digest(c.encode(self.inventory))
        for key in ("verified", "restore_on_copy", "external", "snapshot", "before"):
            changed = self.backup | {key: False}
            self.ref["evidence"]["backup"] = c.digest(c.encode(changed))
            with self.subTest(key=key), self.assertRaises(c.Stop):
                c.evidence(self.ref, self.inventory, changed)

    def test_reject_unsupported_record_even_with_supplied_pin(self):
        raw = self.example["reference.json"]
        for i, bad in enumerate((b'{"tool":1,' + raw[1:], raw[:-1], b"null\n",
                                 b'{"a":NaN}\n', b'{"a":1e999}\n', b"[" * 2000,
                                 c.encode(self.ref | {"tool": "new"}))):
            case = self.root / str(i)
            local.write_set(case, {"reference.json": bad})
            with self.assertRaises(c.Stop):
                builder.reference(case, c.digest(bad))

    def test_private_contract_and_protected_roles(self):
        ref = private_record("components")
        c.validate(ref)
        for key, value in (("layout", {}), ("model", "other"), ("unit", c.digest(b"bad")),
                           ("snapshot", "0" * 64), ("scenario", "first-install"), ("inputs", {})):
            with self.subTest(key=key), self.assertRaises(c.Stop):
                c.validate(ref | {key: value})
        for role in c.ALL:
            revised = deepcopy(ref)
            revised["after"][role] = (ref["before"][role] if role in c.MATCHED
                                      else c.record(b"unexpected change"))
            with self.subTest(role=role), self.assertRaises(c.Stop):
                c.validate(revised)
        for value in (True, 1.0, -1):
            ref["inputs"]["menu"]["bytes"] = value
            with self.assertRaises(c.Stop):
                c.validate(ref)

    def test_pinned_but_impossible_component_manifest(self):
        baseline = private_record("components")
        for doc in (self.inventory, self.backup):
            doc.update({k: baseline[k] for k in ("before", "snapshot", "unit", "layout")})
        baseline["evidence"] = {"inventory": c.digest(c.encode(self.inventory)),
                                "backup": c.digest(c.encode(self.backup))}
        def rehearse(ref, folder):
            raw = c.encode(ref)
            local.write_set(folder, {"reference.json": raw, "inventory.json": c.encode(self.inventory),
                                     "backup.json": c.encode(self.backup),
                                     "manifest.json": c.encode(c.manifest(ref))})
            return installer.rehearse(folder, folder / "manifest.json", c.digest(raw))
        self.assertEqual(rehearse(baseline, self.case)["scenario"], "upgrade")
        with patch("trona.simulator.simulate") as model:
            for role in ("token", "filesystem", "profile_id", "header", "lineage_image",
                         "effective", "lineage_initrd", "guard", "checks", "vendor"):
                ref = deepcopy(baseline)
                if role in ("guard", "checks"):
                    ref["after"][role]["bytes"] += 1
                elif role == "vendor":
                    for field in ("after", "before"):
                        ref[field][role]["sha256"] = ref[field]["system"]["sha256"]
                else:
                    ref["inputs"][role]["bytes"] = 1
                with self.subTest(role=role), self.assertRaises(c.Stop):
                    rehearse(ref, self.root / role)
            model.assert_not_called()

    def test_bad_image_or_bad_rebuild_cannot_succeed(self):
        local.write_set(self.case, self.example)
        self.invoke("verify-images", self.case, self.case, self.case, status=1)
        data = example.artifacts("new")
        data["guard"] = b"?" + data["guard"][1:]
        with patch("trona.builder.rebuild", return_value=data):
            self.invoke("build", self.case, self.out, status=1)
        self.assertFalse(self.out.exists())

    def test_external_image_records_are_both_checked(self):
        ref = private_record("replay")
        raw = c.encode(ref)
        local.write_set(self.case, {"reference.json": raw})
        pins = [ref["before"][k] for k in ("system", "vendor")]
        for values, status in ((pins, 0), (pins[::-1], 1), ([pins[0]] * 2, 1)):
            with patch("trona.local.file_record", side_effect=values):
                self.invoke("verify-images", self.case, "system", "vendor",
                            "--pin", c.digest(raw), status=status)
