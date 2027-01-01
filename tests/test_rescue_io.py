"""Synthetic Rescue files and fault injection, without a device or private data."""

import errno
import os
from pathlib import Path
import shutil
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from trona import contract, local, rescue_io


class RescueIOTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory(dir=local.temp_parent())
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)
        self.source = self.root / "Rescue source files"
        self.output = self.root / "backup"
        self.marker = ("backup.json", b"synthetic receipt\n")
        self.files = {"first.bin": b"sample", "shared.bin": bytes(range(256)) * 8200}
        self.records = {name: contract.record(data) for name, data in self.files.items()}
        local.write_set(self.source, self.files)

    def copy(self, **kwargs):
        rescue_io.copy_set(self.source, self.output, self.records, self.marker, **kwargs)

    def assert_incomplete(self):
        self.assertTrue(self.output.is_dir())
        self.assertFalse((self.output / self.marker[0]).exists())
        with self.assertRaises(ValueError):
            self.copy()

    def test_round_trip_streams_every_byte_in_three_passes_then_adds_marker(self):
        observations = []
        synced = []
        sync = os.fsync

        def watch_sync(fd):
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode):
                synced.append(info.st_size)
            return sync(fd)

        def watch(phase, done, total):
            observations.append((phase, done, total))
            if phase == "verify":
                self.assertFalse(self.output.exists())
            self.assertFalse((self.output / self.marker[0]).exists())

        with patch.object(local, "read_set", side_effect=AssertionError), patch.object(os, "fsync", watch_sync):
            self.copy(progress=watch)
        self.assertEqual(synced, [len(self.marker[1]), *map(len, self.files.values())])
        amounts = [len(self.files["first.bin"]), 1 << 20, 1 << 20, 2048]
        total = sum(amounts)
        self.assertEqual(observations, [
            (phase, sum(amounts[:n]), total)
            for phase in ("verify", "copy", "readback") for n in range(1, len(amounts) + 1)
        ])
        self.assertEqual({f.name: f.read_bytes() for f in self.source.iterdir()}, self.files)
        expected = self.files | dict([self.marker])
        self.assertEqual({f.name: f.read_bytes() for f in self.output.iterdir()}, expected)
        records = {name: contract.record(data) for name, data in expected.items()}
        checks = []
        rescue_io.verify_set(self.output, records, progress=lambda *args: checks.append(args))
        total += len(self.marker[1])
        self.assertEqual(checks[-1], ("verify", total, total))
        if os.name == "posix":
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)
            for file in self.output.iterdir():
                self.assertEqual(file.stat().st_mode & 0o077, 0)

    def test_preflight_validates_entire_inventory_and_all_bytes_before_creation(self):
        second = self.source / "shared.bin"
        second.write_bytes(b"x" * len(self.files[second.name]))
        for action in (lambda: rescue_io.verify_set(self.source, self.records), self.copy):
            with self.assertRaises(ValueError):
                action()
        second.write_bytes(b"short")
        with patch.object(os, "read", side_effect=AssertionError), self.assertRaises(ValueError):
            self.copy()
        second.unlink()
        with self.assertRaises(ValueError):
            self.copy()
        second.write_bytes(self.files[second.name])
        (self.source / "extra").write_bytes(b"unrecognized")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_malformed_records_and_marker_never_create_output(self):
        original = self.records["first.bin"]
        for changes in ({"bytes": False}, {"bytes": 6.0}, {"bytes": -1},
                        {"sha256": "a" * 63}, {"sha256": None}, {"extra": 0}):
            self.records["first.bin"] = original | changes
            with self.assertRaises(ValueError):
                self.copy()
        self.records["first.bin"] = original
        for marker in (("first.bin", b"x"), ("../bad", b"x"), ("A", b"x"),
                       ("nul", b"x"), ("ok", b""), ("ok", "text"), (), None):
            with self.assertRaises(ValueError):
                rescue_io.copy_set(self.source, self.output, self.records, marker)
        self.assertFalse(self.output.exists())

    def test_aliases_existing_destinations_and_hardlinks_are_rejected(self):
        protected = self.root / "protected"
        protected.write_bytes(b"original")
        for candidate in (protected, self.source, self.source / "child",
                          self.source / ".." / "other", self.root / "missing" / "new"):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                rescue_io.copy_set(self.source, candidate, self.records, self.marker)
        self.assertEqual(protected.read_bytes(), b"original")
        self.assertFalse((self.source / "child").exists())
        self.output.mkdir()
        with self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(list(self.output.iterdir()))
        try:
            os.link(self.source / "shared.bin", self.root / "also-shared")
        except OSError:
            self.skipTest("Hard links unavailable here")
        with patch.object(os, "read", side_effect=AssertionError), self.assertRaises(ValueError):
            rescue_io.verify_set(self.source, self.records)

    @unittest.skipUnless(os.name == "nt", "Windows short paths only")
    def test_short_name_output_ancestor_alias(self):
        import ctypes

        alias = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(self.source), alias, len(alias))
        if not 0 < length < len(alias) or Path(alias.value).name == self.source.name:
            self.skipTest("Short paths disabled here")
        with self.assertRaises(ValueError):
            rescue_io.copy_set(self.source, Path(alias.value) / "child", self.records, self.marker)
        self.assertFalse((self.source / "child").exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "No FIFO support")
    def test_fifo_rejected_before_streaming(self):
        path = self.source / "shared.bin"
        path.unlink()
        os.mkfifo(path)
        with patch.object(os, "open", side_effect=AssertionError), self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_free_space_includes_marker_and_reserve_and_is_checked_again(self):
        required = sum(map(len, self.files.values())) + len(self.marker[1]) + (64 << 20)
        sufficient = SimpleNamespace(free=required)
        too_small = SimpleNamespace(free=required - 1)
        with patch.object(shutil, "disk_usage", return_value=too_small), \
                patch.object(os, "read", side_effect=AssertionError), self.assertRaises(ValueError):
            self.copy()
        with patch.object(shutil, "disk_usage", side_effect=[sufficient, too_small]), \
                self.assertRaises(ValueError):
            self.copy()
        self.assertFalse(self.output.exists())
        with patch.object(shutil, "disk_usage", return_value=sufficient):
            self.copy()

    def test_full_size_storage_preflight_does_not_wrap_or_truncate(self):
        shared = 60_661_727 * 512
        self.records["shared.bin"]["bytes"] = shared
        required = shared + len(self.files["first.bin"]) + len(self.marker[1]) + (64 << 20)
        with patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=required - 1)), \
                self.assertRaisesRegex(ValueError, "space"):
            self.copy()
        with patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=required)), \
                self.assertRaisesRegex(ValueError, "size"):
            self.copy()
        self.assertFalse(self.output.exists())

    def test_interruption_preserves_evidence_and_never_resumes(self):
        def interrupt(phase, done, total):
            if phase == "copy" and done > 1 << 20:
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.copy(progress=interrupt)
        self.assert_incomplete()
        self.assertEqual((self.output / "shared.bin").stat().st_size, 1 << 20)

    def test_full_disk_and_short_write_are_failures(self):
        write = os.write

        def fault(fd, data):
            if len(data) > 1024:
                if short:
                    return write(fd, data[:-1])
                raise OSError(errno.ENOSPC, "private path")
            return write(fd, data)

        for short in (True, False):
            self.output = self.root / str(short)
            with patch.object(os, "write", fault), self.assertRaises(ValueError) as failure:
                self.copy()
            self.assertNotIn("private", str(failure.exception))
            self.assert_incomplete()
            self.assertEqual((self.output / "first.bin").read_bytes(), self.files["first.bin"])

    def test_undetected_by_metadata_but_damaged_stream_is_rejected(self):
        read = os.read

        def damage(fd, amount):
            data = read(fd, amount)
            if phase == target and data:
                return b"x" + data[1:]
            return data

        def track(current, done, total):
            nonlocal phase
            if done == total:
                phase = {"verify": "copy", "copy": "readback"}.get(current)

        for target in ("copy", "readback"):
            phase = "verify"
            self.output = self.root / target
            with patch.object(os, "read", damage), self.assertRaises(ValueError):
                self.copy(progress=track)
            self.assert_incomplete()
            if target == "copy":
                self.assertFalse((self.output / "shared.bin").exists())

    def test_successful_write_count_does_not_substitute_for_readback(self):
        write = os.write
        with patch.object(os, "write", lambda fd, data: write(fd, b"x" * len(data))), \
                self.assertRaises(ValueError):
            self.copy()
        self.assert_incomplete()

    def test_late_change_to_an_earlier_member_is_detected(self):
        def change(phase, done, total):
            if phase == "readback" and done == total:
                (folder / name).write_bytes(b"changed")

        for index, name in enumerate(("first.bin", "extra.bin", "first.bin", "extra.bin")):
            self.output = self.root / f"case-{index}"
            folder = self.source if index < 2 else self.output
            with self.assertRaises(ValueError):
                self.copy(progress=change)
            self.assert_incomplete()
            if folder == self.source:
                if name in self.files:
                    (folder / name).write_bytes(self.files[name])
                else:
                    (folder / name).unlink()

    def test_marker_write_sync_and_readback_must_succeed_before_publication(self):
        write, sync, read = os.write, os.fsync, os.read

        def fault_write(fd, data):
            nonlocal writing_marker
            if data == self.marker[1]:
                writing_marker = True
                if fault == "short":
                    data = data[:-1]
            return write(fd, data)

        def fault_sync(fd):
            if writing_marker and fault == "sync":
                raise OSError("no sync")
            return sync(fd)

        def fault_read(fd, amount):
            data = read(fd, amount)
            if writing_marker and fault == "read" and data == self.marker[1]:
                return b"x" + data[1:]
            return data

        for fault in ("short", "sync", "read"):
            writing_marker = False
            self.output = self.root / fault
            with patch.object(os, "write", fault_write), patch.object(os, "fsync", fault_sync), \
                    patch.object(os, "read", fault_read), self.assertRaises(ValueError):
                self.copy()
            self.assert_incomplete()
            if fault == "read":
                for name, blob in self.files.items():
                    self.assertEqual((self.output / name).read_bytes(), blob)

    def test_marker_collision_never_overwrites_a_file(self):
        write = os.write
        path = self.output / self.marker[0]

        def collide(fd, data):
            if data == self.marker[1]:
                path.write_bytes(b"existing")
            return write(fd, data)

        with patch.object(os, "write", collide), self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(path.read_bytes(), b"existing")

    def test_final_marker_publication_faults_leave_only_pending_evidence(self):
        move = rescue_io._move_exclusive
        read = local.read_file
        sync = rescue_io._sync_directory

        def interrupt_after_move(source, target):
            move(source, target)
            if target == final and fault == "interrupted":
                raise KeyboardInterrupt

        def damage_after_move(path, limit):
            return b"damaged" if path == final and fault == "read" else read(path, limit)

        def fail_final_sync(folder, identity):
            if final.exists() and fault == "sync":
                raise OSError("failed")
            return sync(folder, identity)

        for fault in ("read", "sync", "interrupted"):
            self.output = self.root / fault
            final = self.output / self.marker[0]
            with patch.object(rescue_io, "_move_exclusive", interrupt_after_move), \
                    patch.object(local, "read_file", damage_after_move), \
                    patch.object(rescue_io, "_sync_directory", fail_final_sync), \
                    self.assertRaises(KeyboardInterrupt if fault == "interrupted" else ValueError):
                self.copy()
            self.assert_incomplete()
            self.assertEqual((self.output / (self.marker[0] + ".pending")).read_bytes(), self.marker[1])
