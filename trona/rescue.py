"""Offline backups and restore rehearsals for one existing Trona layout."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import contract as c, hardware, local, rescue_ext4, rescue_io, rescue_layout

ROLES = ("gpt_primary", "gpt_backup", "recovery", "guard", "checks", "shared", "boot")
STAGES = ("source", "backup", "restored")
SHARED_SIZE = c.LAYOUT["shared"][1] * c.LAYOUT["sector_bytes"]
GUARD = "/usr/local/sbin/trona-update-check"
CHECKS = "/usr/share/trona-platform/files.json"
PROFILE = "/.lineage18/data-ab36.ext4"
SYSTEM = "/.lineage18/system-test21.img"
VENDOR = "/.lineage18/vendor-ab39-connection.img"
ROOT = "/.trona-selector/payloads-v1/"
SIZE = {k: c.SIZES[k] for k in ("boot", "recovery", "gpt_primary", "gpt_backup")}
SIZE.update(shared=SHARED_SIZE, guard=rescue_ext4.FILES[GUARD], checks=rescue_ext4.FILES[CHECKS])
_SCHEMA = "trona-rescue-1"


def sample():
    """An exact built-in example. No disk structures or executable files."""
    boot, recovery = b"example selector", b"example recovery"
    guard = ("EXPECTED={BOOT:'%s',RECOVERY:'%s'}\n" % (c.digest(boot), c.digest(recovery))).encode()
    checks = c.encode({GUARD[1:]: {"sha256": c.digest(guard)}})
    shared = b"example Omarchy and Android\n" + guard + checks + b"example profile and tail"
    data = {"boot": boot, "recovery": recovery, "guard": guard, "checks": checks, "shared": shared,
            "gpt_primary": b"example primary", "gpt_backup": b"example secondary"}
    ref = {"schema": _SCHEMA, "mode": "example", "unit": c.digest(b"example board"),
           "snapshot": c.digest(b"example observation"), "files": {k: c.record(data[k]) for k in ROLES}}
    return {k + ".bin": data[k] for k in ROLES} | {"reference.json": c.encode(ref)}


def _reference(raw, pin):
    ref = c.parse(raw)
    if pin is not None:
        c.need(c.valid_pin(pin) and c.digest(raw) == pin, "Wrong independent reference digest")
    if ref.get("mode") == "example":
        c.need(raw == sample()["reference.json"], "Unknown example")
        return ref
    c.need(pin is not None, "A private source needs the independent --pin")
    c.need(set(ref) == {"schema", "mode", "model", "layout", "unit", "snapshot", "filesystem",
                        "profile_id", "files", "inside", "offline"}
           and ref["schema"] == _SCHEMA and ref["mode"] == "AB42"
           and ref["model"] == "KFTRWI" and c.encode(ref["layout"]) == c.encode(c.LAYOUT)
           and ref["offline"] is True, "Unsupported or incomplete offline reference")
    c.need(c.valid_pin(ref["unit"]) and c.valid_pin(ref["snapshot"]) and ref["unit"] != ref["snapshot"],
           "Missing unit or snapshot evidence")
    for value in (ref["filesystem"], ref["profile_id"]):
        c.need(type(value) is str and re.fullmatch("[0-9a-f]{32}", value) and value != "0" * 32,
               "Invalid filesystem identity")
    c.need(ref["filesystem"] != ref["profile_id"], "Conflicting filesystem identities")
    files, inside = ref["files"], ref["inside"]
    c.need(type(files) is dict and set(files) == set(ROLES), "Incomplete partition set")
    # Shared storage exceeds the 4 GiB limit for individual Builder inputs.
    c.records({k: files[k] for k in ROLES if k != "shared"}, set(ROLES) - {"shared"})
    shared = files["shared"]
    c.need(type(shared) is dict and set(shared) == {"bytes", "sha256"}
           and type(shared["bytes"]) is int and c.valid_pin(shared["sha256"]), "Bad shared record")
    c.records(inside, rescue_ext4.FILES)
    c.need(all(files[k]["bytes"] == size for k, size in SIZE.items())
           and all(inside[k]["bytes"] == size for k, size in rescue_ext4.FILES.items()),
           "File length disagrees with the AB42 layout")
    c.need(files["guard"] == inside[GUARD] and files["checks"] == inside[CHECKS],
           "Omarchy copies disagree with the shared filesystem inventory")
    independent = [files[k] for k in ROLES if k not in ("guard", "checks")] + list(inside.values())
    c.need(len({r["sha256"] for r in independent}) == len(independent), "Duplicate role hashes")
    return ref


def _receipt(ref, kind):
    """Stable evidence of a file-copy stage, never an Installer authorization."""
    receipt = {"schema": "trona-rescue-receipt-1", "stage": kind, "mode": ref["mode"],
               "reference_sha256": c.digest(c.encode(ref)), "scope": "offline-files-only",
               "verified_bytes": sum(item["bytes"] for item in ref["files"].values())}
    if kind == "restored":
        receipt["backup_sha256"] = c.digest(_receipt(ref, "backup"))
    return c.encode(receipt)


def _records(ref, stage):
    c.need(stage in STAGES, "Unknown verification stage")
    result = {"reference.json": c.record(c.encode(ref))}
    for kind in STAGES[1:STAGES.index(stage) + 1]:
        result[kind + ".json"] = c.record(_receipt(ref, kind))
    result.update({k + ".bin": ref["files"][k] for k in ROLES})
    return result


@contextmanager
def _random_reader(path, size):
    """Open just one previously inspected, exact-length, regular image."""
    path = local._path(path)
    parents, stamp = local._chain(path.parent), local._leaf(path, size)
    c.need(stamp[1] == size, "Wrong shared storage length")
    flags = os.O_RDONLY | local._NOFOLLOW | local._BINARY | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        c.need(local._stamp(os.fstat(fd), size) == stamp, "Image changed before inspection")

        def read_at(offset, length):
            c.need(type(offset) is int and type(length) is int and 0 < length <= c.MIB
                   and 0 <= offset <= size - length, "Outside shared storage bounds")
            c.need(os.lseek(fd, offset, os.SEEK_SET) == offset, "Image seek failed")
            data = os.read(fd, length)
            c.need(len(data) == length, "Incomplete image read")
            return data

        yield read_at
        c.need(local._stamp(os.fstat(fd), size) == stamp, "Image changed during inspection")
    finally:
        os.close(fd)
    c.need(local._chain(path.parent) == parents and local._leaf(path, size) == stamp,
           "Shared storage file changed")


def _unit(tree):
    """Length-prefixed values from the prepared tree, in a fixed order."""
    nodes, _ = hardware._tree(tree)
    fields = ((b"/", b"compatible"), (b"/idme/serial", b"value"), (b"/idme/board_id", b"value"),
              (b"/chosen", b"atag,devinfo"), (b"/chosen", b"atag,videolfb-lcmname"))
    values = [nodes[path][key] for path, key in fields]
    c.need(all(any(value) for value in values), "Missing board identity")
    return c.digest(b"".join(len(value).to_bytes(4, "big") + value for value in values))


def _installed_verifier(verifier, marker, inner_marker, system, vendor):
    # Builder checks a template. The installed verifier already contains its marker.
    c.need(re.fullmatch(rb"[A-Za-z0-9]{8}", marker) and inner_marker == marker
           and verifier.count(b"TR21" + marker) == 1 and b"TR21XXXXXXXX" not in verifier,
           "Invalid or mismatched installed verifier marker")
    template = verifier.replace(b"TR21" + marker, b"TR21XXXXXXXX")
    hardware._check_verifier(template, system, vendor)


def _selector(boot, ref):
    """Bind the on-disk selector and early verifier to the eleven file records."""
    _, outer = hardware._boot(boot)
    script = outer["init"][1]
    tree = outer[hardware._TREE][1]
    c.need(_unit(tree) == ref["unit"], "Selector belongs to a different unit")
    hardware._selector_calls(script)
    ram = outer[hardware._NEXT_RAM][1]
    inner = hardware._ramdisk(ram, inner=True)
    verifier = inner["init"][1]
    inside = ref["inside"]

    def setting(key, expected):
        c.need(re.findall(rb"^[ \t]*" + key + rb"=(.*)$", script, re.M) == [expected],
               "Unexpected selector file or identity")

    def pin(path):
        return inside[path]["sha256"].encode("ascii")

    setting(b"AB33_DTB_SHA", hardware._sha(tree))
    setting(b"AB33_EMBEDDED_INITRD_SHA", hardware._sha(ram))
    setting(b"PAYLOAD_ROOT", ROOT.rstrip("/").encode())
    setting(b"d", b"/mnt/p18/.lineage18")
    setting(b"state", b'"$d/data-ab36.ext4"')
    setting(b"P18_UUID_HEX", ref["filesystem"].encode())
    # Match the complete lines, excluding comments and unrelated text.
    # This is a structure check against a pinned boot image, not shell execution.
    profile = ref["profile_id"].encode()
    for check in (b'[ "$p18_uuid" = "$P18_UUID_HEX" ] || fail P18-UUID',
                  b'[ "$state_uuid" = ' + profile + b' ] || fail DATA-UUID'):
        lines = [line.lstrip(b" \t") for line in script.split(b"\n") if check in line]
        c.need(lines in ([check], [check + b' "$target" || return 1']), "Missing selector UUID check")
    marker = outer["token"][1]
    c.need(script.count(b"TRONA-SELECTOR token=" + marker) == 1 and
           script.count(b"TR21" + marker + b".*CHAIN ORIGINAL-INIT") == 1,
           "Selector marker mismatch")
    _installed_verifier(verifier, marker, inner["token"][1], pin(SYSTEM), pin(VENDOR))
    uuid, data = (bytes.fromhex(ref[k]) for k in ("filesystem", "profile_id"))
    c.need(verifier.count(uuid) == verifier.count(data) == 1
           and verifier.index(data) == verifier.index(uuid) + 64, "Early verifier UUID mismatch")
    for system in ("omarchy", "lineage"):
        for role in ("image", "initrd", "cmdline"):
            name = role
            if role == "image":
                name = "Image" if system == "omarchy" else "Image-ab25-lcm23-control"
            path = ROOT + system + "/" + name
            label = (system + "_" + role).upper().encode()
            suffix = b"_FILE_SHA" if label == b"LINEAGE_CMDLINE" else b"_SHA"
            setting(label + b"_BYTES", str(inside[path]["bytes"]).encode())
            setting(label + suffix, pin(path))


def _inspect(folder, ref, records):
    """Check structure before copying. The I/O layer also verifies every full-file hash."""
    lengths = {k: r["bytes"] for k, r in records.items()}
    folder = local._path(folder)
    snapshot = local._inventory(folder, lengths)
    c.need(all(snapshot[1][k][1] == v for k, v in lengths.items()), "Unexpected file size")

    def read(name):
        blob = local.read_file(folder / name, lengths[name])
        c.need(c.record(blob) == records[name], "File disagrees with the pinned reference")
        return blob

    for name in ("reference.json", "backup.json", "restored.json"):
        if name in records:
            read(name)
    hardware._check_pair(read("guard.bin"), read("checks.bin"),
                         records["boot.bin"]["sha256"].encode(),
                         records["recovery.bin"]["sha256"].encode())
    if ref["mode"] == "AB42":
        rescue_layout.check_gpt(read("gpt_primary.bin"), read("gpt_backup.bin"))
        _selector(read("boot.bin"), ref)
        with _random_reader(folder / "shared.bin", SHARED_SIZE) as read_at:
            rescue_layout.check_shared(read_at(0, 4096), ref["filesystem"])
            rescue_ext4.check_files(read_at, ref["inside"], profile_id=ref["profile_id"])
    c.need(local._inventory(folder, lengths) == snapshot, "Input changed during inspection")


def run(action: str, folder: Path, destination=None, *, pin=None, stage=None, progress=None):
    """Check a source, back it up or restore a verified backup into a new directory."""
    if action == "verify":
        c.need(stage in STAGES and destination is None, "Specify the expected verification stage")
    else:
        c.need(action in ("backup", "restore-copy") and isinstance(destination, Path)
               and stage is None, "Expected a new local destination")
        stage = "source" if action == "backup" else "backup"
    ref = _reference(local.read_file(folder / "reference.json", c.MAX_JSON), pin)
    records = _records(ref, stage)
    if destination is not None:
        local.separate_output(destination, folder)
    _inspect(folder, ref, records)
    if action == "verify":
        rescue_io.verify_set(folder, records, progress=progress)
    else:
        stage = "backup" if action == "backup" else "restored"
        marker = (stage + ".json", _receipt(ref, stage))
        rescue_io.copy_set(folder, destination, records, marker, progress=progress)
    return {"mode": ref["mode"], "stage": stage, "roles": len(ROLES),
            "bytes": sum(item["bytes"] for item in ref["files"].values()),
            "scope": "offline-files-only"}


def demo():
    """Round trip including a deliberate same-length fault outside the original set."""
    with TemporaryDirectory(dir=local.temp_parent()) as directory:
        root = Path(directory)
        source, backup, restored = (root / name for name in STAGES)
        original = sample()
        local.write_set(source, original)
        run("backup", source, backup)
        run("verify", backup, stage="backup")
        run("restore-copy", backup, restored)
        result = run("verify", restored, stage="restored")
        for folder in (source, restored):
            for name, blob in original.items():
                c.need(local.read_file(folder / name, len(blob)) == blob, "Unexpected demo output")
        damaged = dict(original)
        damaged["shared.bin"] = damaged["shared.bin"][:-1] + b"?"
        local.write_set(root / "fault", damaged)
        try:
            run("backup", root / "fault", root / "refused")
        except c.Stop as exc:
            if str(exc) != "Rescue digest mismatch":
                raise
            c.need(not (root / "refused").exists(), "Corrupt example created output")
            return result
        raise c.Stop("Damaged example unexpectedly passed")
