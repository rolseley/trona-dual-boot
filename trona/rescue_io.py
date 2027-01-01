"""Streaming Rescue I/O for trusted, quiescent local directories.

Progress callbacks receive (phase, bytes_done, bytes_total) for each chunk.
Counts restart for each of "verify", "copy" and "readback". Receipts are
published separately, only after the three passes over the input records.
"""

from contextlib import contextmanager, nullcontext
import hashlib
import os
from pathlib import Path
import shutil
import stat

from . import contract, local


_RESERVE = 64 << 20


def _records(records):
    result = local._names(records)
    for name, item in result.items():
        local._check(type(item) is dict and set(item) == {"bytes", "sha256"}
                     and type(item["bytes"]) is int and item["bytes"] > 0
                     and contract.valid_pin(item["sha256"]), "Invalid Rescue file record")
        result[name] = item.copy()
    return result


@contextmanager
def _new_file(folder, parents, name, size):
    path = local._path(folder / name)
    local._check(local._chain(folder) == parents)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | local._BINARY | local._NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        local._check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_size)
        identity = local._plain(info)
        yield fd
        os.fsync(fd)
        stamp = local._stamp(os.fstat(fd), size)
        local._check(stamp[:2] == (identity, size))
    finally:
        os.close(fd)
    local._check(local._chain(folder) == parents and local._leaf(path, size)[:2] == (identity, size))


def _write(fd, chunk):
    local._check(os.write(fd, chunk) == len(chunk), "Incomplete Rescue output")


def _stream(folder, records, limits, phase, progress, *, expected=None, output=None, pending=None):
    """Hash a whole set in bounded chunks, optionally writing each chunk once."""
    inventory = limits if pending is None else limits | {pending[0]: len(pending[1])}
    snapshot = local._inventory(folder, inventory)
    local._check(expected is None or expected == snapshot)
    local._check(all(snapshot[1][name][1] == size for name, size in limits.items()),
                 "Unexpected Rescue file size")
    total = sum(limits.values())
    done = 0

    def consume(chunk):
        nonlocal done
        digest.update(chunk)
        if fd is not None:
            _write(fd, chunk)
        done += len(chunk)
        if progress is not None:
            progress(phase, done, total)

    for name, size in limits.items():
        digest = hashlib.sha256()
        writer = _new_file(*output, name, size) if output else nullcontext()
        with writer as fd:
            local._consume(folder / name, size, consume, snapshot[1][name])
            contract.need(digest.hexdigest() == records[name]["sha256"], "Rescue digest mismatch")
    local._check(local._inventory(folder, inventory) == snapshot)
    return snapshot[0], {name: snapshot[1][name] for name in limits}


def verify_set(folder: Path, records: dict[str, dict], *, progress=None) -> None:
    """Require the exact regular files, byte counts and digests, including receipts."""
    with local._redact():
        records = _records(records)
        limits = {name: item["bytes"] for name, item in records.items()}
        _stream(local._path(folder), records, limits, "verify", progress)


def _preflight(destination, source, required):
    local.separate_output(destination, source)
    parents = local._chain(destination.parent)
    try:
        os.lstat(destination)
    except FileNotFoundError:
        pass
    else:
        raise contract.Stop("Use a new Rescue destination")
    contract.need(shutil.disk_usage(destination.parent).free >= required,
                  "Insufficient space for Rescue output and reserve")
    return parents


def _sync_directory(folder, identity):
    # Windows provides no portable directory fsync. All files are individually
    # synced and reopened on both platforms.
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | local._NOFOLLOW)
        try:
            local._check(local._plain(os.fstat(fd)) == identity)
            os.fsync(fd)
        finally:
            os.close(fd)


def _move_exclusive(source, target):
    if os.name == "nt":
        os.rename(source, target)  # Windows refuses an existing target.
    else:
        # A POSIX rename can overwrite an unrelated file. If interrupted
        # between these calls, the extra entry and link count fail verification.
        os.link(source, target, follow_symlinks=False)
        source.unlink()


def _finish(folder, output, source, original, limits, marker, identity):
    name, data = marker
    pending = folder / (name + ".pending")
    final = folder / name
    size = len(data)
    parents, stamps = output

    def check_receipt(path):
        local._check(local.read_file(path, size) == data, "Rescue receipt mismatch")
        receipt = local._leaf(path, size)
        local._check(receipt[0] == identity)
        local._check(local._inventory(folder, limits | {path.name: size}) ==
                     (parents, stamps | {path.name: receipt}))
        local._check(local._inventory(source, limits) == original)
        _sync_directory(folder, parents[-1])

    check_receipt(pending)
    try:
        _move_exclusive(pending, final)
        check_receipt(final)
    except BaseException:
        # A signal may arrive as the rename completes. Preserve only our own
        # receipt under the pending name on a reported publication failure.
        if (local._chain(folder) == parents and os.path.lexists(final)
                and not os.path.lexists(pending) and local._plain(os.lstat(final)) == identity):
            _move_exclusive(final, pending)
        raise


def copy_set(source: Path, destination: Path, records: dict[str, dict],
             marker: tuple[str, bytes], *, progress=None) -> None:
    """Create a fresh verified copy. Failures leave partial files for inspection."""
    with local._redact():
        records = _records(records)
        limits = {name: item["bytes"] for name, item in records.items()}
        local._check(type(marker) is tuple and len(marker) == 2 and type(marker[0]) is str
                     and type(marker[1]) is bytes and marker[1], "Invalid Rescue receipt")
        names = local._names({marker[0]: None, marker[0] + ".pending": None})
        local._check(records.keys().isdisjoint(names), "Conflicting Rescue receipt")
        source, destination = local._path(source), local._path(destination)
        required = sum(limits.values()) + len(marker[1]) + _RESERVE
        parents = _preflight(destination, source, required)
        original = _stream(source, records, limits, "verify", progress)
        local._check(_preflight(destination, source, required) == parents)
        destination.mkdir(mode=0o700)
        created = local._chain(destination)
        local._check(created[:-1] == parents)
        _sync_directory(destination.parent, parents[-1])
        # A partial restore contains the prior backup receipt. Make it
        # ineligible as any stage, even after the last data block is written.
        pending = (marker[0] + ".pending", marker[1])
        with _new_file(destination, created, pending[0], len(pending[1])) as fd:
            _write(fd, pending[1])
            identity = local._plain(os.fstat(fd))
        _sync_directory(destination, created[-1])
        _stream(source, records, limits, "copy", progress, expected=original,
                output=(destination, created))
        local._check(local._chain(destination) == created)
        output = _stream(destination, records, limits, "readback", progress, pending=pending)
        local._check(output[0] == created and local._inventory(source, limits) == original)
        _finish(destination, output, source, original, limits, marker, identity)
