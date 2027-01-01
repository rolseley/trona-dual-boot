"""Bounded host file I/O in a trusted, local directory without concurrent writers.

Preflight and readback detect mistakes and changes. They cannot make a hostile
filesystem, shared writable parent or unusual mount namespace trustworthy.
"""

import hashlib
import os
import re
import stat
import sys
from contextlib import contextmanager
from pathlib import Path


_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]*")
_DEVICE = re.compile(r"con|aux|prn|nul|conin\$|conout\$|clock\$|(?:com|lpt)[0-9¹²³]", re.I)
_BINARY = getattr(os, "O_BINARY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CHUNK = 1024 * 1024
_LOCAL_FS = {b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"tmpfs", b"overlay",
             b"f2fs", b"zfs", b"ramfs", b"ntfs3", b"vfat", b"exfat", b"bcachefs"}


@contextmanager
def _redact():
    try:
        yield
    except (OSError, UnicodeError):
        raise ValueError("Local file operation failed. Check the trusted directory and permissions.") from None


def _check(ok, message="Unsafe or changed local file or directory"):
    if not ok:
        raise ValueError(message)


def _component(name):
    _check(name not in ("", ".", "..") and not name.endswith((" ", ".")))
    _check(not _DEVICE.fullmatch(name.partition(".")[0].rstrip(" ")))
    _check(all(ord(c) >= 32 and c not in '\\/:*?"<>|' for c in name))


def _names(mapping):
    _check(type(mapping) is dict and mapping, "Expected a nonempty file inventory")
    result = mapping.copy()
    for name in result:
        _check(type(name) is str and _NAME.fullmatch(name) and ".." not in name)
        _component(name)
    return result


def _linux_volume(absolute, mounts):
    found = False
    for record in mounts:
        details, _, tail = record.partition(b" - ")
        fields = details.split()
        _check(len(fields) >= 6 and tail.split(), "Unreadable local mount inventory")
        location = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), fields[4])
        if absolute == location or absolute.startswith(location.rstrip(b"/") + b"/"):
            _check(tail.split()[0] in _LOCAL_FS, "Unsupported or remote filesystem")
            found = True
    _check(found)


def _local_volume(path):
    if os.name == "nt":
        import ctypes
        # Reject mapped network drives, devices and unknown drive types.
        _check(ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6))
    elif sys.platform == "linux":
        # Read only the kernel's mount list. Check the containing mount before
        # touching the path, including any nested mount on an individual file.
        with open("/proc/self/mountinfo", "rb") as mounts:
            _linux_volume(os.fsencode(path), mounts)
    else:
        _check(False, "Local volume checks require Windows or Linux")


def _path(path):
    _check(isinstance(path, Path))
    _check(not str(path).startswith(("\\", "//")))
    if os.name == "nt":
        _check(not path.drive or path.is_absolute())
    absolute = path.absolute()
    _check(absolute.name and not str(absolute).startswith(("\\", "//")))
    for part in absolute.parts[1:]:
        _component(part)
    _local_volume(absolute)
    return absolute


def _plain(info):
    # Windows device, reparse, offline or recall-on-access placeholders.
    _check(not (getattr(info, "st_file_attributes", 0) & 0x441440))
    _check(info.st_ino != 0)
    return info.st_dev, info.st_ino


def _check_streams(path, *, folder=False):
    """A plain Windows filename can still carry extra named data streams."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class Stream(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", ctypes.c_wchar * (260 + 36))]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    first = kernel.FindFirstStreamW
    first.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(Stream), wintypes.DWORD]
    first.restype = wintypes.HANDLE
    following = kernel.FindNextStreamW
    following.argtypes = [wintypes.HANDLE, ctypes.POINTER(Stream)]
    close = kernel.FindClose
    close.argtypes = [wintypes.HANDLE]
    stream = Stream()
    handle = first(str(path), 0, ctypes.byref(stream), 0)
    end_of_list = 38  # ERROR_HANDLE_EOF
    if handle == wintypes.HANDLE(-1).value:
        _check(folder and ctypes.get_last_error() == end_of_list, "Cannot verify local data streams")
        return
    try:
        _check(not folder and stream.name == "::$DATA", "Unexpected local data stream")
        _check(not following(handle, ctypes.byref(stream)) and ctypes.get_last_error() == end_of_list,
               "Unexpected or unreadable local data stream")
    finally:
        close(handle)


def _scratch_permissions(info, uid):
    # A user or root must own each ancestor. Shared /tmp needs the sticky
    # bit so a different user cannot substitute a newly created child.
    _check(info.st_uid in (0, uid), "Untrusted temporary directory owner")
    _check(not (info.st_mode & 0o022) or info.st_mode & stat.S_ISVTX,
           "Unprotected shared temporary directory")


def _chain(folder, *, scratch=False):
    identities = []
    for parent in (*reversed(folder.parents), folder):
        info = os.lstat(parent)
        _check(stat.S_ISDIR(info.st_mode))
        identities.append(_plain(info))
        if scratch and os.name == "posix":
            _scratch_permissions(info, os.geteuid())
    return identities


def temp_parent() -> Path:
    """Validate one local scratch parent without probing candidate directories."""
    with _redact():
        choice = os.getenv("TMPDIR") or os.getenv("TEMP") or os.getenv("TMP")
        if not choice and sys.platform == "linux":
            choice = "/tmp"
        _check(choice and Path(choice).is_absolute(), "Expected an absolute local temporary directory")
        parent = _path(Path(choice))
        _chain(parent, scratch=True)
        _check_streams(parent, folder=True)
        _check(os.access(parent, os.W_OK | os.X_OK), "Local temporary directory is unavailable")
        return parent


def _stamp(info, limit):
    _check(type(limit) is int and limit > 0, "Invalid file size limit")
    _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    _check(0 < info.st_size <= limit, "File empty or larger than allowed")
    # Windows reports different creation times for a pathname and a handle.
    change_time = info.st_ctime_ns if os.name != "nt" else None
    return _plain(info), info.st_size, info.st_mtime_ns, change_time


def _leaf(path, limit):
    stamp = _stamp(os.lstat(path), limit)
    _check_streams(path)
    return stamp


def _consume(path, limit, sink, expected=None):
    parents = _chain(path.parent)
    before = _leaf(path, limit)
    _check(expected is None or expected == before)
    flags = os.O_RDONLY | _BINARY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        _check(_stamp(os.fstat(fd), limit) == before)
        total = 0
        while chunk := os.read(fd, min(_CHUNK, before[1] - total + 1)):
            total += len(chunk)
            _check(total <= before[1])
            sink(chunk)
        _check(total == before[1] and _stamp(os.fstat(fd), limit) == before)
    finally:
        os.close(fd)
    _check(_chain(path.parent) == parents and _leaf(path, limit) == before)
    return total


def read_file(path: Path, limit: int) -> bytes:
    """Read one bounded, nonempty file after checking the entire path."""
    with _redact():
        data = bytearray()
        _consume(_path(path), limit, data.extend)
        return bytes(data)


def file_record(path: Path, limit: int) -> dict:
    """Compute a bounded streaming record without retaining the file contents."""
    with _redact():
        digest = hashlib.sha256()
        length = _consume(_path(path), limit, digest.update)
        return {"bytes": length, "sha256": digest.hexdigest()}


def _inventory(folder, limits):
    parents = _chain(folder)
    _check_streams(folder, folder=True)
    remaining = set(limits)
    with os.scandir(folder) as entries:
        for entry in entries:
            _check(entry.name in remaining, "Unexpected directory entry")
            remaining.remove(entry.name)
    _check(not remaining, "Missing directory entry")
    records = {}
    for name, limit in limits.items():
        path = _path(folder / name)
        records[name] = _leaf(path, limit)
    return parents, records


def read_set(folder: Path, limits: dict[str, int]) -> dict[str, bytes]:
    """Check all members before opening any, then recheck the complete inventory."""
    with _redact():
        limits = _names(limits)
        folder = _path(folder)
        snapshot = _inventory(folder, limits)
        result = {}
        for name, limit in limits.items():
            data = bytearray()
            _consume(folder / name, limit, data.extend, snapshot[1][name])
            result[name] = bytes(data)
        _check(_inventory(folder, limits) == snapshot)
        return result


def separate_output(destination: Path, *sources: Path) -> None:
    """Reject alternate names for input directories, including short names on Windows."""
    with _redact():
        parents = _chain(_path(destination).parent)
        for folder in sources:
            identity = _chain(_path(folder))[-1]
            _check(identity not in parents, "Use a separate output directory")


def write_set(folder: Path, files: dict[str, bytes]) -> None:
    """Create new output exclusively. Any failure leaves partial evidence intact."""
    with _redact():
        files = _names(files)
        _check(all(type(data) is bytes and data for data in files.values()))
        folder = _path(folder)
        parents = _chain(folder.parent)
        folder.mkdir(mode=0o700)
        created = _chain(folder)
        _check(created[:-1] == parents)
        for name, data in files.items():
            path = folder / name
            _check(_chain(folder) == created)
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _BINARY | _NOFOLLOW, 0o600)
            try:
                _check(os.write(fd, data) == len(data), "Incomplete local output")
                os.fsync(fd)
            finally:
                os.close(fd)
            _check(read_file(path, len(data)) == data, "Local readback mismatch")
        limits = {name: len(data) for name, data in files.items()}
        _check(read_set(folder, limits) == files and _chain(folder) == created,
               "Final output verification failed")
