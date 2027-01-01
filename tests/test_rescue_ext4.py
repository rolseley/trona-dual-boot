"""Synthetic ext4 records in memory. No mounted image or private payloads."""

import hashlib
import struct
import unittest

from trona import contract, rescue_ext4

if __package__:
    from .test_rescue_layout import shared_prefix
else:
    from test_rescue_layout import shared_prefix


_BLOCK = 4096
_GUARD = "/usr/local/sbin/trona-update-check"
_CHECKS = "/usr/share/trona-platform/files.json"
_ARGS = "/.trona-selector/payloads-v1/omarchy/cmdline"
_INITRD = "/.trona-selector/payloads-v1/omarchy/initrd"
_PROFILE = "/.lineage18/data-ab36.ext4"
_UUID = "abcd1234" * 4


def _inode(number):
    return 7 * _BLOCK + (number - 1) * 256


def _entry(buf, pos, number, name, size, kind):
    struct.pack_into("<IHBB", buf, pos, number, size, len(name), kind)
    buf[pos + 8:pos + 8 + len(name)] = name


def _extents(buf, pos, *ranges, depth=0, capacity=4):
    struct.pack_into("<HHHHI", buf, pos, 0xf30a, len(ranges), capacity, depth, 0)
    for i, (start, count, block) in enumerate(ranges):
        offset = pos + 12 * (i + 1)
        if depth:
            struct.pack_into("<IIHH", buf, offset, start, block, 0, 0)
        else:
            struct.pack_into("<IHHI", buf, offset, start, count, 0, block)


class Fixture:
    """Only group zero and the files under test need backing memory."""

    def __init__(self):
        self.data = buf = bytearray(4 << 20)
        buf[:_BLOCK] = shared_prefix()
        struct.pack_into("<III", buf, _BLOCK, 5, 6, 7)
        buf[5 * _BLOCK:7 * _BLOCK] = b"\xff" * (2 * _BLOCK)
        self.requests = []
        self.records = {}
        self.directory(2, 2, 520, [(11, b"usr", 2), (16, b".trona-selector", 2)])
        self.directory(11, 2, 521, [(12, b"local", 2), (14, b"share", 2)])
        self.directory(12, 11, 522, [(13, b"sbin", 2)])
        self.directory(13, 12, 523, [(21, b"trona-update-check", 1)])
        self.directory(14, 11, 524, [(15, b"trona-platform", 2)])
        self.directory(15, 14, 525, [(22, b"files.json", 1)])
        self.directory(16, 2, 526, [(17, b"payloads-v1", 2)])
        self.directory(17, 16, 527, [(18, b"omarchy", 2)])
        self.directory(18, 17, 528, [(23, b"cmdline", 1), (24, b"initrd", 1)])
        self.file(21, _GUARD, 0o775, b"G" * 13414, (0, 2, 540), (2, 2, 535))
        self.file(22, _CHECKS, 0o644, b"C" * 19910, (0, 5, 545))
        self.file(23, _ARGS, 0o400, b"A" * 201, (0, 1, 551))

    def directory(self, number, parent, block, names):
        buf = self.data
        struct.pack_into("<HHI", buf, _inode(number), 0o40755, 0, _BLOCK)
        struct.pack_into("<HII", buf, _inode(number) + 26, 2, 8, 0x80000)
        _extents(buf, _inode(number) + 40, (0, 1, block))
        pos = block * _BLOCK
        _entry(buf, pos, number, b".", 12, 2)
        _entry(buf, pos + 12, parent, b"..", 12, 2)
        self.names(pos + 24, names)

    def names(self, pos, names):
        end = (pos // _BLOCK + 1) * _BLOCK - 12
        for i, (child, name, kind) in enumerate(names):
            size = max(32, (len(name) + 11) & ~3) if i + 1 < len(names) else end - pos
            _entry(self.data, pos, child, name, size, kind)
            pos += size
        _entry(self.data, end, 0, b"", 12, 0xde)

    def file(self, number, path, mode, content, *ranges):
        buf = self.data
        self.records[path] = contract.record(content)
        struct.pack_into("<HHI", buf, _inode(number), 0o100000 | mode, 0, len(content))
        sectors = sum(count * 8 for _, count, _ in ranges)
        struct.pack_into("<HII", buf, _inode(number) + 26, 1, sectors, 0x80000)
        _extents(buf, _inode(number) + 40, *ranges)
        for start, count, physical in ranges:
            value = content[start * _BLOCK:(start + count) * _BLOCK]
            buf[physical * _BLOCK:physical * _BLOCK + len(value)] = value

    def read_at(self, offset, length):
        assert 0 < length <= 1 << 20 and 0 <= offset <= len(self.data) - length
        self.requests.append((offset, length))
        return bytes(self.data[offset:offset + length])

    def profile(self):
        prefix = bytearray(_BLOCK)
        struct.pack_into("<HH", prefix, 1080, 0xef53, 1)
        struct.pack_into("<I", prefix, 1120, 0x42)
        prefix[1128:1144] = bytes.fromhex(_UUID)
        self.file(28, _PROFILE, 0o600, prefix, (0, 1, 554))
        struct.pack_into("<I", self.data, _inode(28) + 4, 1 << 31)
        self.records[_PROFILE]["bytes"] = 1 << 31
        return prefix

    def check(self):
        rescue_ext4._check_subset(self.read_at, self.records)


class FixedFilesTests(unittest.TestCase):
    def test_all_eleven_paths_at_historical_sizes_with_sparse_payloads(self):
        source = Fixture()
        source.directory(2, 2, 520, [(11, b"usr", 2), (16, b".trona-selector", 2),
                                     (19, b".lineage18", 2)])
        source.directory(17, 16, 527, [(18, b"omarchy", 2), (20, b"lineage", 2)])
        source.directory(18, 17, 528, [(23, b"cmdline", 1), (24, b"initrd", 1), (25, b"Image", 1)])
        source.directory(19, 2, 529, [(26, b"system-test21.img", 1), (27, b"vendor-ab39-connection.img", 1),
                                      (28, b"data-ab36.ext4", 1)])
        source.directory(20, 17, 530, [(29, b"Image-ab25-lcm23-control", 1), (30, b"initrd", 1),
                                       (31, b"cmdline", 1)])

        # Generate independent pins for nested, zero-filled files using at most
        # one MiB of backing data. The reader still hashes all logical bytes.
        logical = (
            (24, _INITRD, 1870820),
            (25, "/.trona-selector/payloads-v1/omarchy/Image", 31158784),
            (26, "/.lineage18/system-test21.img", 3808428032),
            (27, "/.lineage18/vendor-ab39-connection.img", 419430400),
            (29, "/.trona-selector/payloads-v1/lineage/Image-ab25-lcm23-control", 36753408),
            (30, "/.trona-selector/payloads-v1/lineage/initrd", 946318),
            (31, "/.trona-selector/payloads-v1/lineage/cmdline", 160),
        )
        value = hashlib.sha256()
        total = 0
        chunk = bytes(1 << 20)
        for number, path, length in sorted(logical, key=lambda row: row[2]):
            while total < length:
                amount = min(len(chunk), length - total)
                value.update(chunk[:amount])
                total += amount
            mode = 0o600 if path.startswith("/.lineage18/") else 0o400
            source.file(number, path, mode, b"")
            struct.pack_into("<I", source.data, _inode(number) + 4, length)
            source.records[path] = {"bytes": length, "sha256": value.hexdigest()}
        profile = hashlib.sha256(source.profile())
        profile.update(chunk[_BLOCK:])
        for _ in range(2047):
            profile.update(chunk)
        source.records[_PROFILE]["sha256"] = profile.hexdigest()
        self.assertIsNone(rescue_ext4.check_files(source.read_at, source.records, profile_id=_UUID))
        self.assertLess(sum(length for _, length in source.requests), 1 << 20)

    def test_profile_uuid_magic_state_and_journal_are_independent_requirements(self):
        for offset, fmt, value in ((1128, "B", 0), (1080, "H", 0), (1082, "H", 3),
                                   (1120, "I", 0x46), (None, "", 0)):
            source = Fixture()
            source.directory(2, 2, 520, [(19, b".lineage18", 2)])
            source.directory(19, 2, 529, [(28, b"data-ab36.ext4", 1)])
            source.profile()
            if offset is None:
                _extents(source.data, _inode(28) + 40)
            else:
                struct.pack_into("<" + fmt, source.data, 554 * _BLOCK + offset, value)
            with self.subTest(offset=offset), self.assertRaisesRegex(contract.Stop, "profile"):
                rescue_ext4._check_subset(source.read_at, {_PROFILE: source.records[_PROFILE]},
                                          profile_id=_UUID)

    def test_fragmented_guard_and_shared_parents(self):
        source = Fixture()
        source.data[537 * _BLOCK - 1] = 77  # Slack after the last guard byte.
        source.check()
        self.assertIn((535 * _BLOCK, 2 * _BLOCK), source.requests)
        self.assertEqual(source.requests.count((520 * _BLOCK, _BLOCK)), 1)

    def test_public_api_requires_all_eleven_pins_before_io(self):
        source = Fixture()
        self.assertEqual(len(rescue_ext4.FILES), 11)
        records = {name: {"bytes": length, "sha256": "1" * 64}
                   for name, length in rescue_ext4.FILES.items()}
        for table in (source.records, records | {"/extra": records[_GUARD]},
                      records | {_GUARD: {"bytes": 13413, "sha256": "1" * 64}},
                      records | {_GUARD: {"bytes": 13414, "sha256": "bad"}}):
            with self.assertRaises(contract.Stop):
                rescue_ext4.check_files(source.read_at, table)
        self.assertFalse(source.requests)

    def test_streamed_external_leaf_and_zero_holes(self):
        source = Fixture()
        payload = b"X" * (257 * _BLOCK) + bytes(1870820 - 258 * _BLOCK) + b"Y" * _BLOCK
        ranges = ((0, 257, 560), (455, 2, 850))
        source.file(24, _INITRD, 0o400, payload, *ranges)
        _extents(source.data, _inode(24) + 40, (0, 0, 553), depth=1)
        _extents(source.data, 553 * _BLOCK, *ranges, capacity=340)
        source.check()
        self.assertIn((560 * _BLOCK, 1 << 20), source.requests)
        source.data[850 * _BLOCK + 4095] ^= 1
        with self.assertRaises(contract.Stop):
            source.check()

    def test_indexed_directory_reachable_leaf_only(self):
        source = Fixture()
        buf = source.data
        struct.pack_into("<I", buf, _inode(13) + 4, _BLOCK * 2)
        struct.pack_into("<I", buf, _inode(13) + 28, 16)
        struct.pack_into("<I", buf, _inode(13) + 32, 0x81000)
        _extents(buf, _inode(13) + 40, (0, 1, 523), (1, 1, 530))
        pos = 523 * _BLOCK
        _entry(buf, pos + 12, 12, b"..", _BLOCK - 12, 2)
        struct.pack_into("<IBBBBHHI", buf, pos + 24, 0, 1, 8, 0, 0, 507, 1, 1)
        source.names(530 * _BLOCK, [(21, b"trona-update-check", 1)])
        source.check()
        struct.pack_into("<I", buf, pos + 36, 0)
        with self.assertRaises(contract.Stop):
            source.check()

    def test_parent_record_slack_can_hide_a_deleted_name(self):
        source = Fixture()
        pos = 523 * _BLOCK
        # Deleting an earlier entry can extend the preceding '..' record.
        _entry(source.data, pos + 12, 12, b"..", 44, 2)
        source.names(pos + 56, [(21, b"trona-update-check", 1)])
        source.check()
        source.data[pos + 56] = 0
        with self.assertRaises(contract.Stop):
            source.check()

    def test_path_failures_even_when_data_elsewhere_still_matches(self):
        for offset, fmt, value in (
                (521 * _BLOCK + 32, "B", 0), (523 * _BLOCK + 24, "I", 0),
                (523 * _BLOCK + 28, "H", 0), (523 * _BLOCK + 28, "H", 4096),
                (523 * _BLOCK + 31, "B", 7), (523 * _BLOCK + 12, "I", 13),
                (_inode(11), "H", 0o120777), (_inode(21), "H", 0o120775),
                (_inode(21), "H", 0o100755), (_inode(22), "H", 0o100600),
                (_inode(21) + 2, "H", 25), (_inode(21) + 122, "H", 1),
                (_inode(22) + 24, "H", 1), (_inode(21) + 26, "H", 2),
                (_inode(21) + 28, "I", 24), (_inode(21) + 116, "H", 1),
                (_inode(21) + 20, "I", 1), (_inode(21) + 108, "I", 1),
                (_inode(21) + 32, "I", 0), (_inode(21) + 32, "I", 0x10080000),
                (6 * _BLOCK + 2, "B", 0), (5 * _BLOCK + 67, "B", 0),
                (540 * _BLOCK, "B", 5), (545 * _BLOCK + 3, "B", 6)):
            source = Fixture()
            struct.pack_into("<" + fmt, source.data, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(contract.Stop):
                source.check()

    def test_duplicate_names_and_aliased_inode(self):
        for names in ([(21, b"trona-update-check", 1)] * 2,
                      [(22, b"trona-update-check", 1)]):
            source = Fixture()
            source.names(523 * _BLOCK + 24, names)
            with self.assertRaises(contract.Stop):
                source.check()

    def test_invalid_extent_shapes_and_bounds(self):
        for offset, fmt, value in (
                (_BLOCK + 8, "I", 7582714), (_BLOCK + 40, "I", 1),
                (_inode(13) + 4, "I", 1 << 30), (_inode(21) + 40, "H", 0),
                (_inode(21) + 42, "H", 5), (_inode(21) + 46, "H", 9),
                (_inode(21) + 56, "H", 0), (_inode(21) + 56, "H", 0x8002),
                (_inode(21) + 60, "I", 7582714), (_inode(21) + 60, "I", 7),
                (_inode(21) + 64, "I", 1), (_inode(21) + 64, "I", 3),
                (_inode(21) + 72, "I", 540)):
            source = Fixture()
            struct.pack_into("<" + fmt, source.data, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(contract.Stop):
                source.check()

    def test_short_reads_and_extent_cycle(self):
        source = Fixture()
        with self.assertRaises(contract.Stop):
            rescue_ext4._check_subset(lambda p, n: source.read_at(p, n)[:-1], source.records)
        _extents(source.data, _inode(21) + 40, (0, 0, 553), depth=2)
        _extents(source.data, 553 * _BLOCK, (0, 0, 553), depth=1, capacity=340)
        with self.assertRaises(contract.Stop):
            source.check()
