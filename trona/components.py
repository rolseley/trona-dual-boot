"""Assemble the historical selector from pinned, separately supplied components.

Only decompose() reads an existing boot image. The two inventories are raw
newc archives with empty slots, ordered metadata and untouched legacy files.
The inactive diagnostic payloads are inherited as opaque data. The active
ramdisks, Android header sizes, image ID and boot padding are built afresh.
"""

import hashlib
import lzma
import re
import struct
import zlib

from . import replay
from .replay import _require


COMPONENT_LIMITS = {
    "header": replay._PAGE,
    "kernel": replay._MAX_USED,
    "outer": replay._MAX_ARCHIVE,
    "selector": 256 << 10,
    "menu": 4 << 20,
    "module": 1 << 20,
    "inner": replay._MAX_ARCHIVE,
    "original_init": 4 << 20,
    "gzip_os": 1,
}

_PAIR_LIMITS = {"guard": 256 << 10, "checks": 1 << 20, "recovery_pin": 64}
_OUTER = {"selector": b"init", "menu": b"bin/selector-menu", "module": b"bin/mt6779-keypad.ko"}
_INNER_SLOTS = (b"init", b"init.orig")
_OUTER_SLOTS = (*_OUTER.values(), replay._OLD_RAM)


def _validate(mapping, limits):
    _require(isinstance(mapping, dict), "expected a mapping of components")
    for name, limit in limits.items():
        value = mapping.get(name)
        _require(isinstance(value, bytes) and 0 < len(value) <= limit, "invalid component " + name)


def _pack_prior(entries, replacements):
    """Keep the original Lineage member name even when its size changes."""
    data = replacements[replay._OLD_RAM]
    header = entries[replay._OLD_RAM][0]
    entries = entries.copy()
    entries[replay._OLD_RAM] = (header[:54] + b"%08X" % len(data) + header[62:], data)
    return replay._pack(entries, {k: v for k, v in replacements.items() if k != replay._OLD_RAM})


def decompose(boot: bytes) -> dict[str, bytes]:
    """Separate an independently verified AB41 image into private migration inputs."""
    _require(isinstance(boot, bytes), "expected a boot image")
    _, xz = replay._split_boot(boot)
    outer = replay._members(replay._unxz(xz))
    packed = replay._regular(outer, replay._OLD_RAM)
    _require(len(packed) <= 4 << 20, "oversized inner ramdisk")
    inner = replay._members(replay._gunzip(packed))
    _require(replay._regular(inner, b"token") == replay._regular(outer, b"token"),
             "inconsistent component tokens")
    _require(replay._regular(inner, b"init"), "missing early verifier")
    header = bytearray(boot[:replay._PAGE])
    kernel_size = struct.unpack_from("<I", header, 8)[0]
    header[8:12] = header[16:20] = bytes(4)
    header[576:608] = bytes(32)
    pieces = {
        "header": bytes(header),
        "kernel": boot[replay._PAGE:replay._PAGE + kernel_size],
        "outer": _pack_prior(outer, dict.fromkeys(_OUTER_SLOTS, b"")),
        "inner": replay._pack(inner, dict.fromkeys(_INNER_SLOTS, b"")),
        "original_init": replay._regular(inner, b"init.orig"),
        "gzip_os": packed[9:10],
    }
    for name, path in _OUTER.items():
        pieces[name] = replay._regular(outer, path)
    _validate(pieces, COMPONENT_LIMITS)
    return pieces


def _setting(script, key):
    prefix = key + b"="
    values = [line[len(prefix):] for line in script.splitlines() if line.startswith(prefix)]
    _require(len(values) == 1, "missing or ambiguous selector setting")
    return values[0]


def _inventory(data, slots):
    entries = replay._members(data)
    for path in slots:
        _require(replay._regular(entries, path) == b"", "component slot already populated")
    return entries


def _ramdisk(inner, pieces, verifier, token, capacity):
    init = replay._substitute(verifier, b"TR21XXXXXXXX", b"TR21" + token)
    raw = replay._pack(inner, {b"init": init, b"init.orig": pieces["original_init"], b"token": token})
    encoder = zlib.compressobj(level=9, wbits=31, memLevel=9)
    packed = encoder.compress(raw) + encoder.flush()
    _require(len(packed) <= capacity, "inner ramdisk exceeds slot")
    return (packed[:9] + pieces["gzip_os"] + packed[10:]).ljust(capacity, b"\0")


def _boot(pieces, raw):
    kernel = pieces["kernel"]
    header = bytearray(pieces["header"])
    _require(len(header) == replay._PAGE and not any(header[8:12] + header[16:20] + header[576:608]),
             "expected a header template without sizes or image ID")
    struct.pack_into("<I", header, 8, len(kernel))
    prefix = header + kernel + bytes(-len(kernel) % replay._PAGE)
    compressed = lzma.compress(raw, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32, preset=6)
    boot = replay._replace_ramdisk(prefix, len(prefix), compressed)
    replay._split_boot(boot)
    return boot


def _assemble(pieces, parts, *, update):
    _validate(pieces, COMPONENT_LIMITS)
    _require(pieces.keys() == COMPONENT_LIMITS.keys(), "unexpected component role")
    _validate(parts, {"verifier": 1 << 20, "system_pin": 64, "vendor_pin": 64})
    _require("boot" not in parts, "component assembly takes no boot image")
    _require(parts.get("menu", pieces["menu"]) == pieces["menu"], "menu mismatch")
    selector = pieces["selector"]
    _require(_setting(selector, b"KEYPAD_MODULE_BYTES") == b"%d" % len(pieces["module"])
             and _setting(selector, b"KEYPAD_MODULE_SHA") == replay._pin(pieces["module"]),
             "keypad module mismatch")
    size = _setting(selector, b"AB33_EMBEDDED_INITRD_BYTES")
    _require(re.fullmatch(rb"[1-9][0-9]{0,6}", size) and int(size) <= 4 << 20,
             "invalid ramdisk capacity")
    outer = _inventory(pieces["outer"], _OUTER_SLOTS)
    inner = _inventory(pieces["inner"], _INNER_SLOTS)
    prior = replay._regular(outer, replay._TREE)
    old_token = replay._regular(outer, b"token")
    _require(replay._NEW_RAM not in outer and parts.get("prior_tree", prior) == prior,
             "inconsistent baseline inventory")
    _require(re.fullmatch(rb"[A-Za-z0-9]{8}", old_token)
             and replay._regular(inner, b"token") == old_token, "inconsistent component tokens")
    verifier = parts["verifier"]
    _require(verifier.startswith(b"\x7fELF\x02\x01") and parts["system_pin"] != parts["vendor_pin"],
             "invalid verifier inputs")
    for role in ("system_pin", "vendor_pin"):
        pin = parts[role]
        _require(re.fullmatch(rb"[0-9a-f]{64}", pin) and verifier.count(b"\0" + pin + b"\0") == 1,
                 "verifier binding mismatch")
    old_ram = _ramdisk(inner, pieces, verifier, old_token, int(size))
    _require(_setting(selector, b"AB33_EMBEDDED_INITRD_SHA") == replay._pin(old_ram),
             "reconstructed baseline ramdisk differs")
    members = {path: pieces[role] for role, path in _OUTER.items()}
    if not update:
        members[replay._OLD_RAM] = old_ram
        return _boot(pieces, _pack_prior(outer, members))

    _validate(parts, {"effective": 64 << 20, "dtb": 1 << 20, "token": 8})
    token = parts["token"]
    _require(re.fullmatch(rb"[A-Za-z0-9]{8}", token) and token != old_token,
             "invalid or unchanged token")
    ram = _ramdisk(inner, pieces, verifier, token, int(size))
    init = replay._selector(selector, parts["effective"], old_ram, ram, prior,
                            parts["dtb"], old_token, token)
    members.update({b"init": init, replay._OLD_RAM: ram, b"token": token, replay._TREE: parts["dtb"]})
    return _boot(pieces, replay._pack(outer, members))


def baseline(pieces: dict[str, bytes], parts: dict[str, bytes]) -> bytes:
    """Reconstruct the previous image in memory and check the prior guard pair."""
    _validate(parts, _PAIR_LIMITS)
    _require(re.fullmatch(rb"[0-9a-f]{64}", parts["recovery_pin"]), "invalid recovery pin")
    boot = _assemble(pieces, parts, update=False)
    replay._check_pair(boot, parts["guard"], parts["checks"], parts["recovery_pin"])
    return boot


def assemble(pieces: dict[str, bytes], parts: dict[str, bytes]) -> bytes:
    """Generate the padded AB42 boot from components without a previous boot input."""
    return _assemble(pieces, parts, update=True)


def bind(parts: dict[str, bytes], old_pin: bytes, candidate: bytes,
         expected_pin: bytes) -> dict[str, bytes]:
    """Verify independently supplied boot digests and update the two checks."""
    _validate(parts, _PAIR_LIMITS)
    pins = (old_pin, expected_pin, parts["recovery_pin"])
    _require(all(isinstance(pin, bytes) and re.fullmatch(rb"[0-9a-f]{64}", pin) for pin in pins)
             and len(set(pins)) == 3, "invalid or repeated boot and recovery pins")
    _require(isinstance(candidate, bytes) and len(candidate) == replay._CAPACITY and
             hashlib.sha256(candidate).hexdigest().encode("ascii") == expected_pin,
             "candidate differs from reference")
    guard = replay._substitute(parts["guard"], old_pin, expected_pin)
    checks = replay._substitute(parts["checks"], replay._pin(parts["guard"]), replay._pin(guard))
    replay._check_pair(candidate, guard, checks, parts["recovery_pin"])
    return {"boot": candidate, "guard": guard, "checks": checks}
