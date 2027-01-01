"""Synthetic, independent checks of the offline interruption model."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from itertools import product
from unittest.mock import patch

from trona import local, simulator


CORE = ("guard", "checks", "boot")
NEW = ("system", "vendor", "profile")
FIXED = ("recovery", "gpt_primary", "gpt_backup")


def fixture(first=False):
    before = {k: (b"sensitive-A-" + k.encode()) * 4 for k in CORE + NEW + FIXED}
    after = {**before, **{k: before[k].replace(b"-A-", b"-B-") for k in CORE}}
    if first:
        for key in NEW:
            del before[key]
        after["profile"] = bytes(4096)
    return before, after


class SimulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upgrade = simulator.simulate(*fixture())
        cls.first = simulator.simulate(*fixture(first=True))

    def test_repeatable_redacted_offline_report(self):
        old, new = fixture()
        report = simulator.simulate(dict(reversed(old.items())), new)
        self.assertEqual(self.upgrade, report)
        self.assertEqual((old, new), fixture())
        encoded = json.dumps(report)
        self.assertNotIn("sensitive", encoded)
        self.assertNotIn("tmp", encoded)
        self.assertIn("synthetic", encoded.lower())

    def test_scope_and_order(self):
        for report, order in [(self.upgrade, CORE), (self.first, NEW + CORE)]:
            self.assertEqual(report["install_order"], list(order))
            self.assertEqual(report["rollback_order"], list(CORE))
            self.assertCountEqual(report["preserved"], set(NEW + FIXED) - set(order))
            self.assertCountEqual(report["backup_order"], CORE)
            self.assertEqual(report["counts"]["matched_rollbacks"], 7)
            self.assertEqual(report["counts"]["bad_backups_stopped"], 42)
            self.assertGreaterEqual(report["counts"]["repeat_attempts_stopped"], 9)
            self.assertEqual(report["counts"]["unknown_bytes_stopped"], 9)
            self.assertGreater(report["counts"]["fault_cases"], 100)
        self.assertIn("retained", str(self.first["conclusions"]))

    def test_every_transition_has_a_cut_and_a_failure(self):
        for report in (self.upgrade, self.first):
            traces = report["interruptions"]
            self.assertEqual(len(traces), 9)  # Backup, install and seven rollbacks
            for name, trace in traces.items():
                phase = name.split()[0]
                order = report[phase + "_order"]
                self.assertEqual([k.split(".")[0] for k in trace if k.endswith(".write")], order)
                for role in order:
                    for op in ("source", "write", "sync", "readback"):
                        self.assertIn(role + "." + op, trace)
                    if phase == "backup" or role != "boot":
                        for op in ("stage_readback", "rename", "directory_sync"):
                            self.assertIn(role + "." + op, trace)
                    row = trace[role + ".write"]
                    self.assertIn("short", row)
                    self.assertIn("torn", row)
                    self.assertEqual(row["torn"], "inspect")
                    self.assertEqual(trace[role + ".source"]["changed"], "inspect")
                for role in CORE + FIXED:
                    self.assertEqual(trace[role + ".audit"]["damaged"], "inspect")
                for row in trace.values():
                    self.assertIn("failure", row)
                    self.assertIn("interrupted", row)
                    self.assertEqual(row["lost_media"], "inspect")

    def test_split_pair_and_boot_alone_never_count_as_a_rollback(self):
        install = self.upgrade["interruptions"]["install"]
        self.assertEqual(install["guard.rename"]["failure"], "previous")
        self.assertEqual(install["guard.rename"]["interrupted"], "mixed")
        self.assertEqual(install["checks.rename"]["interrupted"], "mixed")
        self.assertEqual(install["boot.write"]["interrupted"], "candidate")
        self.assertEqual(install["boot.write"]["short"], "inspect")
        self.assertEqual(self.first["interruptions"]["install"]["profile.rename"]["interrupted"],
                         "previous-with-files")

    def test_all_recognized_mixed_sets_and_bad_backups(self):
        old, new = fixture()
        for bits in product((False, True), repeat=3):
            view = {**old, **{"saved_" + role: old[role] for role in CORE}}
            for role, changed in zip(CORE, bits):
                if changed:
                    view[role] = new[role]
            expected = "candidate" if all(bits) else "mixed" if any(bits) else "previous"
            self.assertEqual(simulator._assess(view, old, new), expected)
            for role in CORE:
                damaged = view.copy()
                damaged["saved_" + role] = new[role]
                self.assertEqual(simulator._assess(damaged, old, new), "inspect")
                del damaged["saved_" + role]
                if any(bits):
                    self.assertEqual(simulator._assess(damaged, old, new), "inspect")

    def test_same_size_damage_missing_roles_and_foreign_paths(self):
        old, new = fixture()
        for role in old:
            damaged = old.copy()
            damaged[role] = bytes(len(old[role]))
            self.assertEqual(simulator._assess(damaged, old, new), "inspect")
            del damaged[role]
            self.assertEqual(simulator._assess(damaged, old, new), "inspect")
        self.assertEqual(simulator._assess({**old, "../extra": b"x"}, old, new), "inspect")
        for key in ("staging_profile", "source_vendor", "restoring_boot"):
            role = key.split("_")[1]
            self.assertEqual(simulator._assess({**old, key: old[role]}, old, new), "inspect")

    def test_partial_boot_can_look_complete_but_must_stop(self):
        old, new = fixture()
        new["boot"] = b"!" + old["boot"][1:]
        report = simulator.simulate(old, new)
        row = report["interruptions"]["install"]["boot.write"]
        self.assertEqual(row["short"], "inspect")
        self.assertEqual(row["torn"], "inspect")

    def test_initial_profile_expires_and_incomplete_payload_sets(self):
        old, new = fixture(first=True)
        saved = {"saved_" + role: old[role] for role in CORE}
        for role in NEW:
            damaged = {**new, **saved}
            del damaged[role]
            self.assertEqual(simulator._assess(damaged, old, new), "inspect")
        changed = {**new, **saved, "profile": b"x" + bytes(4095)}
        self.assertEqual(simulator._assess(changed, old, new), "inspect")

    def test_bad_inputs_rejected_before_temp_creation(self):
        old, new = fixture()
        blank, fresh = fixture(first=True)
        cases = [
            ("path", new), (old, {**new, "../extra": b"x"}),
            (old, {**new, "boot": b"x"}), (old, {**new, "guard": old["guard"]}),
            (old, {**new, "checks": b""}), (old, {**new, "guard": bytes(65537)}),
            (old, {**new, "checks": bytearray(80)}), (old, {**new, "checks": "path"}),
            (blank, {**fresh, "profile": b"x" + bytes(4095)}),
            ({**blank, "vendor": b"occupied"}, fresh),
        ]
        cases += [(old, {**new, k: b"replaced"}) for k in NEW + FIXED]
        cases += [(old, {r: v for r, v in new.items() if r != k}) for k in new]
        with patch.object(simulator, "TemporaryDirectory", side_effect=AssertionError):
            for before, after in cases:
                with self.assertRaises(ValueError):
                    simulator.simulate(before, after)

    def test_completed_and_interrupted_states_reject_repeat_install(self):
        old, new = fixture()
        self.assertTrue(simulator._fresh(old, old))
        for state in (new, {**old, "guard": new["guard"]}, {**old, "saving_boot": b"partial"},
                      {**old, "saved_boot": old["boot"]}, {**old, "staging_guard": new["guard"]}):
            self.assertFalse(simulator._fresh(state, old))

    def test_bad_temp_choice_stops_before_scratch_creation(self):
        with patch.dict(os.environ, {"TMPDIR": r"\\test.invalid\share"}), \
                patch.object(simulator, "TemporaryDirectory", side_effect=AssertionError), \
                patch.object(tempfile, "gettempdir", side_effect=AssertionError), \
                patch.object(os, "lstat", side_effect=AssertionError), \
                self.assertRaises(ValueError):
            simulator.simulate(*fixture())

    def test_every_trial_uses_and_cleans_the_checked_parent(self):
        with tempfile.TemporaryDirectory(dir=local.temp_parent()) as directory:
            with patch.dict(os.environ, {"TMPDIR": directory}), \
                    patch.object(tempfile, "gettempdir", side_effect=AssertionError), \
                    patch.object(tempfile, "_get_default_tempdir", side_effect=AssertionError), \
                    patch.object(simulator, "TemporaryDirectory", wraps=tempfile.TemporaryDirectory) as scratch:
                report = simulator.simulate(*fixture())
                self.assertEqual(scratch.call_count, len(report["interruptions"]))
                self.assertTrue(all(call.kwargs["dir"] == Path(directory) for call in scratch.call_args_list))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_real_temp_io_failures_abort_without_paths(self):
        for target in ("trona.simulator.os.fsync", "trona.simulator.Path.replace",
                       "trona.simulator.Path.read_bytes"):
            with patch(target, side_effect=OSError("sensitive path")):
                with self.assertRaises(RuntimeError) as error:
                    simulator.simulate(*fixture())
                self.assertNotIn("sensitive", str(error.exception))

    def test_final_tree_readback_failure_aborts(self):
        read = Path.read_bytes
        count = 0

        def damaged(path):
            nonlocal count
            data = read(path)
            if path.name == "gpt_backup":
                count += 1
                if count == 2:
                    return bytes(len(data))
            return data

        with patch.object(simulator.Path, "read_bytes", damaged):
            with self.assertRaises(RuntimeError):
                simulator.simulate(*fixture())
