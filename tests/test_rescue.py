"""Independent Rescue CLI and record tests, exclusively on invented data."""

from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
from io import StringIO
import gzip
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from trona import rescue, local, contract as c
from trona.__main__ import main

if __package__:
    from . import test_hardware, test_replay
else:
    import test_hardware
    import test_replay


def spec():
    files = {k: {"bytes": n, "sha256": c.digest(k.encode())} for k, n in rescue.SIZE.items()}
    inside = {k: {"bytes": n, "sha256": c.digest(k.encode())}
              for k, n in rescue.rescue_ext4.FILES.items()}
    files["guard"] = inside[rescue.GUARD].copy()
    files["checks"] = inside[rescue.CHECKS].copy()
    return dict(schema="trona-rescue-1", mode="AB42", model="KFTRWI", layout=deepcopy(c.LAYOUT),
                unit=c.digest(b"unit"), snapshot=c.digest(b"snapshot"), filesystem="21" * 16,
                profile_id="43" * 16, offline=True, files=files, inside=inside)


class RescueRecords(unittest.TestCase):
    def test_installed_verifier_has_an_applied_marker(self):
        token = b"EXAMPLE1"
        a, b = c.digest(b"system").encode(), c.digest(b"vendor").encode()
        verify = b"\0".join([b"\x7fELF", b"TR21" + token, a, b, b"system-test21.img",
                              b"vendor-ab39-connection.img", b"data-ab36.ext4", b""])
        rescue._installed_verifier(verify, token, token, a, b)
        for arg in ((verify, token, token[::-1]), (verify, token[::-1], token[::-1]),
                    (verify + b"TR21XXXXXXXX", token, token),
                    (verify + b"TR21" + token, token, token),
                    (verify.replace(token, b"XXXXXXXX"), b"XXXXXXXX", b"XXXXXXXX")):
            with self.assertRaises(ValueError):
                rescue._installed_verifier(*arg, a, b)

    def test_pinned_record_and_known_lengths(self):
        private = spec()
        raw = c.encode(private)
        self.assertEqual(rescue._reference(raw, c.digest(raw)), private)
        self.assertEqual(private["files"]["shared"]["bytes"], 31_058_804_224)
        for bad in (None, c.digest(raw + b" "), "0" * 64, c.digest(raw).upper()):
            with self.assertRaises(c.Stop):
                rescue._reference(raw, bad)

    def test_even_pinned_inconsistent_records_fail(self):
        ref = spec()
        for changes in ({"schema": 1}, {"offline": 1}, {"mode": "example"}, {"model": "other"},
                        {"layout": dict(c.LAYOUT, sector_bytes=512.0)}, {"unit": ref["snapshot"]},
                        {"filesystem": ref["profile_id"]}, {"filesystem": "0"*32}, {"other": 1},
                        {"inside": {}}, {"files": {}}, {"profile_id": True},
                        {"files": dict(ref["files"], guard=c.record(b"other"))},
                        {"files": dict(ref["files"], shared=dict(ref["files"]["shared"], bytes=1))},
                        {"files": dict(ref["files"], checks=dict(ref["files"]["checks"],
                                                                  sha256=c.digest(b"mixed")))},
                        {"files": dict(ref["files"], recovery=dict(ref["files"]["recovery"],
                                             sha256=ref["files"]["boot"]["sha256"]))}):
            raw = c.encode(ref | changes)
            with self.assertRaises(c.Stop):
                rescue._reference(raw, c.digest(raw))

    def test_boot_selector_points_at_the_inspected_files(self):
        ref = spec()
        parts, script, _ = test_hardware.ConsumerTests.example_inputs()
        script = script.replace(parts["filesystem"], ref["filesystem"].encode())
        script = script.replace(parts["profile_id"], ref["profile_id"].encode())
        script += (b'PAYLOAD_ROOT=/.trona-selector/payloads-v1\n    d=/mnt/p18/.lineage18\n'
                   b'    state="$d/data-ab36.ext4"\n')
        inside = ref["inside"]
        for path, record in inside.items():
            if not path.startswith(rescue.ROOT):
                continue
            system, leaf = path[len(rescue.ROOT):].split("/")
            key = system + "_" + ("image" if leaf.startswith("Image") else leaf)
            label = key.upper().encode() + b"_BYTES="
            script = re.sub(b"^" + label + b"[0-9]+$", label + str(record["bytes"]).encode(), script, flags=re.M)
            script = script.replace(c.digest(parts[key]).encode(), record["sha256"].encode())
        token = b"EXAMPLE1"
        tree = test_hardware.tree(test_hardware.ORIGINAL)
        ref["unit"] = rescue._unit(tree)
        verifier = b"\0".join([b"\x7fELF", b"TR21" + token, inside[rescue.SYSTEM]["sha256"].encode(),
                               inside[rescue.VENDOR]["sha256"].encode(), b"system-test21.img",
                               b"vendor-ab39-connection.img", b"data-ab36.ext4",
                               bytes.fromhex(ref["filesystem"]) + bytes(48) + bytes.fromhex(ref["profile_id"])])
        ram = gzip.compress(test_replay.archive([(b"init", verifier), (b"token", token)]), mtime=0)
        script += (b"TRONA-SELECTOR token=EXAMPLE1\nTR21EXAMPLE1.*CHAIN ORIGINAL-INIT\n"
                   b"AB33_DTB_SHA=" + c.digest(tree).encode() + b"\nAB33_EMBEDDED_INITRD_SHA="
                   + c.digest(ram).encode() + b"\n")

        def check(data):
            boot = test_replay.envelope(test_replay.archive([
                (b"init", data), (b"token", token), (rescue.hardware._TREE.encode(), tree),
                (rescue.hardware._NEXT_RAM.encode(), ram)]))
            rescue._selector(boot, ref)

        check(script)
        for old, new in ((b"payloads-v1", b"payloads-v2"), (b"fail P18-UUID", b"removed"),
                         (b'[ "$p18_uuid"', b'# [ "$p18_uuid"'), (b'[ "$state_uuid"', b'# [ "$state_uuid"'),
                         (b"data-ab36", b"data-other"), (b"d=/mnt/p18", b"d=/mnt/tmp"),
                         (b"OMARCHY_IMAGE_BYTES=", b"OMARCHY_IMAGE_BYTES=9")):
            with self.subTest(field=old), self.assertRaises(ValueError):
                check(script.replace(old, new))

    def test_unit_binds_every_field_and_length(self):
        nodes = {b"/": {b"compatible": b"KFTRWI"}, b"/idme/serial": {b"value": b"example"},
                 b"/idme/board_id": {b"value": b"board"},
                 b"/chosen": {b"atag,devinfo": b"info", b"atag,videolfb-lcmname": b"panel"}}
        with patch.object(rescue.hardware, "_tree", return_value=(nodes, None)):
            expected = rescue._unit(b"example")
            for fields in nodes.values():
                for key, value in fields.items():
                    fields[key] = value + b"!"
                    self.assertNotEqual(rescue._unit(b"example"), expected)
                    fields[key] = value
            nodes[b"/chosen"] = {b"atag,devinfo": b"infop", b"atag,videolfb-lcmname": b"anel"}
            self.assertNotEqual(rescue._unit(b"example"), expected)


class RescueIntegration(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(dir=local.temp_parent())
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "private-example"
        self.backup = self.root / "backup"
        self.restored = self.root / "restored"
        self.example = rescue.sample()

    def cli(self, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["rescue", *map(str, args)])
        self.assertEqual(code, status, err.getvalue())
        for secret in (self.root.name, self.source.name, c.digest(self.example["boot.bin"])):
            self.assertNotIn(secret, out.getvalue() + err.getvalue())
        if status:
            self.assertIn("STOP", err.getvalue())
            self.assertFalse(out.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_demo_requires_actual_corruption_rejection(self):
        self.assertIn("damage", self.cli("demo"))
        original = rescue.run

        def fail_wrong_way(action, folder, *args, **kwargs):
            if folder.name == "fault":
                raise ValueError("unrelated simulated failure")
            return original(action, folder, *args, **kwargs)

        with patch.object(rescue, "run", fail_wrong_way):
            self.cli("demo", status=1)

    def test_cli_round_trip_and_separate_stages(self):
        self.cli("example", self.source)
        self.cli("example", self.source, status=1)
        self.cli("backup", self.source, self.backup)
        self.cli("restore-copy", self.backup, self.restored)
        for stage, folder in zip(rescue.STAGES, (self.source, self.backup, self.restored)):
            for name, blob in self.example.items():
                self.assertEqual((folder / name).read_bytes(), blob)
            result = json.loads(self.cli("verify", folder, "--stage", stage, "--json"))
            self.assertEqual(result, {"mode": "example", "roles": 7, "stage": stage,
                                      "bytes": sum(len(v) for k, v in self.example.items() if k.endswith(".bin")),
                                      "scope": "offline-files-only"})
            for wrong in set(rescue.STAGES) - {stage}:
                self.cli("verify", folder, "--stage", wrong, status=1)
        self.cli("restore-copy", self.backup, self.restored, status=1)
        self.cli("backup", self.source, self.source / "child", status=1)
        self.assertFalse((self.source / "child").exists())

    def test_wrong_format_and_pin_do_not_create_output(self):
        local.write_set(self.source, self.example)
        self.cli("backup", self.source, self.backup, "--pin", c.digest(b"another"), status=1)
        ref = self.source / "reference.json"
        for raw in (c.encode(spec()), c.encode({"mode": "example"}), b'{"a":1,"a":2}' + b"\n"):
            ref.write_bytes(raw)
            self.cli("backup", self.source, self.backup, status=1)
        self.assertFalse(self.backup.exists())

    def test_conflicting_cli_evidence_never_uses_last_value(self):
        local.write_set(self.source, self.example)
        pin = c.digest(self.example["reference.json"])
        for flags in (["--stage", "restored", "--stage=source"],
                      ["--stage", "source", "--pin", c.digest(b"wrong"), "--pin=" + pin]):
            err = StringIO()
            with redirect_stderr(err), redirect_stdout(StringIO()), self.assertRaises(SystemExit) as stopped:
                main(["rescue", "verify", str(self.source), *flags])
            self.assertEqual(stopped.exception.code, 2)
            self.assertNotIn(pin, err.getvalue())
            self.assertNotIn(self.source.name, err.getvalue())

    def test_no_recovery_from_incomplete_or_damaged_backup(self):
        local.write_set(self.source, self.example)
        rescue.run("backup", self.source, self.backup)
        for path in self.backup.iterdir():
            saved = path.read_bytes()
            path.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
            self.cli("restore-copy", self.backup, self.restored, status=1)
            self.assertFalse(self.restored.exists())
            path.write_bytes(saved)
        marker = self.backup / "backup.json"
        marker.rename(marker.with_suffix(".json.pending"))
        self.cli("restore-copy", self.backup, self.restored, status=1)
        self.assertFalse(self.restored.exists())

    def test_bad_shared_hash_is_actionable(self):
        local.write_set(self.source, self.example)
        path = self.source / "shared.bin"
        path.write_bytes(path.read_bytes()[::-1])
        self.assertIn("digest mismatch", self.cli("backup", self.source, self.backup, status=1))
        self.assertFalse(self.backup.exists())

    def test_interruption_never_reports_success(self):
        local.write_set(self.source, self.example)
        with patch.object(rescue.rescue_io, "_finish", side_effect=KeyboardInterrupt):
            self.cli("backup", self.source, self.backup, status=130)
        self.assertTrue((self.backup / "boot.bin").is_file())
        self.assertFalse((self.backup / "backup.json").exists())
        self.cli("verify", self.backup, "--stage", "backup", status=1)
        self.cli("restore-copy", self.backup, self.restored, status=1)
        self.assertFalse(self.restored.exists())

    def test_image_read_is_bounded(self):
        path = self.root / "shared.bin"
        path.write_bytes(b"01234567")
        with rescue._random_reader(path, 8) as read:
            self.assertEqual(read(3, 5), b"34567")
            for pos, length in ((-1, 2), (0, 0), (0, 9), (7, 2), (False, 1)):
                with self.assertRaises(c.Stop):
                    read(pos, length)
        with self.assertRaises(ValueError):
            with rescue._random_reader(path, 9):
                self.fail("length mismatch")

    def test_interrupted_job_cannot_pass_as_any_prior_stage(self):
        local.write_set(self.source, self.example)
        rescue.run("backup", self.source, self.backup)

        def stop(phase, done, total):
            if phase == "copy" and done == total:
                raise KeyboardInterrupt

        for action, folder in (("backup", self.source), ("restore-copy", self.backup)):
            out = self.root / ("partial-" + action)
            with self.assertRaises(KeyboardInterrupt):
                rescue.run(action, folder, out, progress=stop)
            for stage in rescue.STAGES:
                with self.assertRaises(ValueError):
                    rescue.run("verify", out, stage=stage)
