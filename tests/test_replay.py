"""Synthetic, inert data for testing the two nested archives and check files."""

import gzip
import hashlib
import json
import lzma
import struct
import unittest

from trona import replay


def pin(data):
    return hashlib.sha256(data).hexdigest().encode()


def archive(entries):
    raw = bytearray()
    for index, (name, data) in enumerate(entries + [(b"TRAILER!!!", b"")]):
        mode = 0 if name == b"TRAILER!!!" else 0o100755
        fields = (index, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0)
        raw += b"070701" + (b"%08X" * 13 % fields) + name + b"\0"
        raw += bytes(-len(raw) % 4) + data + bytes(-len(data) % 4)
    return bytes(raw) + bytes(-len(raw) % 512)


def envelope(outer):
    kernel = b"inert kernel placeholder"
    xz = lzma.compress(outer, check=lzma.CHECK_CRC32)
    header = bytearray(2048)
    struct.pack_into("<8s10I", header, 0, b"ANDROID!", len(kernel), 1, len(xz), 2,
                     0, 0, 3, 2048, 1, 0)
    struct.pack_into("<I", header, 1644, 1648)
    fields = [part + struct.pack("<I", len(part)) for part in (kernel, xz, b"", b"")]
    header[576:596] = hashlib.sha1(b"".join(fields), usedforsecurity=False).digest()
    return (bytes(header) + kernel.ljust(2048, b"\0") + xz).ljust(32 << 20, b"\0")


def inputs():
    system, vendor, recovery = map(pin, (b"example system", b"example vendor", b"recovery"))
    template = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x02\0\xb7\0"
    template += b"\0".join([b"", b"TR21XXXXXXXX", system, vendor, b"system-test21.img",
                           b"vendor-ab39-connection.img", b"data-ab36.ext4", b""])
    old_token = b"11111111"
    inner = archive([(b"init", template.replace(b"XXXXXXXX", old_token)),
                     (b"token", old_token), (b"keep", b"unchanged")])
    zipped = gzip.compress(inner, mtime=0)
    # Set a different producer byte so this check works across platforms.
    ram = (zipped[:9] + b"\xff" + zipped[10:]).ljust(1024, b"\0")
    old_tree = struct.pack(">II", 0xD00DFEED, 64) + bytes(56)
    tree = struct.pack(">II", 0xD00DFEED, 80) + bytes(72)
    effective = b"prefix".ljust(4096, b"\0") + ram.ljust(4096, b"\0") + old_tree + bytes(128)
    init = b"\n".join([
        b"AB41 TRONA-PRIOR-41 TR21" + old_token + b" TRONA-SELECTOR token=" + old_token,
        b"AB33_DTB_BYTES=64", b"AB33_DTB_SHA=" + pin(old_tree),
        b"AB33_EMBEDDED_INITRD_BYTES=1024", b"AB33_EMBEDDED_INITRD_SHA=" + pin(ram),
        b"LINEAGE_IMAGE_BYTES=" + str(len(effective)).encode(),
        b"LINEAGE_EFFECTIVE_IMAGE_SHA=" + pin(effective),
        b"/bin/ab41-lineage.cpio.gz",
        b"dd if=/payload/android.cpio.gz of=/payload/Image bs=4096 seek=1 conv=notrunc",
        b"dd if=/bin/ab33-prepared.dtb of=/payload/Image bs=4096 seek=2 conv=notrunc", b"",
    ])
    boot = envelope(archive([(b"init", init), (b"token", old_token),
                             (b"bin/ab33-prepared.dtb", old_tree),
                             (b"bin/ab41-lineage.cpio.gz", ram)]))
    guard = b"EXPECTED={BOOT:'%s',RECOVERY:'%s'}\n" % (pin(boot), recovery)
    checks = json.dumps({"usr/local/sbin/trona-update-check": {"sha256": pin(guard).decode()}}).encode()
    return dict(boot=boot, guard=guard, checks=checks, verifier=template, effective=effective,
                token=b"22222222", system_pin=system, vendor_pin=vendor, recovery_pin=recovery,
                dtb=tree, prior_tree=old_tree)


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parts = inputs()

    def test_rebuild_preserves_inputs_and_rebinds_every_layer(self):
        original = self.parts.copy()
        result = replay.rebuild(self.parts)
        self.assertEqual(self.parts, original)
        self.assertEqual(set(result), {"boot", "guard", "checks"})
        boot = result["boot"]
        self.assertEqual(len(boot), len(original["boot"]))
        size = struct.unpack_from("<I", boot, 16)[0]
        outer = lzma.decompress(boot[4096:4096+size])
        self.assertEqual(boot, envelope(outer))
        self.assertIn(b"AB42 TRONA-PRIOR-42 TR2122222222", outer)
        self.assertIn(b"AB33_DTB_BYTES=80\n", outer)
        self.assertNotIn(b"ab41-lineage", outer)
        self.assertIn(b"bin/ab42-lineage.cpio.gz", outer)
        start = outer.index(b"\x1f\x8b")
        ram = outer[start:start+1024]
        self.assertEqual(ram[9], 255)
        self.assertEqual(gzip.decompress(ram), archive([
            (b"init", original["verifier"].replace(b"XXXXXXXX", b"22222222")),
            (b"token", b"22222222"), (b"keep", b"unchanged")]))
        effective = bytearray(original["effective"])
        effective[4096:5120] = ram
        effective[8192:8272] = original["dtb"]
        for item in (effective, ram, original["dtb"]):
            self.assertIn(pin(item), outer)
        self.assertEqual(result["guard"], original["guard"].replace(pin(original["boot"]), pin(boot)))
        self.assertEqual(result["checks"], original["checks"].replace(
            pin(original["guard"]), pin(result["guard"])))

    def test_bad_evidence(self):
        for key, value in [
            ("system_pin", pin(b"wrong")), ("vendor_pin", pin(b"wrong")),
            ("recovery_pin", pin(b"wrong")), ("token", b"11111111"), ("token", b"invalid!"),
            ("guard", self.parts["guard"] * 2), ("checks", b"{}"),
            ("verifier", self.parts["verifier"] + b"extra"),
            ("effective", b"x" + self.parts["effective"][1:]),
            ("dtb", struct.pack(">II", 0xD00DFEED, 264) + bytes(256)),
            ("prior_tree", b"wrong"), ("boot", self.parts["boot"][:-1]),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay.rebuild({**self.parts, key: value})
        with self.assertRaises(ValueError):
            replay.rebuild({})

    def test_bad_checks(self):
        body = self.parts["checks"]
        guard = self.parts["guard"]
        for records in [body[:-1] + b"," + body[1:], body[:-1] + b',"other":NaN}',
                        b"[" * 1500 + b"]" * 1500]:
            with self.assertRaises(ValueError):
                replay._check_pair(self.parts["boot"], guard, records, self.parts["recovery_pin"])

    def test_wrong_boot_id_and_padding(self):
        bad = bytearray(self.parts["boot"])
        for offset in (40, 576, 1644, 2048, 4095, -1):
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                replay._split_boot(bad)
            bad[offset] ^= 1

    def test_bad_archives(self):
        valid = archive([(b"init", b"sample")])
        for raw in [valid[:-1], valid[:-1] + b"x", valid.replace(b"070701", b"070702"),
                    archive([(b"token", b""), (b"token", b"")]),
                    archive([(b"../outside", b"test")]), valid[:54] + b"FFFFFFFF" + valid[62:]]:
            with self.assertRaises(ValueError):
                replay._members(raw)

    def test_reject_links_even_for_inherited_members(self):
        raw = archive([(b"keep", b"sample")])
        for linked in (raw[:14] + b"0000A1FF" + raw[22:], raw[:38] + b"00000002" + raw[46:]):
            with self.assertRaises(ValueError):
                replay._members(linked)

    def test_require_crc32(self):
        with self.assertRaises(ValueError):
            replay._unxz(lzma.compress(b"test", check=lzma.CHECK_NONE))

    def test_single_stream_limit(self):
        raw = b"a" * 1024
        xz = lzma.compress(raw, check=lzma.CHECK_CRC32)
        for body, unpack in [(gzip.compress(raw), replay._gunzip), (xz, replay._unxz)]:
            self.assertEqual(unpack(body, limit=1024), raw)
            for encoded in [body[:-8], body + body, body + b"x"]:
                with self.assertRaises(ValueError):
                    unpack(encoded)
            with self.assertRaises(ValueError):
                unpack(body, limit=1023)
