"""Pinned, offline rebuild. All supplied binaries remain inert data."""

from pathlib import Path

from . import components, contract as c, example, hardware, local, replay


def reference(folder: Path, pin: str | None):
    raw = local.read_file(folder / "reference.json", c.MAX_JSON)
    if pin is not None:
        c.need(c.valid_pin(pin) and c.digest(raw) == pin, "Reference pin mismatch")
    ref = c.parse(raw)
    if ref.get("mode") == "example":
        expected = example.files(ref.get("scenario"))["reference.json"]
        c.need(raw == expected, "Modified built-in example")
    else:
        c.need(pin is not None, "Independent --pin required for private references")
    c.validate(ref)
    return ref


def rebuild(folder, ref):
    if ref["mode"] == "example":
        return example.artifacts("new")
    bounds = c.limits(ref["mode"])
    members = local.read_set(folder / "inputs", {k + ".bin": v for k, v in bounds.items()})
    parts = {k: members[k + ".bin"] for k in bounds}
    for key, blob in parts.items():
        c.need(c.record(blob) == ref["inputs"][key], "Wrong input for " + key)
    for k in ("system", "vendor", "recovery"):
        parts[k + "_pin"] = ref["before"][k]["sha256"].encode("ascii")
    parts["dtb"] = hardware.prepare_tree(parts["prior_tree"], parts["original_tree"])
    if ref["mode"] == "replay":
        outputs = replay.rebuild(parts)
    else:
        pieces = {k: parts[k] for k in components.COMPONENT_LIMITS}
        for key in pieces:
            if key != "menu":
                del parts[key]
        old = components.baseline(pieces, parts)
        c.need(c.record(old) == ref["before"]["boot"], "Baseline reconstruction mismatch")
        updated = components.assemble(pieces, parts)
        outputs = components.bind(parts, c.digest(old).encode(), updated,
                                  ref["after"]["boot"]["sha256"].encode())
        parts["boot"] = old
    hardware.audit(parts, outputs)
    hardware.bindings(parts, outputs)
    return outputs


def build(folder: Path, out: Path, pin: str | None = None):
    ref = reference(folder, pin)
    sources = (folder,) if ref["mode"] == "example" else (folder, folder / "inputs")
    local.separate_output(out, *sources)
    outputs = rebuild(folder, ref)
    c.need(set(outputs) == set(c.MATCHED), "Incomplete build")
    for role, data in outputs.items():
        c.need(c.record(data) == ref["after"][role], "Output mismatch for " + role)
    files = {k + ".bin": v for k, v in outputs.items()}
    files["manifest.json"] = c.encode(c.manifest(ref))
    local.write_set(out, files)
    return ref["mode"]


def verify_images(folder, system, vendor, pin):
    """Optional independent comparison against actual external, unpacked image files."""
    ref = reference(folder, pin)
    c.need(ref["mode"] != "example", "Image comparison requires a private reference")
    for role, path in (("system", system), ("vendor", vendor)):
        expected = ref["before"][role]
        c.need(local.file_record(path, expected["bytes"]) == expected, "Wrong image for " + role)
