"""Reproduce the AB41 → AB42 component update entirely in memory.

The caller supplies independently pinned bytes, including the validated device
tree, and compares all three results with separate reference digests. Nothing
from either ramdisk or either check file is executed or extracted to disk.
"""

import hashlib
import json
import lzma
import re
import stat
import struct
import zlib


_PAGE = 2048
_CAPACITY = 32 << 20
_MAX_USED = _CAPACITY - (8 << 20)
_MAX_ARCHIVE = 48 << 20
_OLD_RAM = b"bin/ab41-lineage.cpio.gz"
_NEW_RAM = b"bin/ab42-lineage.cpio.gz"
_TREE = b"bin/ab33-prepared.dtb"
_GUARD_KEY = "usr/local/sbin/trona-update-check"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _pin(data):
    return hashlib.sha256(data).hexdigest().encode("ascii")


def _substitute(data, old, new):
    _require(data.count(old) == 1 and new not in data, "ambiguous or missing binding")
    return data.replace(old, new)


def _unique(items):
    values = dict(items)
    _require(len(values) == len(items), "duplicate key in checks")
    return values


def _invalid_constant(_):
    raise ValueError("invalid JSON constant in checks")


def _check_pair(boot, guard, checks, recovery):
    binding = b"EXPECTED={BOOT:'%s',RECOVERY:'%s'}" % (_pin(boot), recovery)
    _require(guard.splitlines().count(binding) == guard.count(b"EXPECTED=") == 1,
             "boot or recovery binding mismatch")
    try:
        records = json.loads(checks.decode("utf-8"), object_pairs_hook=_unique,
                             parse_constant=_invalid_constant)
    except RecursionError as exc:
        raise ValueError("checks nested too deeply") from exc
    _require(isinstance(records, dict) and
             records.get(_GUARD_KEY) == {"sha256": _pin(guard).decode("ascii")},
             "guard checksum mismatch")


def _boot_id(kernel, ramdisk):
    # Required Android v1 compatibility field. SHA-256 pins are checked separately.
    digest = hashlib.sha1(usedforsecurity=False)
    for data in (kernel, ramdisk, b"", b""):
        digest.update(data)
        digest.update(struct.pack("<I", len(data)))
    return digest.digest()


def _split_boot(boot):
    _require(len(boot) == _CAPACITY and boot[:8] == b"ANDROID!", "wrong boot envelope")
    kernel_size, _, size, _, second, address, _, page, version = struct.unpack_from("<9I", boot, 8)
    _require((second, address, page, version) == (0, 0, _PAGE, 1)
             and not any(boot[596:1644]) and struct.unpack_from("<I", boot, 1644)[0] == 1648
             and not any(boot[1648:page]), "unsupported boot header")
    end = page + kernel_size
    start = end + (-end % page)
    _require(kernel_size and size and start + size <= _MAX_USED
             and not any(boot[end:start]) and not any(memoryview(boot)[start + size:]),
             "boot overflow or nonzero padding")
    payload = boot[start:start + size]
    _require(_boot_id(memoryview(boot)[page:end], payload) == boot[576:596],
             "incorrect Android image ID")
    return start, payload


def _replace_ramdisk(boot, start, payload):
    _require(start + len(payload) <= _MAX_USED, "insufficient boot padding")
    kernel_size = struct.unpack_from("<I", boot, 8)[0]
    candidate = bytearray(_CAPACITY)
    candidate[:start] = memoryview(boot)[:start]
    candidate[start:start + len(payload)] = payload
    struct.pack_into("<I", candidate, 16, len(payload))
    candidate[576:596] = _boot_id(memoryview(boot)[_PAGE:_PAGE + kernel_size], payload)
    return bytes(candidate)


def _gunzip(data, limit=_MAX_ARCHIVE):
    try:
        stream = zlib.decompressobj(wbits=31)
        raw = stream.decompress(data, limit + 1)
    except zlib.error as exc:
        raise ValueError("bad gzip ramdisk") from exc
    _require(len(raw) <= limit and stream.eof and not any(stream.unused_data),
             "gzip limit exceeded, truncated stream or invalid padding")
    return raw


def _unxz(data, limit=_MAX_ARCHIVE):
    try:
        stream = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=32 << 20)
        raw = stream.decompress(data, max_length=limit + 1)
    except lzma.LZMAError as exc:
        raise ValueError("bad XZ ramdisk") from exc
    _require(len(raw) <= limit and stream.eof and not stream.unused_data
             and stream.check == lzma.CHECK_CRC32, "invalid or oversized XZ stream")
    return raw


def _members(raw):
    """Read one newc archive. Keep complete original headers and entry order."""
    entries = {}
    pos = 0
    while len(entries) < 4096:
        header = raw[pos:pos + 110]
        _require(re.fullmatch(rb"070701[0-9A-F]{96}00000000", header), "invalid newc header")
        length = int(header[94:102], 16)
        _require(1 < length <= 256, "invalid newc name length")
        stop = pos + 110 + length
        start = stop + (-stop % 4)
        end = start + int(header[54:62], 16)
        next_pos = end + (-end % 4)
        _require(next_pos <= len(raw) and not any(raw[stop - 1:start]) and not any(raw[end:next_pos]),
                 "truncated newc member or bad padding")
        name = raw[pos + 110:stop - 1]
        _require(name.isascii() and name not in entries and b"\0" not in name and b"\\" not in name
                 and not {b"", b".", b".."} & set(name.split(b"/")), "invalid or duplicate member")
        mode = int(header[14:22], 16)
        links = int(header[38:46], 16)
        if name != b"TRAILER!!!":
            # Device records are inert metadata. They are never materialized.
            _require((stat.S_ISREG(mode) and links == 1)
                     or (stat.S_ISDIR(mode) and end == start)
                     or (stat.S_ISCHR(mode) and links == 1 and end == start),
                     "linked or unsupported newc member")
        entries[name] = (header, raw[start:end])
        pos = next_pos
        if name == b"TRAILER!!!":
            _require(end == start and len(raw) == pos + (-pos % 512) and not any(raw[pos:]),
                     "invalid newc trailer")
            return entries
    raise ValueError("too many newc members")


def _regular(entries, name):
    _require(name in entries, "missing ramdisk member")
    header, data = entries[name]
    _require(stat.S_ISREG(int(header[14:22], 16)), "expected a regular file")
    return data


def _pack(entries, updates):
    raw = bytearray()
    for name, (header, payload) in entries.items():
        if name in updates:
            payload = updates[name]
            header = header[:54] + b"%08X" % len(payload) + header[62:]
        # The old and new names occupy the same number of bytes.
        if name == _OLD_RAM and name in updates:
            name = _NEW_RAM
        raw += header + name + b"\0"
        raw += bytes(-len(raw) % 4)
        raw += payload
        raw += bytes(-len(raw) % 4)
    raw += bytes(-len(raw) % 512)
    _require(len(raw) <= _MAX_ARCHIVE, "rebuilt archive too large")
    return bytes(raw)


def _inner(parts, previous, old_token):
    inner = _members(_gunzip(previous))
    _require(_regular(inner, b"token") == old_token, "different inner and outer tokens")
    verifier = parts["verifier"]
    _require(verifier.startswith(b"\x7fELF\x02\x01"), "invalid verifier format")
    for value in (parts["system_pin"], parts["vendor_pin"], b"system-test21.img",
                  b"vendor-ab39-connection.img", b"data-ab36.ext4"):
        _require(verifier.count(b"\0" + value + b"\0") == 1, "wrong verifier binding")
    marker = b"TR21XXXXXXXX"
    _require(_substitute(verifier, marker, b"TR21" + old_token) == _regular(inner, b"init"),
             "verifier differs from baseline")
    updated = _substitute(verifier, marker, b"TR21" + parts["token"])
    raw = _pack(inner, {b"init": updated, b"token": parts["token"]})
    compressor = zlib.compressobj(level=9, wbits=31, memLevel=9)
    encoded = compressor.compress(raw) + compressor.flush()
    _require(len(encoded) <= len(previous), "inner ramdisk exceeds slot")
    # zlib sets the gzip host OS byte from the build platform.
    encoded = encoded[:9] + previous[9:10] + encoded[10:]
    return encoded.ljust(len(previous), b"\0")


def _offset(script, source):
    pattern = (rb"(?m)^[ \t]*dd if=" + re.escape(source)
               + rb" of=/payload/Image bs=([1-9][0-9]{0,8}) seek=([1-9][0-9]{0,8}) conv=notrunc(?: |$)")
    matches = re.findall(pattern, script)
    _require(len(matches) == 1, "ambiguous image offset")
    block, seek = matches[0]
    return int(block) * int(seek)


def _selector(script, reference, old_ram, ram, old_tree, tree, old_token, token):
    # Interpret only the two literal offsets in the pinned selector.
    ram_at = _offset(script, b"/payload/android.cpio.gz")
    tree_at = _offset(script, b"/" + _TREE)
    _require(ram_at + len(ram) <= tree_at and len(old_tree) < len(tree) <= len(reference) - tree_at
             and not any(reference[tree_at + len(old_tree):]), "effective image slots invalid")
    for blob in (tree, old_tree):
        _require(blob.startswith(struct.pack(">II", 0xD00DFEED, len(blob))), "bad device tree size")

    image = bytearray(reference)
    image[ram_at:ram_at + len(old_ram)] = old_ram
    image[tree_at:tree_at + len(old_tree)] = old_tree
    previous = _pin(image)
    image[ram_at:ram_at + len(ram)] = ram
    image[tree_at:tree_at + len(tree)] = tree
    for variable, before, after in (
        (b"LINEAGE_IMAGE_BYTES", b"%d" % len(reference), None),
        (b"AB33_EMBEDDED_INITRD_BYTES", b"%d" % len(ram), None),
        (b"AB33_DTB_BYTES", b"%d" % len(old_tree), b"%d" % len(tree)),
        (b"LINEAGE_EFFECTIVE_IMAGE_SHA", previous, _pin(image)),
        (b"AB33_EMBEDDED_INITRD_SHA", _pin(old_ram), _pin(ram)),
        (b"AB33_DTB_SHA", _pin(old_tree), _pin(tree)),
    ):
        prefix = variable + b"="
        lines = [line for line in script.splitlines() if line.startswith(prefix)]
        _require(lines == [prefix + before], "selector length or checksum mismatch")
        if after is not None:
            script = _substitute(script, prefix + before, prefix + after)
    for old, new in ((b"AB41", b"AB42"), (_OLD_RAM, _NEW_RAM), (b"TRONA-PRIOR-41", b"TRONA-PRIOR-42")):
        _require(old in script and new not in script, "unexpected selector version")
        script = script.replace(old, new)
    for prefix in (b"TR21", b"TRONA-SELECTOR token="):
        script = _substitute(script, prefix + old_token, prefix + token)
    return script


def rebuild(parts: dict[str, bytes]) -> dict[str, bytes]:
    """Build the selector, update the guard's boot pin, then rebind its checksum."""
    _require(isinstance(parts, dict), "expected a dictionary of components")
    for role, limit in (("boot", _CAPACITY), ("effective", 64 << 20), ("dtb", 1 << 20),
                        ("guard", 256 << 10), ("checks", 1 << 20), ("verifier", 1 << 20),
                        ("system_pin", 64), ("vendor_pin", 64), ("recovery_pin", 64), ("token", 8)):
        value = parts.get(role)
        _require(isinstance(value, bytes) and 0 < len(value) <= limit, "invalid input " + role)
    pins = (parts["system_pin"], parts["vendor_pin"], parts["recovery_pin"])
    _require(len(set(pins)) == 3 and all(re.fullmatch(rb"[0-9a-f]{64}", pin) for pin in pins),
             "invalid or repeated pins")
    boot, guard, checks = parts["boot"], parts["guard"], parts["checks"]
    _check_pair(boot, guard, checks, parts["recovery_pin"])
    start, payload = _split_boot(boot)
    outer = _members(_unxz(payload))
    old_token, token = _regular(outer, b"token"), parts["token"]
    _require(token != old_token and all(re.fullmatch(rb"[A-Za-z0-9]{8}", t) for t in (old_token, token)),
             "invalid or unchanged token")
    _require(_NEW_RAM not in outer, "duplicate target member")
    script = _regular(outer, b"init")
    old_tree, tree = _regular(outer, _TREE), parts["dtb"]
    _require(parts.get("prior_tree", old_tree) == old_tree, "baseline tree mismatch")
    old_ram = _regular(outer, _OLD_RAM)
    _require(len(script) <= 256 << 10 and len(old_ram) <= 4 << 20, "oversized selector components")
    ram = _inner(parts, old_ram, old_token)
    init = _selector(script, parts["effective"], old_ram, ram, old_tree, tree, old_token, token)
    raw = _pack(outer, {b"init": init, b"token": token, _TREE: tree, _OLD_RAM: ram})
    payload = lzma.compress(raw, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32, preset=6)
    candidate = _replace_ramdisk(boot, start, payload)
    new_guard = _substitute(guard, _pin(boot), _pin(candidate))
    new_checks = _substitute(checks, _pin(guard), _pin(new_guard))
    _check_pair(candidate, new_guard, new_checks, parts["recovery_pin"])
    return {"boot": candidate, "guard": new_guard, "checks": new_checks}
