"""Rebuild the AB42 platform table and independently read back a selector.

All inputs are pinned by the caller. This module handles bytes only and does
not import the Builder's archive readers, writers or transformation helpers.
"""

import ast
import hashlib
import json
import lzma
import re
import stat
import struct
import zlib


# AB33 wrapper layout, in bytes. Neither addresses nor table contents are
# inferred from the host. The original, same-unit tree supplies those values.
_IMAGE_SIZE = 36_753_408
_TREE_OFFSET = 8921 * 4096
_RAM_OFFSET = 8689 * 4096
_RAM_SIZE = 946_318
_MAX_ARCHIVE = 48 << 20


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest().encode()


def _tree(blob):
    """Parse compact version-17 FDTs, recording where /chosen ends."""
    _require(isinstance(blob, bytes) and 56 <= len(blob) <= 1 << 20, "invalid tree size")
    magic, total, start, names, reserve, ver, compat, _, ns, size = struct.unpack_from(">10I", blob)
    _require(magic == 0xD00DFEED and (ver, compat) == (17, 16), "unsupported tree header")
    _require(40 <= reserve <= start - 16 and reserve % 8 == start % 4 == size % 4 == 0
             and start + size == names and names + ns == total == len(blob), "tree bounds")
    _require(any(blob[pos:pos + 16] == bytes(16) for pos in range(reserve, start - 15, 16)),
             "unterminated reservations")
    nodes = {}
    stack = []
    chosen_end = None
    pos = start
    while pos < names:
        tag, = struct.unpack_from(">I", blob, pos)
        pos += 4
        if tag == 1:  # FDT_BEGIN_NODE
            end = blob.find(b"\0", pos, names)
            _require(end >= pos and end - pos <= 255 and len(stack) < 64, "tree node bounds")
            name = blob[pos:end]
            _require(bool(name) == bool(stack) and b"/" not in name, "invalid tree node")
            _require(not stack or stack[-1] != b"/chosen", "unexpected child of chosen")
            path = stack[-1].rstrip(b"/") + b"/" + name if stack else b"/"
            _require(path not in nodes and len(nodes) < 8192, "duplicate or excessive nodes")
            stack.append(path)
            nodes[path] = {}
            pos = (end + 4) & ~3
        elif tag == 2:  # FDT_END_NODE
            _require(stack, "unbalanced tree")
            if stack.pop() == b"/chosen":
                chosen_end = pos - 4
        elif tag == 3:  # FDT_PROP
            _require(stack and pos + 8 <= names, "truncated property")
            length, index = struct.unpack_from(">II", blob, pos)
            pos += 8
            _require(pos + length <= names and index < ns, "tree property bounds")
            end = blob.find(b"\0", names + index, min(total, names + index + 256))
            _require(end > names + index, "tree property name")
            name = blob[names + index:end]
            props = nodes[stack[-1]]
            _require(name not in props, "duplicate tree property")
            props[name] = blob[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif tag == 9:  # FDT_END
            _require(pos == names and not stack and chosen_end is not None, "invalid tree end")
            return nodes, chosen_end
        elif tag != 4:  # FDT_NOP
            raise ValueError("unrecognized tree token")
    raise ValueError("missing tree terminator")


def _platform_table(chosen):
    def field(name, length):
        value = chosen.get(name, b"")
        _require(len(value) == length, "missing or truncated platform field")
        return value

    start, size = struct.unpack("<II", field(b"non_secure_sram", 8))
    _require(start > 0 and start + size <= 1 << 32, "invalid SRAM bounds")
    count = b"plat_dbg_info,max"
    columns = (b"plat_dbg_info,key", b"plat_dbg_info,size", b"plat_dbg_info,base")
    _require(field(count, 4) == struct.pack(">I", 3), "unrecognized table size")
    keys, sizes, bases = (struct.unpack(">3I", field(key, 12)) for key in columns)
    # 0xE31C is the DRAM bandwidth driver's lookup key, not a unit address.
    _require(keys[0] not in (0, 0xE31C) and keys[1] == 0xE31C
             and keys[2] == sizes[2] == bases[2] == 0, "invalid platform mapping")
    for base, length in zip(bases[:2], sizes[:2]):
        _require(base % 4 == length % 4 == 0 and start <= base < base + length <= start + size,
                 "platform mapping outside SRAM")
    _require(bases[0] + sizes[0] <= bases[1] and sizes[1] >= 8, "overlap or short mapping")
    return {name: chosen[name] for name in (count, *columns)}


def prepare_tree(prior: bytes, original: bytes) -> bytes:
    """Add exactly four original /chosen properties, keeping all other bytes."""
    old, insert = _tree(prior)
    source, _ = _tree(original)
    for path, key in ((b"/", b"compatible"), (b"/idme/serial", b"value"),
                      (b"/idme/board_id", b"value"), (b"/chosen", b"atag,devinfo"),
                      (b"/chosen", b"atag,videolfb-lcmname")):
        value = source.get(path, {}).get(key)
        _require(value and any(value) and old.get(path, {}).get(key) == value,
                 "missing or mixed unit identity")
    table = _platform_table(source[b"/chosen"])
    header = list(struct.unpack_from(">10I", prior))
    names = header[3]
    strings = prior[names:]
    props = bytearray()
    for name, value in table.items():
        _require(name + b"\0" not in strings, "existing platform property")
        props.extend(struct.pack(">3I", 3, len(value), len(strings)) + value)
        strings += name + b"\0"
    header[3] += len(props)
    header[8] = len(strings)
    header[9] += len(props)
    header[1] = header[3] + len(strings)
    _require(header[1] <= _IMAGE_SIZE - _TREE_OFFSET, "tree slot overflow")
    result = struct.pack(">10I", *header) + prior[40:insert] + props + prior[insert:names] + strings
    old[b"/chosen"].update(table)
    _require(_tree(result)[0] == old, "unexpected tree delta")
    return result


def _newc(data):
    """Keep ordered members and every metadata field except the payload size."""
    members = {}
    pos = 0
    while pos < len(data) and len(members) < 4096:
        header = data[pos:pos + 110]
        _require(re.fullmatch(rb"070701[0-9A-F]{96}00000000", header), "invalid newc header")
        length = int(header[54:62], 16)
        name_len = int(header[94:102], 16)
        pos += 110
        end = pos + name_len
        start = (end + 3) & ~3
        _require(1 < name_len <= 256 and start + length <= len(data), "truncated newc entry")
        name = data[pos:end - 1].decode("ascii")
        _require(name not in members and all(p not in ("", ".", "..") for p in name.split("/"))
                 and "\0" not in name and "\\" not in name and not any(data[end - 1:start]),
                 "invalid newc name or padding")
        pos = (start + length + 3) & ~3
        _require(not any(data[start + length:pos]), "invalid newc data padding")
        mode = int(header[14:22], 16)
        links = int(header[38:46], 16)
        if name != "TRAILER!!!":
            _require((stat.S_ISDIR(mode) and length == 0)
                     or (stat.S_ISCHR(mode) and links == 1 and length == 0)
                     or (stat.S_ISREG(mode) and links == 1), "unsupported newc file type")
        members[name] = (header[:54] + header[62:], data[start:start + length])
        if name == "TRAILER!!!":
            _require(not length and len(data) == ((pos + 511) & ~511) and not any(data[pos:]),
                     "invalid newc trailer")
            return members
    raise ValueError("missing newc trailer")


def _ramdisk(data, *, inner):
    """Decode just one bounded gzip or XZ stream. Only gzip permits zero fill."""
    try:
        if inner:
            decoder = zlib.decompressobj(31)
            raw = decoder.decompress(data, _MAX_ARCHIVE + 1)
            _require(not any(decoder.unused_data), "extra gzip data")
        else:
            decoder = lzma.LZMADecompressor(lzma.FORMAT_XZ, memlimit=64 << 20)
            raw = decoder.decompress(data, max_length=_MAX_ARCHIVE + 1)
            _require(not decoder.unused_data and decoder.check == lzma.CHECK_CRC32,
                     "unexpected XZ data")
    except (zlib.error, lzma.LZMAError) as exc:
        raise ValueError("corrupt ramdisk") from exc
    _require(decoder.eof and len(raw) <= _MAX_ARCHIVE, "oversize or incomplete ramdisk")
    return _newc(raw)


def _boot(data):
    page = 2048
    _require(len(data) == 32 << 20 and data.startswith(b"ANDROID!"), "invalid padded boot")
    kernel_size, _, size, _, second, _, _, pagesize, version = struct.unpack_from("<9I", data, 8)
    _require((second, pagesize, version) == (0, page, 1)
             and struct.unpack_from("<IQI", data, 1632) == (0, 0, 1648), "boot geometry")
    end = page + kernel_size
    offset = (end + page - 1) & -page
    _require(kernel_size and size and offset + size <= len(data)
             and not any(data[end:offset]) and not any(data[offset + size:]), "boot padding")
    packed = data[offset:offset + size]
    # Android v1 legacy boot ID. The caller separately pins SHA-256 digests.
    digest = hashlib.sha1(data[page:end], usedforsecurity=False)
    digest.update(data[8:12])
    digest.update(packed)
    digest.update(data[16:20] + bytes(8))
    _require(digest.digest() + bytes(12) == data[576:608], "wrong boot ID")
    # Compare every byte up to the ramdisk except its length and the verified ID.
    envelope = data[:16] + data[20:576] + data[608:offset]
    return envelope, _ramdisk(packed, inner=False)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate manifest key")
    return result


def _check_pair(guard, checks, boot, recovery):
    _require(len(guard) <= 256 << 10 and len(checks) <= 1 << 20, "oversize guard or manifest")
    try:
        tree = ast.parse(guard.decode("utf8"))
        manifest = json.loads(checks.decode("utf8"), object_pairs_hook=_unique)
    except (RecursionError, SyntaxError) as exc:
        raise ValueError("invalid Omarchy checks") from exc
    expected = b"EXPECTED={BOOT:'%s',RECOVERY:'%s'}" % (boot, recovery)
    matching = [node for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "EXPECTED" for t in node.targets)]
    _require(len(matching) == 1 and guard.splitlines()[matching[0].lineno - 1] == expected
             and guard.count(boot) == guard.count(recovery) == 1, "guard binding")
    key = "usr/local/sbin/trona-update-check"
    _require(isinstance(manifest, dict) and manifest.get(key) == {"sha256": _sha(guard).decode()},
             "manifest binding")


def _pair_delta(parts, outputs):
    old, new = _sha(parts["boot"]), _sha(outputs["boot"])
    for data, pin in ((parts, old), (outputs, new)):
        _check_pair(data["guard"], data["checks"], pin, parts["recovery_pin"])
    old_guard, new_guard = _sha(parts["guard"]), _sha(outputs["guard"])
    _require(parts["guard"].replace(old, new) == outputs["guard"]
             and parts["checks"].count(old_guard) == 1
             and parts["checks"].replace(old_guard, new_guard) == outputs["checks"],
             "unrelated Omarchy changes")


_TREE = "bin/ab33-prepared.dtb"
_PRIOR_RAM = "bin/ab41-lineage.cpio.gz"
_NEXT_RAM = "bin/ab42-lineage.cpio.gz"


def _compare_entries(old, new, outer):
    allowed = {"token", "init"}
    if outer:
        allowed.update((_TREE, _PRIOR_RAM))
    changed = set()
    _require(len(old) == len(new), "archive inventory changed")
    for left, right in zip(old, new):
        expected = _NEXT_RAM if outer and left == _PRIOR_RAM else left
        _require(right == expected and old[left][0] == new[right][0],
                 "archive order, path or metadata changed")
        if old[left][1] != new[right][1]:
            changed.add(left)
    _require(changed == allowed, "unexpected ramdisk content delta")


def _check_verifier(verifier, system, vendor):
    # This pinned verifier stores exactly two SHA-256 C strings in role order.
    # Checking their order also catches accidentally exchanged input digests.
    hashes = re.findall(rb"(?<=\x00)[0-9a-f]{64}(?=\x00)", verifier)
    _require(verifier.startswith(b"\x7fELF") and system != vendor and hashes == [system, vendor],
             "system or vendor verifier binding")
    _require(verifier.count(b"TR21XXXXXXXX") == 1, "ambiguous verifier token")
    for name in (b"system-test21.img", b"vendor-ab39-connection.img", b"data-ab36.ext4"):
        _require(verifier.count(b"\0" + name + b"\0") == 1, "verifier file binding")


def _effective(parts, outer, ram, dt, script):
    """Reconstruct what the four selector writes would produce, without running them."""
    base = parts["lineage_image"]
    reference = parts["effective"]
    _require(len(base) == len(reference) == _IMAGE_SIZE and len(ram) == _RAM_SIZE
             and _TREE_OFFSET + len(dt) <= _IMAGE_SIZE, "wrapper slot size")
    expected = memoryview(reference)
    image = bytearray(base)
    _require(not any(expected[_TREE_OFFSET + len(dt):]), "uncovered reference tail")
    writes = (
        (b"START", b"/bin/ab33-initrd-start.insn", 1, 76, outer["bin/ab33-initrd-start.insn"][1]),
        (b"END", b"/bin/ab33-initrd-end.insn", 1, 116, outer["bin/ab33-initrd-end.insn"][1]),
        (b"INITRD", b"/payload/android.cpio.gz", 4096, 8689, ram),
        (b"DTB", b"/bin/ab33-prepared.dtb", 4096, 8921, dt),
    )
    commands = [line.lstrip(b" \t") for line in script.split(b"\n") if b"of=/payload/Image" in line]
    _require(len(commands) == len(writes), "unexpected number of RAM writes")
    cursor = 0
    for command, (label, path, block, seek, payload) in zip(commands, writes):
        source = b"dd if=%s of=/payload/Image bs=%d seek=%d conv=notrunc " % (path, block, seek)
        tail = b'2>/dev/null || fail AB33-%s-PATCH "$target" || return 1' % label
        _require(command == source + tail, "RAM write binding")
        offset = block * seek
        end = offset + len(payload)
        _require(expected[cursor:offset] == memoryview(base)[cursor:offset], "wrapper mismatch")
        if block == 1:
            _require(len(payload) == 4 and payload == expected[offset:end], "wrapper instruction")
        image[offset:end] = payload
        cursor = end
    _require(not any(image[cursor:]), "uncovered wrapper tail")
    return _sha(image)


def _selector_calls(script):
    """Recognize the two supported branches and their literal argument order."""
    for name, value in ((b"SYSTEM_BYTES", b"3808428032"), (b"VENDOR_BYTES", b"419430400"),
                        (b"LINEAGE_IMAGE_NAME", b"Image-ab25-lcm23-control")):
        _require(script.count(name + b"=") == 1
                 and re.findall(rb"^" + name + rb"=(.*)$", script, re.M) == [value],
                 "selector assignment mismatch for " + name.decode())
    # Join only the selector's normal continuation. Never interpret shell input.
    lines = script.replace(b" \\\n            ", b" ").split(b"\n")
    omarchy = b'if [ "$target" = omarchy ]; then'
    lineage = b'elif [ "$target" = lineage ]; then'
    actual = [line.lstrip(b" \t") for line in lines if omarchy in line or lineage in line
              or b"copy_selected_payload " in line or b"verify_existing_image " in line]
    expected = [
        omarchy,
        b'copy_selected_payload "/mnt/p18$PAYLOAD_ROOT/omarchy" '
        b'"$OMARCHY_IMAGE_BYTES" "$OMARCHY_IMAGE_SHA" "$OMARCHY_INITRD_BYTES" "$OMARCHY_INITRD_SHA" '
        b'"$OMARCHY_CMDLINE_BYTES" "$OMARCHY_CMDLINE_SHA" || fail OMARCHY-PAYLOAD "$target" || return 1',
        lineage,
        b'verify_existing_image /mnt/p18/.lineage18/system-test21.img '
        b'"$SYSTEM_BYTES" || fail LINEAGE-SYSTEM "$target" || return 1',
        b'verify_existing_image /mnt/p18/.lineage18/vendor-ab39-connection.img '
        b'"$VENDOR_BYTES" || fail LINEAGE-VENDOR "$target" || return 1',
        b'copy_selected_payload "/mnt/p18$PAYLOAD_ROOT/lineage" '
        b'"$LINEAGE_IMAGE_BYTES" "$LINEAGE_IMAGE_SHA" "$LINEAGE_INITRD_BYTES" "$LINEAGE_INITRD_SHA" '
        b'"$LINEAGE_CMDLINE_BYTES" "$LINEAGE_CMDLINE_FILE_SHA" "$LINEAGE_IMAGE_NAME" '
        b'|| fail LINEAGE-PAYLOAD "$target" || return 1',
    ]
    _require(actual == expected, "selector payload call mismatch")


def _verify_stage(parts, outer, inner, key, dt, token):
    """Check a decoded selector against its inputs. Return the variable pins."""
    ram = outer[key][1]
    script = outer["init"][1]
    _require(re.fullmatch(rb"[A-Za-z0-9]{8}", token) and outer["token"][1] == inner["token"][1] == token,
             "selector token mismatch")
    _require(inner["init"][1] == parts["verifier"].replace(b"TR21XXXXXXXX", b"TR21" + token),
             "embedded verifier differs")
    _require(outer[_TREE][1] == dt, "embedded tree differs")
    _require(outer["bin/selector-menu"][1] and inner["init.orig"][1] and inner["fstab.mt8183"][1],
             "missing menu or original init")
    _require(script.count(token) == 2 and b"TRONA-SELECTOR token=" + token in script
             and b"TR21" + token + b".*CHAIN ORIGINAL-INIT" in script, "selector token uses")
    _selector_calls(script)
    for marker in (
        b"PAYLOAD_ROOT=/.trona-selector/payloads-v1", b'd=/mnt/p18/.lineage18',
        b'state="$d/data-ab36.ext4"', b"image_name=${8:-Image}",
        b'cp "$source/$image_name" /payload/Image ', b'cp "$source/initrd" /payload/android.cpio.gz ',
        b'cp "$source/cmdline" /payload/cmdline ',
        b"cp /" + key.encode() + b" /payload/android.cpio.gz ",
        b"systemd.mask=serial-getty@ttyGS0.service", b"mark GO", b"keypad_inserted=yes",
        b"sleep 13", b"carry_faults || :", b"SYSTEM-METADATA", b"VENDOR-METADATA",
    ):
        _require(marker in script, "unrecognized selector bindings")
    _require(b"--append=%s" in outer["bin/load-android"][1], "loader argument missing")
    for applet in (b"head", b"tr", b"awk", b"grep"):
        _require(b"\0" + applet + b"\0" in outer["bin/busybox"][1], "missing selector applet")
    effective = _effective(parts, outer, ram, dt, script)
    pins = {b"LINEAGE_EFFECTIVE_IMAGE_SHA": effective}
    for label, payload in (
        (b"AB33_DTB", dt), (b"AB33_EMBEDDED_INITRD", ram),
        (b"AB33_START_PATCH", outer["bin/ab33-initrd-start.insn"][1]),
        (b"AB33_END_PATCH", outer["bin/ab33-initrd-end.insn"][1]),
        (b"KEYPAD_MODULE", outer["bin/mt6779-keypad.ko"][1]),
        (b"LINEAGE_IMAGE", parts["lineage_image"]),
        (b"LINEAGE_INITRD", parts["effective"][_RAM_OFFSET:_RAM_OFFSET + _RAM_SIZE]),
    ):
        pins[label + b"_BYTES"] = str(len(payload)).encode()
        pins[label + b"_SHA"] = _sha(payload)
    for name, value in pins.items():
        _require(re.findall(rb"^" + name + rb"=(.*)$", script, re.M) == [value],
                 "selector pin mismatch for " + name.decode())
    return pins


def audit(parts: dict[str, bytes], outputs: dict[str, bytes]) -> None:
    """Independently verify both padded images, the two archives and check files."""
    try:
        _require(isinstance(parts, dict) and isinstance(outputs, dict)
                 and set(outputs) == {"boot", "guard", "checks"}
                 and all(isinstance(v, bytes) for v in (*outputs.values(), *parts.values())),
                 "invalid audit inputs")
        _require(re.fullmatch(rb"[0-9a-f]{64}", parts["recovery_pin"]), "invalid recovery pin")
        _pair_delta(parts, outputs)
        _check_verifier(parts["verifier"], parts["system_pin"], parts["vendor_pin"])
        dt = prepare_tree(parts["prior_tree"], parts["original_tree"])
        _require(dt == parts["dtb"], "prepared tree mismatch")
        old_header, old = _boot(parts["boot"])
        new_header, new = _boot(outputs["boot"])
        _require(old_header == new_header, "boot envelope changed")
        _compare_entries(old, new, outer=True)
        before = _ramdisk(old[_PRIOR_RAM][1], inner=True)
        after = _ramdisk(new[_NEXT_RAM][1], inner=True)
        _compare_entries(before, after, outer=False)
        previous = old["token"][1]
        token = parts["token"]
        _require(token != previous, "reused token")
        left = _verify_stage(parts, old, before, _PRIOR_RAM, parts["prior_tree"], previous)
        right = _verify_stage(parts, new, after, _NEXT_RAM, dt, token)
        script = old["init"][1]
        for field in (b"LINEAGE_EFFECTIVE_IMAGE_SHA", b"AB33_DTB_SHA", b"AB33_DTB_BYTES",
                      b"AB33_EMBEDDED_INITRD_SHA"):
            script = script.replace(field + b"=" + left[field], field + b"=" + right[field])
        for src, dst in ((b"AB41", b"AB42"), (b"ab41-lineage", b"ab42-lineage"),
                         (b"TRONA-PRIOR-41", b"TRONA-PRIOR-42")):
            script = script.replace(src, dst)
        for prefix in (b"TR21", b"TRONA-SELECTOR token="):
            script = script.replace(prefix + previous, prefix + token)
        _require(script == new["init"][1], "unrelated selector changes")
    except KeyError as exc:
        raise ValueError("missing required input or archive entry") from exc


def _file_bindings(parts, script, verifier, menu):
    _selector_calls(script)
    _require(menu and menu == parts["menu"], "menu mismatch")
    filesystem, profile = parts["filesystem"], parts["profile_id"]
    _require(filesystem != profile, "duplicate filesystem identities")
    for value in (filesystem, profile):
        _require(re.fullmatch(rb"[0-9a-f]{32}", value) and value != b"0" * 32,
                 "invalid filesystem identity")
        _require(verifier.count(bytes.fromhex(value.decode())) == 1, "verifier UUID mismatch")
    # The AB40 verifier's read-only data places the two 16-byte identifiers
    # four entries apart. Do not accept exchanged UUIDs in an otherwise valid set.
    _require(verifier.index(bytes.fromhex(profile.decode())) ==
             verifier.index(bytes.fromhex(filesystem.decode())) + 64, "verifier UUID role mismatch")
    _require(re.findall(rb"^P18_UUID_HEX=(.*)$", script, re.M) == [filesystem]
             and script.count(b'[ "$p18_uuid" = "$P18_UUID_HEX" ] || fail P18-UUID') == 1
             and script.count(b'[ "$state_uuid" = ' + profile + b' ] || fail DATA-UUID') == 1,
             "selector UUID mismatch")
    for role in ("omarchy_image", "omarchy_initrd", "omarchy_cmdline",
                 "lineage_image", "lineage_initrd", "lineage_cmdline"):
        payload = parts[role]
        label = role.upper().encode()
        length = label + b"_BYTES"
        pin = label + (b"_FILE_SHA" if role == "lineage_cmdline" else b"_SHA")
        _require(payload and re.findall(rb"^" + length + rb"=(.*)$", script, re.M) ==
                 [str(len(payload)).encode()]
                 and re.findall(rb"^" + pin + rb"=(.*)$", script, re.M) == [_sha(payload)]
                 and script.count(b'"$%s" "$%s"' % (length, pin)) == 1,
                 "selector file mismatch for " + role)
        if role.endswith("_cmdline"):
            _require(payload.isascii() and payload.endswith(b"\n") and payload.count(b"\n") == 1
                     and b"\0" not in payload and b"\r" not in payload, "invalid command line")
    suffix = b" systemd.mask=serial-getty@ttyGS0.service"
    size = len(parts["omarchy_cmdline"]) - 1 + len(suffix)
    _require(script.count(b'args="$args' + suffix + b'"') == 1
             and script.count(b'[ "${#args}" = %d ]' % size) == 1, "Omarchy command length")


def bindings(parts: dict[str, bytes], outputs: dict[str, bytes]) -> None:
    """Supplement audit() with external payload, menu and filesystem checks."""
    try:
        _require(isinstance(parts, dict) and isinstance(outputs, dict)
                 and all(isinstance(v, bytes) for v in (*outputs.values(), *parts.values())),
                 "invalid file binding inputs")
        _, outer = _boot(outputs["boot"])
        inner = _ramdisk(outer[_NEXT_RAM][1], inner=True)
        _file_bindings(parts, outer["init"][1], inner["init"][1], outer["bin/selector-menu"][1])
    except KeyError as exc:
        raise ValueError("missing file or identity for binding check") from exc
