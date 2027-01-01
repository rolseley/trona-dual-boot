"""Read a fixed set of AB42 files from a pinned, offline p18 byte stream.

The caller independently checks the unit, filesystem UUID and entire partition
digest. This is a bounded cross-check of selected paths, allocation and content.
It cannot establish general filesystem health, kernel lookup behavior, metadata
checksums beyond the superblock, or whether the systems will boot.
"""

import hashlib
import struct

from . import contract, rescue_layout
from .contract import need


_GUARD = "/usr/local/sbin/trona-update-check"
_CHECKS = "/usr/share/trona-platform/files.json"
_PROFILE = "/.lineage18/data-ab36.ext4"
_PAYLOADS = "/.trona-selector/payloads-v1/"
FILES = {
    _GUARD: 13414,
    _CHECKS: 19910,
    "/.lineage18/system-test21.img": contract.SIZES["system"],
    "/.lineage18/vendor-ab39-connection.img": contract.SIZES["vendor"],
    _PROFILE: contract.SIZES["profile"],
    _PAYLOADS + "omarchy/Image": 31_158_784,
    _PAYLOADS + "omarchy/initrd": 1_870_820,
    _PAYLOADS + "omarchy/cmdline": 201,
    _PAYLOADS + "lineage/Image-ab25-lcm23-control": 36_753_408,
    _PAYLOADS + "lineage/initrd": 946_318,
    _PAYLOADS + "lineage/cmdline": 160,
}

# check_shared verifies this single geometry and excludes journal replay.
_BLOCK = 4096
_BLOCKS = contract.LAYOUT["shared"][1] * contract.LAYOUT["sector_bytes"] // _BLOCK
_GROUPS = (_BLOCKS + 32767) // 32768
_FIRST_DATA = 1 + (_GROUPS * 64 + _BLOCK - 1) // _BLOCK
_ZERO = bytes(1 << 20)
_INDEX = 0x1000
_EXTENTS = 0x80000


def _u16(data, pos):
    return struct.unpack_from("<H", data, pos)[0]


def _u32(data, pos):
    return struct.unpack_from("<I", data, pos)[0]


class _Reader:
    def __init__(self, read_at, profile_id):
        self.read_at = read_at
        self.profile_id = profile_id
        prefix = self.blocks(0)
        rescue_layout.check_shared(prefix, prefix[1128:1144].hex())
        self.descriptors = self.blocks(1, _FIRST_DATA - 1)
        self.groups = {}
        self.inodes = set()
        self.used = bytearray(_BLOCKS)
        self.reserve(0, _FIRST_DATA + _u16(prefix, 1024 + 206))
        self.nodes_left = 512
        self.ranges_left = 32768

    def blocks(self, start, count=1):
        need(0 < count <= 256 and 0 <= start <= _BLOCKS - count, "Invalid ext4 read bounds")
        data = self.read_at(start * _BLOCK, count * _BLOCK)
        need(type(data) is bytes and len(data) == count * _BLOCK, "Incomplete ext4 read")
        return data

    def reserve(self, start, count):
        need(0 <= start <= _BLOCKS - count and not any(self.used[start:start + count]),
             "Overlapping or invalid ext4 blocks")
        self.used[start:start + count] = b"\x01" * count

    def group(self, number):
        if number not in self.groups:
            d = self.descriptors[number * 64:number * 64 + 64]
            blocks, inodes, table = (_u32(d, k) | (_u32(d, k + 32) << 32) for k in (0, 4, 8))
            self.reserve(blocks, 1)
            self.reserve(inodes, 1)
            self.reserve(table, 8192 * 256 // _BLOCK)
            self.groups[number] = (_u16(d, 18), int.from_bytes(self.blocks(blocks), "little"),
                                   self.blocks(inodes), table)
        return self.groups[number]

    def allocate(self, start, count):
        """Check each referenced run once against the on-disk allocation bitmaps."""
        self.reserve(start, count)
        while count:
            group, bit = divmod(start, 32768)
            flags, bitmap, _, _ = self.group(group)
            length = min(count, 32768 - bit)
            mask = (1 << length) - 1
            need(not flags & 2 and (bitmap >> bit) & mask == mask, "Unallocated ext4 blocks")
            start += length
            count -= length

    def inode(self, number):
        need((number == 2 or 11 <= number <= _GROUPS * 8192) and number not in self.inodes,
             "Invalid or repeated ext4 inode")
        self.inodes.add(number)
        group, index = divmod(number - 1, 8192)
        flags, _, bitmap, table = self.group(group)
        need(not flags & 1 and bitmap[index // 8] & (1 << (index % 8)), "Unallocated ext4 inode")
        block, slot = divmod(index, 16)
        node = self.blocks(table + block)[slot * 256:(slot + 1) * 256]
        flags = _u32(node, 32)
        # Extent format only. Exclude inline, encrypted and compressed contents.
        need(not _u32(node, 20) and _u16(node, 26) and flags & _EXTENTS
             and not flags & ~(_EXTENTS | _INDEX | 0xf8), "Unsupported or deleted ext4 inode")
        return node, _u32(node, 4) | (_u32(node, 108) << 32)

    def extents(self, data, depth, limit):
        magic, count, capacity, actual = struct.unpack_from("<4H", data)
        need(magic == 0xf30a and actual == depth <= 2 and capacity == (len(data) - 12) // 12
             and count <= capacity and (count or (not depth and len(data) == 60)),
             "Invalid ext4 extent header")
        previous = 0
        for i in range(count):
            pos = (i + 1) * 12
            logical = _u32(data, pos)
            need(previous <= logical < limit, "Unordered ext4 extents")
            if depth:
                self.nodes_left -= 1
                need(self.nodes_left >= 0, "Excessive ext4 extent tree")
                block = _u32(data, pos + 4) | (_u16(data, pos + 8) << 32)
                self.allocate(block, 1)
                end = _u32(data, pos + 12) if i + 1 < count else limit
                need(logical < end <= limit, "Invalid ext4 index bounds")
                child = self.blocks(block)
                need(_u32(child, 12) == logical, "Invalid ext4 index key")
                yield from self.extents(child, depth - 1, end)
                previous = end
            else:
                self.ranges_left -= 1
                length, high, low = struct.unpack_from("<HHI", data, pos + 4)
                # The exact value 32768 denotes an initialized run of 32768 blocks.
                need(self.ranges_left >= 0 and 1 <= length <= 32768 and logical + length <= limit,
                     "Invalid, excessive or unwritten ext4 extent")
                physical = low | (high << 32)
                self.allocate(physical, length)
                yield logical, physical, length
                previous = logical + length

    def runs(self, node, size, sparse=False):
        end = (size + _BLOCK - 1) // _BLOCK
        cursor = 0
        mapped = 0
        for logical, physical, count in self.extents(node[40:100], _u16(node, 46), end):
            if logical != cursor:
                need(sparse, "Hole in ext4 directory or check file")
                yield None, logical - cursor
            yield physical, count
            mapped += count
            cursor = logical + count
        if cursor < end:
            need(sparse, "Truncated ext4 directory or check file")
            yield None, end - cursor
        # i_blocks may also include external extent nodes and attribute blocks.
        sectors = _u32(node, 28) | (_u16(node, 116) << 32)
        need(mapped * 8 <= sectors <= _BLOCKS * 8, "Invalid ext4 allocated size")

    def check_file(self, number, path, record):
        node, size = self.inode(number)
        mode = {_GUARD: 0o775, _CHECKS: 0o644}.get(path, 0o400 if path.startswith(_PAYLOADS) else 0o600)
        need(size == record["bytes"] and _u16(node, 0) == (0o100000 | mode) and _u16(node, 26) == 1
             and not _u32(node, 32) & _INDEX and not any(_u16(node, k) for k in (2, 24, 120, 122)),
             "Unexpected ext4 file identity, mode or size")
        digest = hashlib.sha256()
        remaining = size
        for physical, count in self.runs(node, size, sparse=path not in (_GUARD, _CHECKS)):
            for offset in range(0, count, 256):
                length = min(256, count - offset)
                data = _ZERO if physical is None else self.blocks(physical + offset, length)
                if remaining == size and path == _PROFILE and self.profile_id is not None:
                    need(physical is not None and data[1080:1084] == b"\x53\xef\x01\x00"
                         and not _u32(data, 1120) & 4 and any(data[1128:1144])
                         and data[1128:1144].hex() == self.profile_id,
                         "Invalid, dirty or mismatched Lineage profile")
                amount = min(remaining, length * _BLOCK)
                digest.update(data[:amount])
                remaining -= amount
        need(not remaining and digest.hexdigest() == record["sha256"], "Shared file digest mismatch")

    def directory(self, number, parent, wanted, records):
        node, size = self.inode(number)
        need(_u16(node, 0) >> 12 == 4 and 0 < size <= 4 << 20 and size % _BLOCK == 0,
             "Invalid or oversized ext4 directory")
        blocks = [start + i for start, count in self.runs(node, size) for i in range(count)]
        first = self.blocks(blocks[0])
        indexed = _u32(node, 32) & _INDEX
        # A deletion may merge a free slot into the preceding parent entry.
        length = _u16(first, 16)
        need(first[:9] == struct.pack("<IHBBc", number, 12, 1, 2, b".")
             and first[12:22] == struct.pack("<IHBB2s", parent, length, 2, 2, b"..")
             and (length == _BLOCK - 12 if indexed else 12 <= length <= _BLOCK - 24 and not length % 4),
             "Wrong ext4 directory parent")
        leaves = self.indexed_leaves(first, blocks) if indexed else range(len(blocks))
        found = {}
        for i in leaves:
            data = self.blocks(blocks[i]) if i else first
            for name, child, kind in _names(data, 0 if i else 12 + length):
                if name in wanted:
                    need(name not in found and kind == (2 if isinstance(wanted[name], dict) else 1),
                         "Duplicate or unexpected ext4 path")
                    found[name] = child
        need(found.keys() == wanted.keys(), "Missing shared file or directory")
        for name, child in found.items():
            path = wanted[name]
            if isinstance(path, dict):
                self.directory(child, number, path, records)
            else:
                self.check_file(child, path, records[path])

    def indexed_leaves(self, root, blocks):
        """Follow reachable htree leaves. Never search index padding for names."""
        need(not _u32(root, 24) and root[28] <= 5 and root[29] == 8 and root[30] <= 1
             and not root[31], "Unsupported ext4 directory index")
        seen = {0}

        def walk(data, pos, depth):
            limit, count = struct.unpack_from("<HH", data, pos)
            need(limit == (_BLOCK - pos - 8) // 8 and 0 < count <= limit, "Invalid directory index")
            for i in range(count):
                index = _u32(data, pos + 8 * i + 4)
                need(index < len(blocks) and index not in seen, "Invalid directory index reference")
                seen.add(index)
                if depth:
                    child = self.blocks(blocks[index])
                    need(child[:8] == struct.pack("<IHBB", 0, _BLOCK, 0, 0), "Invalid index node")
                    yield from walk(child, 8, depth - 1)
                else:
                    yield index

        yield from walk(root, 32, root[30])
        need(len(seen) == len(blocks), "Unreachable ext4 directory block")


def _names(data, pos):
    end = _BLOCK - 12  # metadata_csum directory tail
    while pos < end:
        child, length, size, kind = struct.unpack_from("<IHBB", data, pos)
        need(length >= max(12, 8 + size) and length % 4 == 0 and pos + length <= end,
             "Invalid ext4 directory entry")
        if child:
            name = data[pos + 8:pos + 8 + size]
            need(name not in (b"", b".", b"..") and b"/" not in name and b"\x00" not in name,
                 "Invalid ext4 filename")
            yield name, child, kind
        pos += length
    need(data[end:end + 8] == struct.pack("<IHBB", 0, 12, 0, 0xde), "Missing ext4 directory tail")


def _check_subset(read_at, records, *, profile_id=None):
    wanted = {}
    for path, record in records.items():
        need(path in FILES and record["bytes"] == FILES[path], "Unsupported shared file or length")
        *parents, name = path[1:].encode("ascii").split(b"/")
        cursor = wanted
        for part in parents:
            cursor = cursor.setdefault(part, {})
        cursor[name] = path
    _Reader(read_at, profile_id).directory(2, 2, wanted, records)


def check_files(read_at, records, *, profile_id=None) -> None:
    """Verify all eleven AB42 path records with read_at(offset, length) -> bytes."""
    contract.records(records, FILES)
    _check_subset(read_at, records, profile_id=profile_id)
