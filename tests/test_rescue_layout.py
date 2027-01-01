"""Synthetic partition tables and superblocks. No disk images or device IDs."""

import struct
import unittest
import zlib

from trona.contract import Stop
from trona.rescue_layout import check_gpt, check_shared


_UUID = "0123456789abcdef" * 2


def _entries():
    names = ("kb dkb keys misc lk tee1 tee2 metadata boot_para nvcfg spmfw sspm_1 "
             "cam_vpu1 cam_vpu2 cam_vpu3 boot recovery linux-root").split()
    sizes = [2048, 2048, 16384, 2048, 2048, 10240, 10240, 65536, 2048,
             16384, 2048, 2048, 30720, 65536, 30720, 65536, 83904, 60661727]
    table = bytearray(16384)
    start = 64
    for i, (name, count) in enumerate(zip(names, sizes)):
        kind = ("af3dc60f838472478e793d69d8477de4" if i == 17
                else "a2a0d0ebe5b9334487c068b6b72699c7")
        struct.pack_into("<16s16sQQQ72s", table, 128 * i, bytes.fromhex(kind),
                         bytes([i + 1]) * 16, start, start + count - 1, 0,
                         name.encode("utf-16-le"))
        start += count
    return table


def _sign_header(data, offset):
    struct.pack_into("<I", data, offset + 16, 0)
    struct.pack_into("<I", data, offset + 16, zlib.crc32(data[offset:offset + 92]))


def regions(table=None, disk=bytes(16)):
    """Make a synthetic KFTRWI table with two valid CRCs per copy."""
    mbr = bytearray(512)
    mbr[450] = 0xee
    struct.pack_into("<II", mbr, 454, 1, 61071359)
    mbr[510:] = b"\x55\xaa"
    if table is None:
        table = _entries()

    def header(here, other, entries):
        blob = bytearray(512)
        struct.pack_into("<8sIIIIQQQQ16sQIII", blob, 0, b"EFI PART", 65536, 92, 0, 0,
                         here, other, 64, 61071326, disk, entries, 128, 128, zlib.crc32(table))
        _sign_header(blob, 0)
        return blob

    return (bytes(mbr + header(1, 61071359, 2) + table),
            bytes(table + header(61071359, 1, 61071327)))


def _seal(prefix):
    # Reflected Castagnoli CRC with the ext4 seed and no final complement.
    crc = 0xffffffff
    for byte in prefix[1024:2044]:
        for bit in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if (crc ^ (byte >> bit)) & 1 else 0)
    struct.pack_into("<I", prefix, 2044, crc)
    return bytes(prefix)


def shared_prefix(uuid=_UUID):
    buf = bytearray(4096)
    struct.pack_into("<11I", buf, 1024, 1900544, 7582715, 80000, 2210000, 1700000,
                     0, 2, 2, 32768, 32768, 8192)
    struct.pack_into("<HH", buf, 1024 + 56, 0xef53, 1)
    struct.pack_into("<I", buf, 1024 + 76, 1)
    struct.pack_into("<HHIII", buf, 1024 + 88, 256, 0, 0x3c, 0x2c2, 0x46b)
    buf[1128:1144] = bytes.fromhex(uuid)
    struct.pack_into("<16s", buf, 1024 + 120, b"linux-root")
    struct.pack_into("<I", buf, 1024 + 224, 8)
    struct.pack_into("<H", buf, 1024 + 254, 64)
    buf[1024 + 373] = 1
    return _seal(buf)


class TableTests(unittest.TestCase):
    def test_exact_paired_regions(self):
        # Some researched headers use a nil disk GUID. It cannot establish unit identity.
        for disk in (bytes(16), b"D" * 16):
            self.assertIsNone(check_gpt(*regions(disk=disk)))

    def test_region_sizes_and_types(self):
        a, b = regions()
        for pair in ((a[:-1], b), (a, b[:-1]), (a + b"x", b), (a, b + b"x"),
                     (b, a), (None, b), (a, bytearray(b))):
            with self.assertRaises(Stop):
                check_gpt(*pair)

    def test_protective_mbr(self):
        a, b = regions()
        for offset in (0, 446, 450, 454, 458, 466, 510, 511):
            bad = bytearray(a)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(Stop):
                check_gpt(bytes(bad), b)

    def test_bad_crcs_in_either_region(self):
        for side, base in ((0, 512), (1, 16384)):
            for offset in (base + 16, base + 88, 1024 if side == 0 else 0):
                pair = list(regions())
                data = bytearray(pair[side])
                data[offset] ^= 1
                if offset == base + 88:
                    _sign_header(data, base)
                pair[side] = bytes(data)
                with self.subTest(side=side, offset=offset), self.assertRaises(Stop):
                    check_gpt(*pair)

    def test_recomputed_crc_cannot_hide_unsupported_headers(self):
        for side, base in ((0, 512), (1, 16384)):
            for offset in (0, 8, 12, 20, 24, 32, 40, 48, 72, 80, 84, 92, 511):
                pair = list(regions())
                data = bytearray(pair[side])
                data[base + offset] ^= 1
                _sign_header(data, base)
                pair[side] = bytes(data)
                with self.subTest(side=side, offset=offset), self.assertRaises(Stop):
                    check_gpt(*pair)

    def test_individually_valid_but_mismatched_copies(self):
        a, _ = regions()
        table = _entries()
        table[16:32] = b"R" * 16
        for _, b in (regions(table), regions(disk=b"D" * 16)):
            with self.assertRaises(Stop):
                check_gpt(a, b)

    def test_recomputed_crcs_cannot_hide_wrong_partitions(self):
        for index, field, value in (
                (0, 16, bytes(16)), (17, 16, b"\x01" * 16), (15, 0, bytes(16)),
                (1, 32, struct.pack("<Q", 2111)), (14, 40, struct.pack("<Q", 260160)),
                (15, 32, struct.pack("<Q", 260161)), (16, 40, struct.pack("<Q", 325696)),
                (17, 40, struct.pack("<Q", 61071327)), (16, 48, b"\x01"),
                (17, 56, b"\xff\xff"), (15, 127, b"x"), (18, 0, b"x"), (127, 56, b"x")):
            table = _entries()
            start = index * 128 + field
            table[start:start + len(value)] = value
            with self.subTest(entry=index + 1, field=field), self.assertRaises(Stop):
                check_gpt(*regions(table))


class SuperblockTests(unittest.TestCase):
    def test_prefix_and_uuid(self):
        prefix = shared_prefix()
        self.assertIsNone(check_shared(prefix, _UUID))
        for bad in (prefix[:-1], prefix + b"x", bytes(4096), None, bytearray(prefix)):
            with self.assertRaises(Stop):
                check_shared(bad, _UUID)
        for bad in (None, 42, "a" * 32, _UUID.upper(), _UUID + "\n", _UUID[:-1]):
            with self.assertRaises(Stop):
                check_shared(prefix, bad)
        with self.assertRaises(Stop):
            check_shared(shared_prefix("0" * 32), "0" * 32)

    def test_bad_checksum_or_unexpected_feature(self):
        for offset in (44, 1020):
            bad = bytearray(shared_prefix())
            bad[1024 + offset] ^= 1
            with self.assertRaises(Stop):
                check_shared(bytes(bad), _UUID)
        for offset, value in ((56, 0xef52), (76, 0), (88, 128), (90, 1), (92, 0),
                              (96, 0), (100, 0), (224, 0), (228, 1), (254, 32), (373, 0)):
            self.assert_invalid(offset, value)

    def test_dirty_despite_valid_checksum(self):
        for offset, value in ((58, 0), (58, 3), (58, 5), (96, 0x2c6), (232, 9), (404, 1)):
            self.assert_invalid(offset, value)

    def test_high_words_and_geometry(self):
        for offset, value in ((0, 0), (4, 7582714), (4, 7582716), (8, 7582716),
                              (12, 7582716), (16, 1900545), (20, 1), (24, 0xffffffff),
                              (28, 1), (32, 0), (36, 0), (40, 1), (336, 1), (340, 1), (344, 1)):
            self.assert_invalid(offset, value)

    def assert_invalid(self, offset, value):
        bad = bytearray(shared_prefix())
        fmt = "B" if offset == 373 else "H" if offset in (56, 58, 88, 90, 254) else "I"
        struct.pack_into("<" + fmt, bad, 1024 + offset, value)
        with self.subTest(offset=offset, value=value), self.assertRaises(Stop):
            check_shared(_seal(bad), _UUID)
