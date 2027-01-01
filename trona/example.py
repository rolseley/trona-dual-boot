"""Small, deterministic examples. None of these bytes are tablet inputs."""

from . import __version__, contract as c


def artifacts(version):
    return {k: ("example-" + k + "-" + version + "\n").encode() for k in c.MATCHED}


def files(scenario):
    c.need(scenario in c.SCENARIOS, "Unknown scenario")
    prior = artifacts("old")
    current = artifacts("new")
    retained = {k: ("example-" + k).encode() for k in c.PROTECTED}
    extra = {"system": b"sample system", "vendor": b"sample vendor", "profile": bytes(4096)}
    if scenario == "upgrade":
        extra["profile"] = b"example existing data"
        prior.update(extra)
    before = {k: c.record(v) for k, v in (prior | retained).items()}
    after = {k: c.record(v) for k, v in (current | retained | extra).items()}
    binding = {"unit": c.digest(b"example board"), "snapshot": c.digest(scenario.encode()),
               "layout": c.LAYOUT, "before": before}
    inventory = c.encode({"schema": "trona-inventory-1", **binding, "battery_percent": 85,
                          "charging_verified": True, "mounted": False, "dirty": False,
                          "links": False, "leftovers": False, "free_bytes": 18 * c.GIB,
                          "external_free_bytes": 8 * c.GIB})
    backup = c.encode({"schema": "trona-backup-1", **binding, "external": True,
                       "verified": True, "restore_on_copy": True})
    ref = {"schema": "trona-reference-1", "tool": __version__, "model": "KFTRWI",
           "mode": "example", "scenario": scenario, "inputs": {}, "after": after, **binding,
           "evidence": {"backup": c.digest(backup), "inventory": c.digest(inventory)},
           "toolchain": c.digest(b"example toolchain")}
    return {"reference.json": c.encode(ref), "inventory.json": inventory, "backup.json": backup}
