"""Versioned, strict records shared by the offline tools. No paths in records."""

import hashlib
import json
import re

from . import __version__, components

MIB = 1 << 20
GIB = 1 << 30
MAX_JSON = 128 * 1024
MATCHED = ("guard", "checks", "boot")
PAYLOAD = ("system", "vendor", "profile")
PROTECTED = ("recovery", "gpt_primary", "gpt_backup")
ALL = MATCHED + PAYLOAD + PROTECTED
MODES = ("example", "components", "replay")
SCENARIOS = ("upgrade", "first-install")
LAYOUT = {
    "sector_bytes": 512, "sectors": 61071360, "boot": [260160, 65536],
    "recovery": [325696, 83904], "shared": [409600, 60661727],
}
SIZES = {"boot": 32 * MIB, "profile": 2 * GIB, "system": 3808428032,
         "vendor": 419430400, "recovery": 83904 * 512, "gpt_primary": 34 * 512,
         "gpt_backup": 33 * 512}
FIXED_INPUTS = {"token": 8, "filesystem": 32, "profile_id": 32, "header": 2048,
                "gzip_os": 1, "lineage_image": 36_753_408, "effective": 36_753_408,
                "lineage_initrd": 946_318}
COMMON = {
    "guard": 256 * 1024, "checks": MIB, "verifier": MIB, "effective": 64 * MIB,
    "prior_tree": MIB, "original_tree": MIB, "menu": 4 * MIB, "token": 8,
    "filesystem": 32, "profile_id": 32,
    **{os + "_" + role: limit for os in ("lineage", "omarchy")
       for role, limit in (("image", 64 * MIB), ("initrd", 64 * MIB), ("cmdline", 8192))},
}
CONSUMERS = {
    "boot": "normal boot", "guard": "Omarchy update check", "checks": "Omarchy guard",
    "system": "Lineage early init / system-test21.img",
    "vendor": "Lineage early init / vendor-ab39-connection.img",
    "profile": "Lineage writable data / data-ab36.ext4",
    "recovery": "hardware recovery shortcut", "gpt_primary": "partition map",
    "gpt_backup": "secondary partition map",
}


class Stop(ValueError):
    """Fixed, safe reason to show without printing user input."""


def need(test, reason):
    if not test:
        raise Stop(reason)


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("ascii")


def parse(raw):
    try:
        value = json.loads(raw.decode("ascii"))
        need(type(value) is dict and encode(value) == raw, "Noncanonical or duplicate JSON fields")
        return value
    except (ValueError, RecursionError, OverflowError):
        raise Stop("Expected a canonical JSON object with unique fields") from None


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def record(blob):
    return {"bytes": len(blob), "sha256": digest(blob)}


def valid_pin(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) and value != "0" * 64


def limits(mode):
    if mode == "example":
        return {}
    return COMMON | (components.COMPONENT_LIMITS if mode == "components" else {"boot": SIZES["boot"]})


def records(table, roles):
    need(type(table) is dict and set(table) == set(roles), "Missing or unexpected file role")
    for item in table.values():
        need(type(item) is dict and set(item) == {"bytes", "sha256"}
             and type(item["bytes"]) is int and 0 < item["bytes"] <= 4 * GIB
             and valid_pin(item["sha256"]), "Invalid file size or SHA-256")


def validate(ref):
    need(set(ref) == {"schema", "tool", "model", "layout", "mode", "scenario", "snapshot",
                      "before", "after", "inputs", "evidence", "toolchain", "unit"}
         and ref["schema"] == "trona-reference-1" and ref["tool"] == __version__
         and ref["model"] == "KFTRWI" and encode(ref["layout"]) == encode(LAYOUT)
         and ref["mode"] in MODES and ref["scenario"] in SCENARIOS,
         "Unsupported reference, tool, model or layout")
    need(all(valid_pin(ref[k]) for k in ("snapshot", "unit", "toolchain")), "Missing provenance")
    if ref["evidence"] is not None:
        need(type(ref["evidence"]) is dict and set(ref["evidence"]) == {"inventory", "backup"}
             and all(valid_pin(v) for v in ref["evidence"].values()), "Missing evidence pins")
    old, new, inputs = ref["before"], ref["after"], ref["inputs"]
    first = ref["scenario"] == "first-install"
    records(old, MATCHED + PROTECTED if first else ALL)
    records(new, ALL)
    bounds = limits(ref["mode"])
    records(inputs, bounds)
    for k in old:
        need((old[k] != new[k]) == (k in MATCHED), "Matched update or preservation rule violated")
    need(all(old[k]["bytes"] == new[k]["bytes"] for k in MATCHED), "Matched file size mismatch")
    if ref["mode"] == "example":
        return
    need(not first, "First install is synthetic only")
    need(all(new[k]["bytes"] == size for k, size in SIZES.items()), "Unsupported payload sizes")
    need(all(inputs[k]["bytes"] <= limit for k, limit in bounds.items()), "Oversize input")
    need(all(inputs[k]["bytes"] == size for k, size in FIXED_INPUTS.items() if k in inputs),
         "Invalid fixed component size")
    unique_roles = [*old.values(), *(new[k] for k in MATCHED),
                    *(v for k, v in inputs.items() if k not in MATCHED)]
    need(len({v["sha256"] for v in unique_roles}) == len(unique_roles),
         "Distinct roles or versions share a hash")
    need(all(new[k]["bytes"] <= COMMON[k] for k in ("guard", "checks")), "Oversize check")
    need(all(inputs[k] == old[k] for k in MATCHED if k in inputs), "Mixed baseline")
    need(ref["unit"] == inputs["original_tree"]["sha256"], "Board record mismatch")
    need(inputs["filesystem"] != inputs["profile_id"], "Conflicting filesystem identities")


def manifest(ref):
    first = ref["scenario"] == "first-install"
    return {
        "schema": "trona-manifest-1", "reference_sha256": digest(encode(ref)),
        "baseline": "synthetic" if ref["mode"] == "example" else "AB41",
        "target": "synthetic" if ref["mode"] == "example" else "AB42",
        **{k: v for k, v in ref.items() if k not in ("schema", "evidence")},
        "consumers": CONSUMERS,
        "order": list((PAYLOAD if first else ()) + MATCHED),
        "preserve": list(PROTECTED if first else PAYLOAD + PROTECTED),
        "create": list(PAYLOAD if first else ()),
    }


def budget(ref):
    """Conservative rehearsal estimates. Example lengths stand for full allocations."""
    size = lambda k: SIZES.get(k, ref["after"][k]["bytes"])
    created = sum(size(k) for k in PAYLOAD) if ref["scenario"] == "first-install" else 0
    checks = size("guard") + size("checks")
    return {"new_bytes": created + checks, "scratch_bytes": created + checks + size("boot"),
            "backup_bytes": sum(SIZES.get(k, item["bytes"]) for k, item in ref["before"].items()),
            "reserve_bytes": 4 * GIB, "profile_capacity": 2 * GIB}


def evidence(ref, inventory, backup):
    need(ref["evidence"] is not None, "No independent rehearsal evidence in this reference")
    for label, item in (("inventory", inventory), ("backup", backup)):
        need(ref["evidence"][label] == digest(encode(item)), "Stale or changed " + label)
    binding = {k: ref[k] for k in ("unit", "snapshot", "layout", "before")}
    expected = {"schema": "trona-backup-1", **binding, "external": True,
                "verified": True, "restore_on_copy": True}
    need(encode(backup) == encode(expected), "Backup or restoration evidence incomplete")
    numbers = ("battery_percent", "free_bytes", "external_free_bytes")
    need(all(type(inventory.get(k)) is int for k in numbers), "Invalid power or space records")
    fixed = {"schema": "trona-inventory-1", **binding, "mounted": False, "dirty": False,
             "charging_verified": True, "leftovers": False, "links": False,
             **{k: inventory[k] for k in numbers}}
    need(encode(inventory) == encode(fixed), "Unclean, unsupported or mismatched inventory")
    need(60 <= inventory["battery_percent"] <= 100, "Insufficient or invalid power")
    space = budget(ref)
    needed = sum(space[k] for k in ("new_bytes", "scratch_bytes", "reserve_bytes"))
    capacity = LAYOUT["shared"][1] * LAYOUT["sector_bytes"]
    occupied = sum(SIZES.get(k, ref["before"][k]["bytes"]) for k in PAYLOAD + MATCHED[:2]
                   if k in ref["before"])
    need(needed <= inventory["free_bytes"] <= capacity - occupied
         and inventory["external_free_bytes"] >= space["backup_bytes"], "Inconsistent free space")
    return space
