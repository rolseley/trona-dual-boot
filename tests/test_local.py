"""Use only newly generated regular files and synthetic link targets."""

import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from trona import local


class LocalTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory(dir=local.temp_parent())
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)
        self.folder = self.root / "Sample files"
        self.files = {"source.json": b"{}\n", "gpt_primary.bin": b"sample", "check-2.txt": b"a"}
        self.limits = {name: len(data) for name, data in self.files.items()}

    def test_round_trip_exact_limits_and_exclusive_output(self):
        local.write_set(self.folder, self.files)
        self.assertEqual(local.read_set(self.folder, self.limits), self.files)
        with self.assertRaises(ValueError):
            local.write_set(self.folder, {"source.json": b"changed"})
        for name, data in self.files.items():
            path = self.folder / name
            self.assertEqual(local.read_file(path, len(data)), data)
            self.assertEqual(local.file_record(path, len(data)),
                             {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            with self.assertRaises(ValueError):
                local.read_file(path, len(data) - 1)

    def test_select_one_temp_parent_without_discovery_or_writes(self):
        with patch.dict(os.environ, {"TMPDIR": str(self.root), "TEMP": "unused"}), \
                patch.object(tempfile, "gettempdir", side_effect=AssertionError), \
                patch.object(tempfile, "_get_default_tempdir", side_effect=AssertionError), \
                patch.object(os, "mkdir", side_effect=AssertionError):
            self.assertEqual(local.temp_parent(), self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_temp_parent_cannot_fall_back_to_another_choice(self):
        bad = [r"\\test.invalid\share", "//test.invalid/share", "relative", str(self.root / "missing")]
        file = self.root / "regular"
        file.write_bytes(b"synthetic")
        for choice in bad + [str(file)]:
            with self.subTest(choice=choice), \
                    patch.dict(os.environ, {"TMPDIR": choice, "TEMP": str(self.root)}), \
                    patch.object(os, "mkdir", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                local.temp_parent()
        self.assertEqual(list(self.root.iterdir()), [file])

    def test_linux_temp_permissions(self):
        from types import SimpleNamespace

        for owner, mode in [(0, 0o1777), (0, 0o755), (1000, 0o700)]:
            local._scratch_permissions(SimpleNamespace(st_uid=owner, st_mode=mode), 1000)
        for owner, mode in [(0, 0o777), (1000, 0o770), (1001, 0o755), (1001, 0o1777)]:
            with self.assertRaises(ValueError):
                local._scratch_permissions(SimpleNamespace(st_uid=owner, st_mode=mode), 1000)

    def test_streamed_digest_and_bounds(self):
        path = self.root / "Large image.blob"
        data = bytes(range(256)) * 10000
        path.write_bytes(data)
        with patch.object(local, "read_file", side_effect=AssertionError):
            self.assertEqual(local.file_record(path, len(data))["sha256"],
                             hashlib.sha256(data).hexdigest())
        for bad in (0, -1, True, 2.5, None, len(data) - 1):
            with self.assertRaises(ValueError):
                local.file_record(path, bad)

    def test_missing_extra_empty_oversize_directory(self):
        local.write_set(self.folder, self.files)
        path = self.folder / "source.json"
        for contents in (b"", b"longer"):
            path.write_bytes(contents)
            with self.assertRaises(ValueError):
                local.read_set(self.folder, self.limits)
        path.unlink()
        with self.assertRaises(ValueError):
            local.read_set(self.folder, self.limits)
        path.mkdir()
        with self.assertRaises(ValueError):
            local.read_set(self.folder, self.limits)
        path.rmdir()
        path.write_bytes(b"{}")
        (self.folder / ".unexpected").write_bytes(b"x")
        with self.assertRaises(ValueError):
            local.read_set(self.folder, self.limits)

    def test_name_and_content_validation_happens_before_creation(self):
        names = ["../a", "/a", r"..\a", r"x\y", "x:y", "..", "a..b", "a.", "", "A",
                 "con", "conin$.txt", "com1.bin", "lpt9", "nul.txt", "aux.dat", "prn", "a\nb"]
        for name in names:
            with self.subTest(name=name), self.assertRaises(ValueError):
                local.write_set(self.folder, {name: b"x"})
            self.assertFalse(self.folder.exists())
        for bad in ({}, {"a": b""}, {"a": "x"}, {"a": bytearray(1)}):
            with self.assertRaises(ValueError):
                local.write_set(self.folder, bad)
            self.assertFalse(self.folder.exists())

    def test_reserved_paths_rejected_before_io(self):
        paths = [Path(r"\\test.invalid\share\file"), Path(r"\\.\example"), Path(r"\\?\C:\file"),
                 Path("//test.invalid/share/file"), self.root / "dir." / "a",
                 self.root / "CON .txt", self.root / ".." / "outside", self.root / "x:y",
                 self.root / "LPT¹.txt", self.root / "x "]
        with patch.object(os, "lstat", side_effect=AssertionError):
            for path in paths:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    local.read_file(path, 1)

    def test_linked_inputs_are_not_opened(self):
        local.write_set(self.folder, self.files)
        path = self.folder / "source.json"
        try:
            os.link(path, self.root / "other")
        except OSError:
            self.skipTest("Hard links unavailable here")
        with patch.object(os, "open", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                local.read_file(path, 10)
            with self.assertRaises(ValueError):
                local.read_set(self.folder, self.limits)

    def test_symlink_leaf_and_ancestor(self):
        local.write_set(self.folder, self.files)
        parent = self.root / "link"
        leaf = self.root / "leaf"
        try:
            parent.symlink_to(self.folder, target_is_directory=True)
            leaf.symlink_to(self.folder / "source.json")
        except OSError:
            self.skipTest("Symlink creation unavailable here")
        with self.assertRaises(ValueError):
            local.read_file(leaf, 10)
        with self.assertRaises(ValueError):
            local.read_set(parent, self.limits)
        with self.assertRaises(ValueError):
            local.write_set(parent / "out", self.files)
        with patch.dict(os.environ, {"TMPDIR": str(parent)}), self.assertRaises(ValueError):
            local.temp_parent()
        self.assertFalse((self.folder / "out").exists())

    @unittest.skipUnless(os.name == "nt", "Windows junctions only")
    def test_junction_ancestor_and_remote_drive(self):
        import _winapi

        local.write_set(self.folder, self.files)
        link = self.root / "junction"
        _winapi.CreateJunction(str(self.folder), str(link))
        try:
            with self.assertRaises(ValueError):
                local.read_file(link / "source.json", 10)
            with self.assertRaises(ValueError):
                local.write_set(link / "output", self.files)
            with patch.dict(os.environ, {"TMPDIR": str(link)}), self.assertRaises(ValueError):
                local.temp_parent()
            self.assertFalse((self.folder / "output").exists())
        finally:
            link.rmdir()
        with patch("ctypes.windll.kernel32.GetDriveTypeW", return_value=4):
            with self.assertRaises(ValueError):
                local.read_set(self.folder, self.limits)
            with self.assertRaises(ValueError):
                local.temp_parent()

    @unittest.skipUnless(os.name == "nt", "Windows streams only")
    def test_attached_streams_fail_even_without_a_colon_in_the_requested_path(self):
        local.write_set(self.folder, self.files)
        path = self.folder / "source.json"
        stream = Path(str(path) + ":extra")
        try:
            stream.write_bytes(b"synthetic extra bytes")
        except OSError:
            self.skipTest("Named streams unavailable on this volume")
        self.assertEqual(path.stat().st_size, self.limits["source.json"])
        with self.assertRaises(ValueError):
            local.read_file(path, 1024)
        with self.assertRaises(ValueError):
            local.read_set(self.folder, self.limits)
        stream.unlink()
        Path(str(self.folder) + ":extra").write_bytes(b"more synthetic bytes")
        with self.assertRaises(ValueError):
            local.read_set(self.folder, self.limits)

    def test_linux_mount_classification(self):
        mounts = (b"10 1 1:0 / / rw - ext4 test rw\n"
                  b"11 1 2:0 / /remote\\040directory rw - nfs test rw\n"
                  b"12 1 2:0 / /local/other rw - cifs test rw\n")
        local._linux_volume(b"/local/example", io.BytesIO(mounts))
        for path in (b"/remote directory", b"/remote directory/file", b"/local/other"):
            with self.assertRaises(ValueError):
                local._linux_volume(path, io.BytesIO(mounts))
        with self.assertRaises(ValueError):
            local._linux_volume(b"/local", io.BytesIO(b"malformed\n"))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "No FIFO support")
    def test_fifo_rejected_before_open(self):
        pipe = self.root / "pipe"
        os.mkfifo(pipe)
        with patch.object(os, "open", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                local.file_record(pipe, 4096)

    def test_failures_are_redacted_and_partial_outputs_never_reused(self):
        with patch.object(os, "fsync", side_effect=OSError("sensitive path")):
            with self.assertRaises(ValueError) as error:
                local.write_set(self.folder, self.files)
        self.assertNotIn("sensitive", str(error.exception))
        self.assertTrue(self.folder.exists())
        with self.assertRaises(ValueError):
            local.write_set(self.folder, self.files)
        with self.assertRaises(ValueError) as missing:
            local.read_file(self.root / "sensitive-private.bin", 1)
        self.assertNotIn("sensitive", str(missing.exception))

    def test_readback_and_final_comparison_are_independent(self):
        for index, method in enumerate(("read_file", "read_set")):
            folder = self.root / f"case-{index}"
            with patch.object(local, method, return_value=None):
                with self.assertRaises(ValueError):
                    local.write_set(folder, self.files)
            self.assertTrue(folder.is_dir())

    def test_file_growth_and_late_extra_member_stop_the_read(self):
        local.write_set(self.folder, self.files)
        path = self.folder / "source.json"
        original_read = os.read

        def grow(fd, n):
            data = original_read(fd, n)
            if data:
                path.write_bytes(b"longer")
            return data

        with patch.object(os, "read", grow):
            with self.assertRaises(ValueError):
                local.read_file(path, 1024)
        path.write_bytes(self.files["source.json"])

        def add_extra(fd, n):
            (self.folder / "extra").write_bytes(b"late")
            return original_read(fd, n)

        with patch.object(os, "read", add_extra):
            with self.assertRaises(ValueError):
                local.read_set(self.folder, self.limits)
