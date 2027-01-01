# Trona Rescue 0.1.0

**Can I get back the same files from my backup?** Phase 1 answers that question on a computer. It takes an existing offline snapshot as input. Recovery always goes into a new folder. It cannot acquire a snapshot from a tablet, flash partitions, repair a filesystem or tell you an update is safe.

The example works without a tablet, special drivers, administrator rights or network access. The private checks target one 32 GB KFTRWI layout from [experiment AB42](results.md). Other layouts and versions may stop even if they work on their own hardware.

## Try it in a minute

Download the [source archive](https://github.com/rolseley/trona-dual-boot/releases/tag/rescue-v0.1.0). Extract it, open a terminal beside `README.md` and run the following command on Windows or Linux with Python 3.11 or newer. Use `python3` if necessary. Only the standard library is needed.

```sh
python -B -m trona rescue demo
```

Look for `Verified example restored`. The demo compares the restored bytes with the originals, changes one byte in a separate sample and confirms that the damage stops the next backup. It removes its temporary files. The example contains 666 bytes across seven invented files, plus small records. It has no real partition structures.

To keep the files and inspect each step, use three **new** folder names. Run one command at a time and stop on any error.

```sh
python -B -m trona rescue example source
python -B -m trona rescue verify source --stage source
python -B -m trona rescue backup source backup
python -B -m trona rescue verify backup --stage backup
python -B -m trona rescue restore-copy backup restored
python -B -m trona rescue verify restored --stage restored --json
```

The final result should say `"mode": "example"`, `"stage": "restored"` and `"scope": "offline-files-only"`. The example only accepts its exact built-in record. A real case cannot run in example mode.

## What counts as a backup

Each folder has exactly the files required by its stage. The names are case-sensitive.

| Stage | Required contents |
| --- | --- |
| `source` | `reference.json` and the seven files below |
| `backup` | All source files plus `backup.json` |
| `restored` | All backup files plus `restored.json` |

Rescue first checks the structure, available space and hashes of the source. It creates a new directory, marks it as pending, streams and hashes each file again while copying, flushes it and reopens the destination files for an independent readback. Only after these checks does it publish the final receipt. Large copies show separate verify, copy and readback percentages. The structural inspection before the percentages can also take time.

The receipts bind the stage, reference digest and file byte count. The restored receipt also binds the backup receipt. These deterministic records carry no signature and cannot tell you who made the copy. Run `verify` with the expected stage and a trusted pin before relying on any private copy. The [Installer simulator](offline-tools.md) uses a separate format. A Rescue receipt cannot approve an installation.

| Symptom | What to do |
| --- | --- |
| `STOP` or interruption | Keep the original and the incomplete output separate. Investigate before trying again in a fresh directory. |
| A `.pending` file, missing receipt or extra file | Treat the folder as incomplete. Never rename a receipt to make it pass. |
| Wrong pin, size, UUID or hash | Compare the case with the independent record for that specific unit and snapshot. Do not generate a replacement pin from suspect files. |
| Journal recovery required | Preserve the snapshot. A clean-looking state field can coexist with a pending journal. Rescue refuses to replay or modify it. |
| Path, disk or permissions error | Check the local volume, free space, file limits and permissions. Close software that modifies these folders. |

Success returns exit code 0. A failed check returns 1, an argument error 2 and a handled keyboard interrupt 130. `--json` suppresses progress and prints a summary on success. Failures go to standard error. Keep records, pins, command history and backups private.

## Private snapshot requirements

This section describes the **input contract** for researchers who already have a trusted, coherent offline capture and independent evidence. The public download includes neither. If you have only a tablet, an old boot image or an unrelated backup, stop at the example.

Use private, idle local directories outside the source tree. No other writers, shared parents, synchronization tools, devices, aliases, links, mapped drives or network folders. Use local NTFS on Windows or a local filesystem such as ext4 on Linux with large files, hard links and directory sync. Other volumes may fail late. The tool checks paths and file identities, but assumes a trusted computer and storage. Windows provides no portable directory sync. A readback cannot guarantee survival of power loss.

Allow **at least 32 GB free for each new folder**, about 94 GB total for source, backup and restored copy together, plus working room. The preflight reserves another 64 MiB above the output byte count. Copies on one disk are useful for rehearsal but share the same failure risk. Preserve an independent copy on separate storage. Treat all images as confidential, including unallocated space, identifiers and Android user data. Rescue provides no encryption.

| File | AB42 bytes | What is checked |
| --- | ---: | --- |
| `gpt_primary.bin` | 17,408 | Protective MBR, primary GPT header and table |
| `gpt_backup.bin` | 16,896 | Secondary table and header, both CRCs and agreement |
| `boot.bin` | 33,554,432 | Full p16, selector, prepared device tree, embedded early verifier and payload records |
| `recovery.bin` | 42,958,848 | Full p17 hash and matching Omarchy check |
| `shared.bin` | 31,058,804,224 | All p18 bytes, including the seven trailing sectors, plus the ext4 checks below |
| `guard.bin` | 13,414 | Omarchy update check with the boot and recovery hashes |
| `checks.bin` | 19,910 | Omarchy file inventory with the guard hash |

Together these files contain 31,135,385,132 bytes. They cover the dual-boot set. **They exclude the contents of partitions 1–15 and other hardware storage areas.** This is insufficient for whole-device disaster recovery.

Rescue checks the partition map and shared ext4 superblock, then reads 11 fixed paths without mounting the image. These include the two Omarchy checks, Android system, vendor and persistent data, plus a kernel, initial RAM disk and command line for each OS. It compares sizes, selected metadata and file digests, including both standalone copies of the Omarchy checks. It inspects the Android data image header and UUID. It does not execute files or perform a complete filesystem check. Metadata checksums beyond the shared superblock, every directory lookup and the bootability of either OS remain unverified.

### How to supply a trusted reference

The reference must come from an independent record of the same offline observation. A matching hash proves equality with that record. It cannot establish when or how a capture was made. Do not let the copy you want to test supply its own trust anchor.

Use exactly these top-level fields in `reference.json`. See [the validator](../trona/rescue.py), [the layout constants](../trona/contract.py) and [the fixed paths](../trona/rescue_ext4.py) for exact keys and sizes. The [record tests](../tests/test_rescue.py) contain an invented schema example. Its placeholders are deliberately unusable as a backup.

| Field | Required value |
| --- | --- |
| `schema`, `mode`, `model`, `offline` | `trona-rescue-1`, `AB42`, `KFTRWI` and JSON boolean `true` |
| `layout` | Exact `LAYOUT` object in the contract, with sector counts as integers |
| `unit` | SHA-256 of the five length-prefixed raw device-tree values described below |
| `snapshot` | Distinct SHA-256 identifying the independent capture record for this observation |
| `filesystem`, `profile_id` | Distinct p18 and Android data filesystem UUIDs as 32 lowercase hex digits each, no dashes |
| `files` | Seven roles from the table, omitting `.bin`, each mapped to an object with integer `bytes` and lowercase `sha256` |
| `inside` | All 11 absolute path keys in `FILES` mapped to the same kind of byte and digest records |

For `unit`, concatenate the raw values in the prepared boot tree in this order. Prefix **each** with its length as a four-byte big-endian unsigned integer. Preserve any trailing NUL bytes.

1. Root property `compatible`
2. `/idme/serial` property `value`
3. `/idme/board_id` property `value`
4. `/chosen` property `atag,devinfo`
5. `/chosen` property `atag,videolfb-lcmname`

The GPT disk GUID alone can be zero. The tree fingerprint links the selector to the reference. Trust in which device produced the remaining files still comes from the independently pinned record.

Encode the reference with `contract.encode` using sorted keys, compact JSON, ASCII escaping and a single final LF. Limit it to 128 KiB. Keep a separate trusted SHA-256 of those exact bytes. For a private case append `--pin` followed by those 64 lowercase hex digits to **every** verify, backup and restore-copy command. Omit the example generation command. No acquisition utility is included.

## What was tested

The public tests use invented data and injected failures. Run `python -B -m unittest discover -s tests -v`. Tests cover altered bytes, wrong stages, interrupted copies, insufficient space, short writes, path aliases, GPT damage and ext4 inconsistencies. Platform-specific tests can skip.

A separate full-size rehearsal used synthetic partition data, an ext4 filesystem and inert payloads. We also checked archived selector and partition-map evidence separately. No current whole AB42 snapshot was captured, no tablet was restored and no update was tested. The next hardware milestone requires a separate, read-only capture plan and approval.
