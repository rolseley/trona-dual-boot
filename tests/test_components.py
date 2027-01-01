"""Reassemble inert components without supplying either complete boot image."""

import unittest
import zlib

from trona import components, replay

if __package__:
    from .test_replay import archive, envelope, inputs, pin
else:
    from test_replay import archive, envelope, inputs, pin


def fixture():
    parts = inputs()
    _, compressed = replay._split_boot(parts["boot"])
    outer = replay._members(replay._unxz(compressed))
    old_ram = outer[b"bin/ab41-lineage.cpio.gz"][1]
    inner = replay._members(replay._gunzip(old_ram))
    keep = [(name, data) for name, (_, data) in inner.items() if name != b"TRAILER!!!"]
    raw = archive(keep + [(b"init.orig", b"unmodified init")])
    encoder = zlib.compressobj(9, zlib.DEFLATED, 31, 9)
    encoded = encoder.compress(raw) + encoder.flush()
    ram = (encoded[:9] + b"\xff" + encoded[10:]).ljust(len(old_ram), b"\0")
    module = b"keypad module"
    parts["menu"] = b"menu"
    effective = parts["effective"].replace(old_ram, ram)
    script = outer[b"init"][1].replace(pin(old_ram), pin(ram))
    script = script.replace(pin(parts["effective"]), pin(effective))
    script += b"KEYPAD_MODULE_BYTES=%d\nKEYPAD_MODULE_SHA=%s\n" % (len(module), pin(module))
    boot = envelope(archive([
        (b"init", script), (b"token", outer[b"token"][1]),
        (b"bin/ab33-prepared.dtb", parts["prior_tree"]),
        (b"bin/ab41-lineage.cpio.gz", ram), (b"bin/selector-menu", parts["menu"]),
        (b"bin/mt6779-keypad.ko", module), (b"bin/keep", b"unchanged"),
    ]))
    guard = parts["guard"].replace(pin(parts["boot"]), pin(boot))
    checks = parts["checks"].replace(pin(parts["guard"]), pin(guard))
    parts.update(boot=boot, effective=effective, guard=guard, checks=checks)
    return parts


class ComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parts = fixture()
        cls.expected = replay.rebuild(cls.parts)
        cls.source = cls.parts.pop("boot")
        cls.pieces = components.decompose(cls.source)
        cls.old_pin = pin(cls.source)
        cls.new_pin = pin(cls.expected["boot"])

    def test_components_are_separate(self):
        self.assertEqual(self.pieces.keys(), components.COMPONENT_LIMITS.keys())
        self.assertEqual(self.pieces["original_init"], b"unmodified init")
        self.assertEqual(self.pieces["module"], b"keypad module")
        self.assertEqual(self.pieces["menu"], b"menu")
        self.assertEqual(self.pieces["gzip_os"], b"\xff")
        for role, files in [
            ("outer", (b"init", b"bin/mt6779-keypad.ko", b"bin/selector-menu",
                       b"bin/ab41-lineage.cpio.gz")),
            ("inner", (b"init", b"init.orig")),
        ]:
            inventory = replay._members(self.pieces[role])
            for name in files:
                self.assertEqual(inventory[name][1], b"")
        self.assertNotIn("boot", self.parts)
        self.assertNotIn("boot", self.pieces)

    def test_independent_assembly(self):
        snapshot = self.pieces.copy()
        self.assertEqual(components.baseline(self.pieces, self.parts), self.source)
        candidate = components.assemble(self.pieces, self.parts)
        self.assertEqual(candidate, self.expected["boot"])
        self.assertEqual(components.bind(self.parts, self.old_pin, candidate, self.new_pin),
                         self.expected)
        self.assertEqual(self.pieces, snapshot)

    def test_require_empty_slots_and_no_boot_input(self):
        _, payload = replay._split_boot(self.source)
        populated = replay._unxz(payload)
        for pieces, parts in [
            ({**self.pieces, "boot": self.source}, self.parts),
            (self.pieces, {**self.parts, "boot": self.source}),
            ({**self.pieces, "outer": populated}, self.parts),
            ({**self.pieces, "header": self.source[:2048]}, self.parts),
        ]:
            with self.assertRaises(ValueError):
                components.assemble(pieces, parts)

    def test_baseline_must_match_previous_guard(self):
        with self.assertRaises(ValueError):
            components.baseline({**self.pieces, "kernel": b"altered"}, self.parts)

    def test_assembly_requires_matching_components(self):
        for role, data in [("module", b"other"), ("menu", b"other"), ("header", b"bad"),
                           ("kernel", b""), ("gzip_os", b"\x00"), ("original_init", b"wrong"),
                           ("outer", b"bad"), ("inner", b"bad"), ("selector", b"incomplete")]:
            with self.subTest(role=role), self.assertRaises(ValueError):
                components.assemble({**self.pieces, role: data}, self.parts)
        for role, data in [("verifier", b"wrong"), ("system_pin", pin(b"wrong")),
                           ("prior_tree", b"other"), ("token", b"11111111")]:
            with self.subTest(role=role), self.assertRaises(ValueError):
                components.assemble(self.pieces, {**self.parts, role: data})

    def test_reject_stale_or_corrupt_bindings(self):
        for old, new in [(self.old_pin, self.old_pin), (pin(b"wrong"), self.new_pin),
                         (self.old_pin, pin(b"wrong"))]:
            with self.assertRaises(ValueError):
                components.bind(self.parts, old, self.expected["boot"], new)
        for role, data in [("recovery_pin", pin(b"wrong")), ("checks", b"{}"), ("guard", b"other")]:
            with self.subTest(role=role), self.assertRaises(ValueError):
                components.bind({**self.parts, role: data}, self.old_pin,
                                self.expected["boot"], self.new_pin)
