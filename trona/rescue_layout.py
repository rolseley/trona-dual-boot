"""Read-only structure checks for pinned KFTRWI GPT and shared-storage bytes.

The caller binds these files to the unit and snapshot and checks their full
lengths and hashes. Headers alone cannot prove offline capture or consistency.
"""

import re
import struct
import zlib
from uuid import UUID

from .contract import LAYOUT, SIZES, need


_SECTOR = LAYOUT["sector_bytes"]
_LAST = LAYOUT["sectors"] - 1
_BACKUP_TABLE = LAYOUT["sectors"] - SIZES["gpt_backup"] // _SECTOR
_FIRST_USABLE = 64  # The primary region ends at LBA 33. LBAs 34–63 are reserved.
_BASIC_DATA = UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7").bytes_le
_LINUX_DATA = UUID("0fc63daf-8483-4772-8e79-3d69d8477de4").bytes_le
_PARTITIONS = (
    ("kb", 64), ("dkb", 2112), ("keys", 4160), ("misc", 20544), ("lk", 22592),
    ("tee1", 24640), ("tee2", 34880), ("metadata", 45120), ("boot_para", 110656),
    ("nvcfg", 112704), ("spmfw", 129088), ("sspm_1", 131136), ("cam_vpu1", 133184),
    ("cam_vpu2", 163904), ("cam_vpu3", 229440), ("boot", LAYOUT["boot"][0]),
    ("recovery", LAYOUT["recovery"][0]), ("linux-root", LAYOUT["shared"][0]),
)


def _header(header, table, here, other, entries):
    signature, revision, size, crc, reserved = struct.unpack_from("<8sIIII", header)
    need((signature, revision, size, reserved) == (b"EFI PART", 0x10000, 92, 0)
         and not any(header[92:]), "Unsupported GPT header")
    need(zlib.crc32(header[:16] + bytes(4) + header[20:92]) == crc, "Invalid GPT header CRC")
    need(struct.unpack_from("<4Q", header, 24) == (here, other, _FIRST_USABLE, _BACKUP_TABLE - 1)
         and struct.unpack_from("<QII", header, 72) == (entries, 128, 128),
         "Unsupported GPT geometry")
    need(struct.unpack_from("<I", header, 88)[0] == zlib.crc32(table), "Invalid GPT table CRC")
    return header[56:72]


def check_gpt(primary: bytes, secondary: bytes) -> None:
    """Validate both complete GPT regions, including the protective MBR."""
    need(type(primary) is bytes and len(primary) == SIZES["gpt_primary"]
         and type(secondary) is bytes and len(secondary) == SIZES["gpt_backup"],
         "Invalid GPT region size")
    # One protective partition, zeroed CHS and no boot code or hybrid entries.
    mbr = struct.pack("<450xB3xII48x2s", 0xee, 1, _LAST, b"\x55\xaa")
    need(primary[:_SECTOR] == mbr, "Unsupported protective MBR")
    table, backup = primary[2 * _SECTOR:], secondary[:-_SECTOR]
    disk = _header(primary[_SECTOR:2 * _SECTOR], table, 1, _LAST, 2)
    other = _header(secondary[-_SECTOR:], backup, _LAST, 1, _BACKUP_TABLE)
    # Both headers can have a nil disk GUID on this model. Never use it as a unit ID.
    need(disk == other and table == backup, "GPT copies disagree")

    # Every partition occupies its fixed slot up to the next start, inclusively
    # through the last usable LBA for p18. This also excludes gaps and overlaps.
    identifiers = {bytes(16), disk}
    stops = [start for _, start in _PARTITIONS[1:]] + [_BACKUP_TABLE]
    for i, ((name, start), stop) in enumerate(zip(_PARTITIONS, stops)):
        kind, guid, first, last, flags, label = struct.unpack_from("<16s16sQQQ72s", table, i * 128)
        need(kind == (_LINUX_DATA if name == "linux-root" else _BASIC_DATA)
             and guid not in identifiers and (first, last, flags) == (start, stop - 1, 0)
             and label == name.encode("utf-16-le").ljust(72, b"\0"),
             "Unexpected GPT partition, identifier or bounds")
        identifiers.add(guid)
    need(not any(table[len(_PARTITIONS) * 128:]), "Unexpected extra GPT entry")


def _superblock_crc(data):
    # ext4 metadata_csum uses CRC32C, distinct from the GPT CRC32.
    crc = 0xffffffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if crc & 1 else 0)
    return crc


def check_shared(prefix: bytes, uuid: str) -> None:
    """Check the primary ext4 superblock in the first 4096 bytes of p18."""
    need(type(prefix) is bytes and len(prefix) == 4096, "Invalid shared storage prefix")
    sb = prefix[1024:2048]
    need(type(uuid) is str and re.fullmatch("[0-9a-f]{32}", uuid)
         and any(sb[104:120]) and sb[104:120].hex() == uuid, "Shared storage UUID mismatch")
    need(struct.unpack_from("<H", sb, 56)[0] == 0xef53 and struct.unpack_from("<I", sb, 76)[0] == 1
         and sb[373] == 1 and _superblock_crc(sb[:1020]) == struct.unpack_from("<I", sb, 1020)[0],
         "Invalid ext4 superblock or checksum")

    # Check all three feature words. In particular, state=valid alone is
    # insufficient when the journal still needs replay (incompat bit 0x4).
    compat, incompat, read_only = struct.unpack_from("<III", sb, 92)
    need(struct.unpack_from("<H", sb, 58)[0] == 1 and not (incompat & 0x4)
         and not any(sb[232:236]) and not any(sb[404:408]),
         "Shared storage requires recovery or has recorded errors")
    need((compat, incompat, read_only) == (0x3c, 0x2c2, 0x46b)
         and not any(sb[208:224]) and struct.unpack_from("<II", sb, 224) == (8, 0),
         "Unsupported ext4 features or journal")

    # Only complete 4 KiB blocks fit. The partition has seven trailing sectors.
    inodes, blocks, reserved, free, free_inodes = struct.unpack_from("<5I", sb)
    groups = (blocks + 32767) // 32768
    need(blocks == LAYOUT["shared"][1] * _SECTOR // 4096
         and not any(sb[336:348])  # High words of total, reserved and free block counts.
         and max(reserved, free) <= blocks and free_inodes <= inodes == groups * 8192
         and struct.unpack_from("<6I", sb, 20) == (0, 2, 2, 32768, 32768, 8192)
         and struct.unpack_from("<HH", sb, 88) == (256, 0)
         and struct.unpack_from("<H", sb, 254)[0] == 64, "Unsupported ext4 geometry")
