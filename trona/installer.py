"""Rehearse a Builder manifest with independent evidence and synthetic bytes."""

from . import builder, contract as c, local, simulator


def _markers(records):
    # The irreversible summaries, never actual payloads, become temporary file contents.
    return {k: ("synthetic-" + k + "-" + item["sha256"]).encode("ascii")
            for k, item in records.items()}


def rehearse(folder, manifest_path, pin=None):
    ref = builder.reference(folder, pin)
    supplied = local.read_file(manifest_path, c.MAX_JSON)
    c.need(supplied == c.encode(c.manifest(ref)), "Manifest disagrees with trusted reference")
    c.need(ref["evidence"] is not None, "Missing independent inventory and backup pins")
    inventory = c.parse(local.read_file(folder / "inventory.json", c.MAX_JSON))
    backup = c.parse(local.read_file(folder / "backup.json", c.MAX_JSON))
    budget = c.evidence(ref, inventory, backup)
    before, after = _markers(ref["before"]), _markers(ref["after"])
    if "profile" not in before:
        after["profile"] = bytes(4096)
    result = simulator.simulate(before, after)
    result["budget"] = budget
    result["scope"] = "Synthetic files only. No installation, package inspection or device approval."
    return result
