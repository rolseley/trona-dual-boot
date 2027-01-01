"""Rehearse a fixed transaction on tiny synthetic files after manifest preflight.

The public entry point only takes bytes by role. A successful trace uses private
regular files. At each operation we fork observations in memory, leaving partial
evidence alone. Each rollback starts separately with a known combination.
"""

import os
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from . import local

_SET = ("guard", "checks", "boot")
_PAYLOADS = ("system", "vendor", "profile")
_FIXED = ("recovery", "gpt_primary", "gpt_backup")
_ALL = _SET + _PAYLOADS + _FIXED
_BACKUP = ("boot", "guard", "checks")
_LIMIT = 64 * 1024


def _validate(old, new):
    for data in (old, new):
        if any(type(k) is not str for k in data):
            raise ValueError("Expected a synthetic role map")
        if any(type(v) is not bytes or not 0 < len(v) <= _LIMIT for v in data.values()):
            raise ValueError("Expected small nonempty synthetic byte strings")
    if set(new) != set(_ALL) or set(old) not in (set(_ALL), set(_SET + _FIXED)):
        raise ValueError("Unrecognized synthetic role inventory")
    if len(new["boot"]) != len(old["boot"]) or any(new[k] == old[k] for k in _SET):
        raise ValueError("Expected a new matched set with the same boot capacity")
    if any(old[k] != new[k] for k in old if k not in _SET):
        raise ValueError("Existing payloads, profile, recovery and tables must match")
    if "profile" not in old and new["profile"] != bytes(4096):
        raise ValueError("First-install simulation requires the synthetic blank profile")


def _install_order(old):
    return _SET if "profile" in old else _PAYLOADS + _SET


def _assess(view, old, new, *, media=True, complete_write=True):
    """Classify a fresh observation. No result here authorizes a write or reboot."""
    # A short write can leave a byte-for-byte match if only the prefix changed.
    # Even then the known I/O error takes precedence over the observed bytes.
    if not media or not complete_write:
        return "inspect"
    for k in _ALL:
        if k in old and view.get(k) not in (old[k], new[k]):
            return "inspect"
        if k not in old and k in view and view[k] != new[k]:
            return "inspect"
    # Check every side file, including unfinished copies. No cleanup or replay.
    for name in view.keys() - set(_ALL):
        prefix, _, role = name.partition("_")
        if prefix in ("saved", "saving") and role in _SET:
            expected = old[role]
        elif prefix == "restoring" and role in _SET and role != "boot":
            expected = old[role]
        elif prefix in ("source", "staging") and role in _install_order(old):
            if prefix == "staging" and role == "boot":
                return "inspect"
            expected = new[role]
        else:
            return "inspect"
        if view[name] != expected:
            return "inspect"
    changed = [k for k in _SET if view[k] != old[k]]
    present = tuple(k for k in _PAYLOADS if k in view)
    if present != _PAYLOADS[:len(present)] or (changed and present != _PAYLOADS):
        return "inspect"
    added = "profile" not in old and bool(present)
    if (changed or added) and any(view.get("saved_" + k) != old[k] for k in _SET):
        return "inspect"
    if not changed:
        return "previous-with-files" if added else "previous"
    return "candidate" if len(changed) == len(_SET) else "mixed"


def _require(condition):
    if not condition:
        raise RuntimeError("Unexpected synthetic state. Stop for inspection.")


def _fresh(view, old):
    """A new run requires the exact baseline, without previous work files."""
    return view == old


def _damage(data, previous=None):
    """Produce same-length bytes guaranteed to differ from both known versions."""
    corrupt = bytes([data[0] ^ 1]) + data[1:]
    return bytes([data[0] ^ 2]) + data[1:] if corrupt == previous else corrupt


def _trace(initial, old, new, phase):
    """Run one private trial. Changes to the host filesystem stay inside its temp tree."""
    order = {"backup": _BACKUP, "install": _install_order(old), "rollback": _SET}[phase]
    _require(_assess(initial, old, new) != "inspect")
    if phase == "backup":
        _require(_fresh(initial, old))
    with TemporaryDirectory(dir=local.temp_parent()) as directory:
        root = Path(directory)
        for name, value in initial.items():
            with (root / name).open("xb") as file:
                _require(file.write(value) == len(value))
        view = {name: (root / name).read_bytes() for name in initial}
        _require(view == initial and _assess(view, old, new) != "inspect")
        events = {}

        def observe(op, *, changes=None, remove=None, **faults):
            # A failed operation may leave the preceding state or the completed
            # state. Neither branch continues. Inspect a fresh copy at each cut.
            prior = _assess(view, old, new)
            if remove:
                del view[remove]
            if changes:
                view.update(changes)
            current = _assess(view, old, new)
            _require("inspect" not in (prior, current))
            row = {
                "failure": prior,
                "interrupted": current,
                "lost_media": _assess(view, old, new, media=False),
            }
            for fault, delta in faults.items():
                row[fault] = _assess({**view, **delta}, old, new, complete_write=fault != "short")
                _require(row[fault] == "inspect")
            events[role + "." + op] = row

        for role in order:
            value = (new if phase == "install" else old)[role]
            source = {"backup": "", "install": "source_", "rollback": "saved_"}[phase] + role
            dest = "saved_" + role if phase == "backup" else role
            direct = role == "boot" and phase != "backup"
            prefix = {"backup": "saving_", "install": "staging_", "rollback": "restoring_"}[phase]
            target = dest if direct else prefix + role
            if dest not in old:
                _require(dest not in view and not (root / dest).exists())
            data = (root / source).read_bytes()
            _require(data == value)
            corrupt = _damage(value, old.get(role) if phase == "install" else new[role])
            observe("source", changed={source: corrupt})

            # Simulate both a short result and a completed write. The in-place
            # boot target retains its old suffix if power is lost partway through.
            with (root / target).open("r+b" if direct else "x+b") as file:
                cut = len(data) // 2
                _require(file.write(data[:cut]) == cut)
                file.flush()
                partial = (root / target).read_bytes()
                _require(partial == data[:cut] + view.get(target, b"")[cut:])
                _require(file.write(data[cut:]) == len(data) - cut)
                file.flush()
                observe("write", changes={target: data}, short={target: partial}, torn={target: corrupt})
                os.fsync(file.fileno())
                observe("sync")
            if not direct:
                _require((root / target).read_bytes() == value)
                observe("stage_readback", damaged={target: corrupt})
                (root / target).replace(root / dest)
                observe("rename", changes={dest: data}, remove=target)
                # Directory persistence is a model boundary, including on hosts
                # without a portable directory sync. No power-loss claim is made.
                observe("directory_sync")
            _require((root / dest).read_bytes() == value)
            observe("readback", damaged={dest: corrupt})

        # Independently enumerate and compare the entire tree. This also covers
        # the untouched roles and all sources, backups and unexpected leftovers.
        expected = initial.copy()
        if phase == "backup":
            expected.update({"saved_" + k: old[k] for k in _SET})
        elif phase == "install":
            expected.update(new)
        else:
            expected.update(old)
        _require({file.name for file in root.iterdir()} == set(expected))
        actual = {}
        for role in sorted(expected):
            data = (root / role).read_bytes()
            _require(data == expected[role])
            actual[role] = data
            other = new.get(role) if data == old.get(role) else old.get(role)
            observe("audit", damaged={role: _damage(data, other)})
        _require(actual == expected == view)
        return events, actual


def _run(old, new):
    first = "profile" not in old
    order = _install_order(old)
    traces = {}

    def trial(phase, start, name=None):
        traces[name or phase], result = _trace(start, old, new, phase)
        return result

    backed = trial("backup", old)
    staged = {**backed, **{"source_" + k: new[k] for k in order}}
    installed = trial("install", staged)
    _require(_assess(installed, old, new) == "candidate")
    for role in _ALL:
        damaged = {**installed, role: _damage(new[role], old.get(role))}
        _require(_assess(damaged, old, new) == "inspect")

    repeats = [backed, installed, {**old, "saving_boot": old["boot"][:len(old["boot"]) // 2]}]
    recoveries = {}
    for bits in product((False, True), repeat=len(_SET)):
        if not any(bits):
            continue
        changed = [k for k, bit in zip(_SET, bits) if bit]
        state = {**installed, **{k: old[k] for k in _SET if k not in changed}}
        expected = "candidate" if all(bits) else "mixed"
        _require(_assess(state, old, new) == expected)
        # One missing or mismatched backup invalidates the whole set, even
        # when only a different role changed. Never restore just boot.
        for role in _SET:
            invalid = state.copy()
            invalid["saved_" + role] = new[role]
            _require(_assess(invalid, old, new) == "inspect")
            del invalid["saved_" + role]
            _require(_assess(invalid, old, new) == "inspect")
        name = "rollback " + "+".join(changed)
        restored = trial("rollback", state, name)
        result = _assess(restored, old, new)
        _require(result == ("previous-with-files" if first else "previous"))
        recoveries[name] = result
        repeats.extend((state, restored))

    _require(all(not _fresh(observed, old) for observed in repeats))
    rows = [row for trace in traces.values() for row in trace.values()]
    return {
        "scenario": "first-install" if first else "upgrade",
        "backup_order": list(_BACKUP),
        "install_order": list(order),
        "rollback_order": list(_SET),
        "preserved": [k for k in _ALL if k not in order],
        "counts": {
            "steps": len(rows),
            "fault_cases": sum(map(len, rows)),
            "unknown_bytes_stopped": len(_ALL),
            "bad_backups_stopped": len(recoveries) * len(_SET) * 2,
            "repeat_attempts_stopped": len(repeats),
            "matched_rollbacks": len(recoveries),
        },
        "conclusions": [
            "Synthetic candidate and all protected files matched on final readback.",
            "All seven changed sets returned to the previous boot and both checks.",
            ("Created payloads and blank profile retained. This is a partial rollback."
             if first else "Existing payloads and profile matched throughout."),
            "Stop on any fault. Never retry, replay a journal or reboot automatically.",
        ],
        "limits": [
            "Temporary regular files only. Faults model possible observations, not physical durability.",
            "No proof of boot, device safety, filesystem recovery or user data restoration.",
            "The blank profile comparison expires on first use.",
        ],
        "legend": {
            "failure": "Operation failed before completion.",
            "interrupted": "Interrupted just after the operation.",
            "lost_media": "Backup medium became unavailable.",
            "short": "Write stopped at the midpoint. Inspect even if the remaining bytes match.",
            "torn": "Write left unknown bytes of the expected length.",
            "changed": "Source no longer matched its pinned content.",
            "damaged": "Readback found same-length corruption.",
            "previous": "Previous set observed. Recheck all evidence before any repeat.",
            "previous-with-files": "Previous set observed. Keep created files for inspection.",
            "candidate": "Candidate bytes observed. Require independent final readback. Do not repeat.",
            "mixed": "Only a separate matched-set rollback rehearsal is eligible.",
            "inspect": "Unknown bytes or unavailable evidence. Stop for inspection.",
        },
        "recovery_cases": recoveries,
        "interruptions": traces,
    }


def simulate(before: dict[str, bytes], after: dict[str, bytes]) -> dict:
    """Run the synthetic model. There is no device, package, path or live mode."""
    if type(before) is not dict or type(after) is not dict:
        raise ValueError("Expected a synthetic role map")
    before, after = before.copy(), after.copy()
    _validate(before, after)
    try:
        return _run(before, after)
    except OSError:
        raise RuntimeError("Temporary file simulation failed. No conclusion.") from None
