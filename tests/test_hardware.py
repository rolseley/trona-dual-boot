"""Synthetic, inert byte fixtures for the AB42 reader. No captured device data."""

import gzip
import hashlib
import json
import lzma
import struct
import unittest

from trona import hardware


def cells(*values):
    return struct.pack(f">{len(values)}I", *values)


TABLE = {
    "plat_dbg_info,max": cells(3),
    "plat_dbg_info,key": cells(7, 0xE31C, 0),
    "plat_dbg_info,size": cells(16, 8, 0),
    "plat_dbg_info,base": cells(4096, 4128, 0),
}
ORIGINAL = {"non_secure_sram": struct.pack("<II", 4096, 128), **TABLE}


def tree(chosen, serial=b"synthetic", extra=b""):
    body = bytearray()
    strings = bytearray()

    def field(name, value):
        body.extend(cells(3, len(value), len(strings)) + value + bytes(-len(value) % 4))
        strings.extend(name.encode() + b"\0")

    def node(name):
        body.extend(cells(1) + name + bytes(4 - len(name) % 4))

    node(b"")
    field("compatible", b"fixture\0")
    field("extra", extra)
    node(b"idme")
    node(b"serial")
    field("value", serial)
    body.extend(cells(2))
    node(b"board_id")
    field("value", b"test")
    body.extend(cells(2, 2))
    node(b"chosen")
    field("atag,devinfo", b"unit")
    field("atag,videolfb-lcmname", b"display")
    for key, value in chosen.items():
        field(key, value)
    body.extend(cells(2, 2, 9))
    reserve = struct.pack(">QQ", 16, 32) + bytes(16)
    start = 40 + len(reserve)
    end = start + len(body)
    return (cells(0xD00DFEED, end + len(strings), start, end, 40, 17, 16, 0,
                  len(strings), len(body)) + reserve + body + strings)


class TableTests(unittest.TestCase):
    def test_exact_delta(self):
        result = hardware.prepare_tree(tree({}), tree(ORIGINAL))
        self.assertEqual(result, tree(TABLE))
        with self.assertRaises(ValueError):
            hardware.prepare_tree(result, tree(ORIGINAL))

    def test_mixed_unit_and_missing_evidence(self):
        for original in (tree(ORIGINAL, b"other"), tree(ORIGINAL, b""), tree(TABLE),
                         tree(ORIGINAL).replace(b"display", b"unknown")):
            with self.assertRaises(ValueError):
                hardware.prepare_tree(tree({}), original)

    def test_malformed_trees(self):
        valid = tree(ORIGINAL)
        for broken in (valid[:20], valid[:-1], valid + b"\x01", valid.replace(cells(9), cells(5)),
                       valid[:40] + b"!" * 32 + valid[72:], valid[:12] + cells(0) + valid[16:],
                       valid.replace(b"plat_dbg_info,key", b"plat_dbg_info,max")):
            with self.assertRaises(ValueError):
                hardware.prepare_tree(tree({}), broken)

    def test_ranges(self):
        for key, value in (
            ("max", cells(2)), ("key", cells(1, 2, 0)), ("key", cells(1, 0xE31C, 9)),
            ("base", cells(4096, 4104, 0)), ("base", cells(4097, 4128, 0)),
            ("base", cells(4096, 4224, 0)), ("size", cells(16, 4, 0)),
            ("size", cells(0, 8, 0)), ("size", cells(16, 8)),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                hardware.prepare_tree(tree({}), tree({**ORIGINAL, "plat_dbg_info," + key: value}))

    def test_overflow(self):
        # A valid baseline tree fits, only its proposed replacement spills over.
        prior = tree({}, extra=bytes(212992 - len(tree({})) - 4))
        self.assertLessEqual(len(prior), 212992)
        with self.assertRaisesRegex(ValueError, "slot"):
            hardware.prepare_tree(prior, tree(ORIGINAL))


def entry(name, data=b""):
    fields = [1, 0o100755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0]
    head = b"070701" + b"".join(b"%08X" % n for n in fields) + name + b"\0"
    return head + bytes(-len(head) % 4) + data + bytes(-len(data) % 4)


def pad(data):
    return data + bytes(-len(data) % 512)


class ArchiveTests(unittest.TestCase):
    def test_padded_boot(self):
        xz = lzma.compress(pad(entry(b"init", b"fixture") + entry(b"TRAILER!!!")),
                           check=lzma.CHECK_CRC32)
        kernel = b"fixture"
        image = bytearray(32 << 20)
        image[:8] = b"ANDROID!"
        struct.pack_into("<9I", image, 8, len(kernel), 0, len(xz), 0, 0, 0, 0, 2048, 1)
        struct.pack_into("<I", image, 1644, 1648)
        image[2048:2048 + len(kernel)] = kernel
        image[4096:4096 + len(xz)] = xz
        digest = hashlib.sha1(usedforsecurity=False)
        for data in (kernel, xz, b"", b""):
            digest.update(data + struct.pack("<I", len(data)))
        image[576:596] = digest.digest()
        self.assertEqual(hardware._boot(bytes(image))[1]["init"][1], b"fixture")
        for index in (36, 576, 2048, 4095, -1):
            image[index] ^= 1
            with self.subTest(offset=index), self.assertRaises(ValueError):
                hardware._boot(bytes(image))
            image[index] ^= 1

    def test_two_formats(self):
        archive = pad(entry(b"init", b"fixture") + entry(b"TRAILER!!!"))
        gz = gzip.compress(archive) + bytes(16)
        xz = lzma.compress(archive, check=lzma.CHECK_CRC32)
        self.assertEqual(hardware._ramdisk(gz, inner=True)["init"][1], b"fixture")
        self.assertEqual(hardware._ramdisk(xz, inner=False)["init"][1], b"fixture")
        for inner, data in ((True, gz + b"!"), (True, gz + gz), (False, xz[:-1]),
                            (False, xz + xz), (True, gz[:8]), (False, b"")):
            with self.assertRaises(ValueError):
                hardware._ramdisk(data, inner=inner)

    def test_bad_entries(self):
        end = entry(b"TRAILER!!!")
        link = entry(b"init", b"elsewhere")
        for bad in (entry(b"/init"), entry(b"../init"), entry(b"a\0b"), entry(b""),
                    link[:14] + b"0000A1FF" + link[22:],
                    entry(b"a") * 2, entry(b"init", b"abc")[:-4], end + b"!"):
            with self.assertRaises(ValueError):
                hardware._ramdisk(gzip.compress(pad(bad + end)), inner=True)

    def test_exact_delta(self):
        baseline = {"token": (b"", b"old"), "init": (b"", b"old"),
                    "bin/selector-menu": (b"", b"menu"), "bin/ab33-prepared.dtb": (b"", b"A"),
                    "bin/ab41-lineage.cpio.gz": (b"", b"first")}
        updated = {"token": (b"", b"new"), "init": (b"", b"new"),
                   "bin/selector-menu": (b"", b"menu"), "bin/ab33-prepared.dtb": (b"", b"B"),
                   "bin/ab42-lineage.cpio.gz": (b"", b"other")}
        hardware._compare_entries(baseline, updated, outer=True)
        for name, item in (("bin/selector-menu", (b"", b"Menu")), ("token", (b"mode", b"new")),
                           ("extra", (b"", b"")), ("init", (b"", b"old"))):
            with self.assertRaises(ValueError):
                hardware._compare_entries(baseline, {**updated, name: item}, outer=True)

    def test_verifier_roles(self):
        system, vendor = b"1" * 64, b"2" * 64
        elf = b"\0".join((b"\x7fELF", b"TR21XXXXXXXX", system, vendor, b"system-test21.img",
                          b"vendor-ab39-connection.img", b"data-ab36.ext4", b""))
        hardware._check_verifier(elf, system, vendor)
        with self.assertRaises(ValueError):
            hardware._check_verifier(elf, vendor, system)
        for bad in (elf + vendor + b"\0", elf.replace(b"-ab39", b"-ab38"),
                    elf.replace(b"TR21", b"TR22"), elf.replace(b"ab36", b"ab37")):
            with self.assertRaises(ValueError):
                hardware._check_verifier(bad, system, vendor)

    def test_guard_pins(self):
        boot = b"a" * 64
        recovery = b"b" * 64
        guard = b"EXPECTED={BOOT:'%s',RECOVERY:'%s'}\n" % (boot, recovery)
        key = "usr/local/sbin/trona-update-check"
        checks = json.dumps({key: {"sha256": hashlib.sha256(guard).hexdigest()}}).encode()
        hardware._check_pair(guard, checks, boot, recovery)
        for script, manifest, p16, p17 in (
            (guard, checks, boot, boot), (guard, checks, recovery, recovery),
            (guard + b"\n", checks, boot, recovery), (guard, b"{}", boot, recovery),
            (guard, checks[:-1] + b"," + checks[1:], boot, recovery),
        ):
            with self.assertRaises(ValueError):
                hardware._check_pair(script, manifest, p16, p17)

    def test_effective_reconstruction(self):
        base = bytes(36_753_408)
        reference = bytearray(base)
        reference[76:80] = b"left"
        reference[116:120] = b"rght"
        outer = {"bin/ab33-initrd-start.insn": (b"", b"left"),
                 "bin/ab33-initrd-end.insn": (b"", b"rght")}
        commands = (
            b"dd if=/bin/ab33-initrd-start.insn of=/payload/Image bs=1 seek=76 conv=notrunc ",
            b"dd if=/bin/ab33-initrd-end.insn of=/payload/Image bs=1 seek=116 conv=notrunc ",
            b"dd if=/payload/android.cpio.gz of=/payload/Image bs=4096 seek=8689 conv=notrunc ",
            b"dd if=/bin/ab33-prepared.dtb of=/payload/Image bs=4096 seek=8921 conv=notrunc ",
        )
        script = b"\n".join(line + b'2>/dev/null || fail AB33-%s-PATCH "$target" || return 1' % name
                            for line, name in zip(commands, (b"START", b"END", b"INITRD", b"DTB")))
        parts = {"lineage_image": base, "effective": bytes(reference)}
        ram = b"a" * 946318
        dt = b"tree"
        reference[35590144:35590144 + len(ram)] = ram
        reference[36540416:36540416 + len(dt)] = dt
        expected = hashlib.sha256(reference).hexdigest().encode()
        self.assertEqual(hardware._effective(parts, outer, ram, dt, script), expected)
        with self.assertRaises(ValueError):
            hardware._effective(parts, outer, ram, dt, script.replace(b"8689", b"8688"))
        with self.assertRaises(ValueError):
            hardware._effective(parts, outer, ram, dt, script + b"\n" + script)
        for line in commands:
            with self.subTest(line=line), self.assertRaises(ValueError):
                hardware._effective(parts, outer, ram, dt, script.replace(line, line + b"count=0 "))
        with self.assertRaises(ValueError):
            hardware._effective(parts, outer, ram, dt, script.replace(b"return 1", b"return 0", 1))
        reference[1024] = 1
        with self.assertRaisesRegex(ValueError, "wrapper mismatch"):
            hardware._effective(dict(parts, effective=bytes(reference)), outer, ram, dt, script)


class ConsumerTests(unittest.TestCase):
    @staticmethod
    def example_inputs():
        parts = dict(filesystem=b"12" * 16, profile_id=b"34" * 16, menu=b"menu")
        verifier = bytes([0x12]) * 16 + bytes(48) + bytes([0x34]) * 16
        args = b" systemd.mask=serial-getty@ttyGS0.service"
        script = (b'P18_UUID_HEX=' + parts["filesystem"] + b'\n'
                  b'[ "$p18_uuid" = "$P18_UUID_HEX" ] || fail P18-UUID\n'
                  b'[ "$state_uuid" = ' + parts["profile_id"] + b' ] || fail DATA-UUID\n'
                  b'args="$args' + args + b'"\n'
                  b'[ "${#args}" = %d ] || fail length\n' % (len(args) + len(b"omarchy_cmdline")))
        for os in ("omarchy", "lineage"):
            for kind in ("image", "cmdline", "initrd"):
                name = os + "_" + kind
                label = name.upper().encode()
                data = name.encode() + b"\n"
                parts[name] = data
                checksum = label + (b"_FILE_SHA" if name == "lineage_cmdline" else b"_SHA")
                script += b"%s_BYTES=%d\n%s=%s\n" % (label, len(data), checksum,
                                                       hashlib.sha256(data).hexdigest().encode())
        script += b"SYSTEM_BYTES=3808428032\nVENDOR_BYTES=419430400\n"
        script += b"LINEAGE_IMAGE_NAME=Image-ab25-lcm23-control\n"
        script += b'if [ "$target" = omarchy ]; then\n'
        continuation = b" \\\n            "
        for os in (b"omarchy", b"lineage"):
            if os == b"lineage":
                script += b'elif [ "$target" = lineage ]; then\n'
                for label, name in ((b"SYSTEM", b"system-test21"), (b"VENDOR", b"vendor-ab39-connection")):
                    script += b"verify_existing_image /mnt/p18/.lineage18/%s.img" % name + continuation
                    script += b'"$%s_BYTES" || fail LINEAGE-%s "$target" || return 1\n' % (label, label)
            label = os.upper()
            args = [b'copy_selected_payload "/mnt/p18$PAYLOAD_ROOT/%s"' % os]
            for role in (b"IMAGE", b"INITRD", b"CMDLINE"):
                name = label + b"_" + role
                digest = name + (b"_FILE_SHA" if name == b"LINEAGE_CMDLINE" else b"_SHA")
                args.append(b'"$%s_BYTES" "$%s"' % (name, digest))
            if os == b"lineage":
                args.append(b'"$LINEAGE_IMAGE_NAME"')
            script += continuation.join(args) + b' || fail %s-PAYLOAD "$target" || return 1\n' % label
        return parts, script, verifier

    def test_external_inputs(self):
        parts, script, verifier = self.example_inputs()
        hardware._file_bindings(parts, script, verifier, b"menu")
        omarchy = b'"$OMARCHY_CMDLINE_BYTES" "$OMARCHY_CMDLINE_SHA"'
        lineage = b'"$LINEAGE_CMDLINE_BYTES" "$LINEAGE_CMDLINE_FILE_SHA"'
        swapped = script.replace(omarchy, b"SWAP").replace(lineage, omarchy).replace(b"SWAP", lineage)
        for label, broken in (
            ("command lines", swapped),
            ("system size", script.replace(b"SYSTEM_BYTES=3808428032", b"SYSTEM_BYTES=1")),
            ("vendor size", script.replace(b"VENDOR_BYTES=419430400", b"VENDOR_BYTES=2")),
            ("system check", script.replace(b'"$SYSTEM_BYTES"', b'"$VENDOR_BYTES"')),
            ("vendor check", script.replace(b"LINEAGE-VENDOR", b"LINEAGE-SYSTEM")),
            ("image name", script.replace(b'"$LINEAGE_IMAGE_NAME"', b'"Image"')),
            ("duplicate name", script + b"LINEAGE_IMAGE_NAME=Image\n"),
            ("wrong path", script.replace(b"$PAYLOAD_ROOT/omarchy", b"$PAYLOAD_ROOT/lineage")),
        ):
            with self.subTest(change=label), self.assertRaises(ValueError):
                hardware._file_bindings(parts, broken, verifier, b"menu")
        for name, value in parts.items():
            with self.subTest(role=name), self.assertRaises(ValueError):
                wrong = {**parts, name: b"0" + value[1:]}
                hardware._file_bindings(wrong, script, verifier, b"menu")
        with self.assertRaises(ValueError):
            hardware._file_bindings(parts, script, verifier[::-1], b"menu")
        with self.assertRaises(ValueError):
            hardware._file_bindings(parts, script.replace(b"OMARCHY_IMAGE_BYTES=", b"JUNK="),
                                    verifier, b"menu")
