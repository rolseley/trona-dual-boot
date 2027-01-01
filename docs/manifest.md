# Builder and simulator records, version 1

Use the [demo and walkthrough](offline-tools.md) to create complete synthetic records. This page describes the evidence a researcher with an existing archive would need. No original images or identity values are distributed. A stock tablet, an Omarchy-only installation and different partition layouts are unsupported.

## Who supplies what

| Record | Source and purpose |
| --- | --- |
| `reference.json` | An independent review of one baseline, expected outputs, exact inputs and optional evidence pins. Both tools check its digest. |
| `inventory.json` | A separate observation of the baseline and conditions for one snapshot. The simulator requires it. |
| `backup.json` | A separate receipt for verified off-device backup and restore on a copy. The simulator requires it. |
| `manifest.json` | Builder's deterministic description of the proposed change. The simulator compares the entire document to the expected contract. |

Obtain the private reference SHA-256 through a separate trusted channel. Deriving it from unverified files beside a candidate defeats the comparison. A digest binds bytes. It cannot authenticate an author, prove that observations are recent or establish boot safety. All records must describe the same reviewed snapshot. If the device has changed, discard the decision and obtain fresh evidence. Old records replayed together cannot be detected offline.

The public examples embed the exact expected reference. Changing the example, even with a newly calculated digest, fails. For private work, use the following command forms with your own paths and independent reference digest. Run from the source directory. Use a new destination outside the case.

```text
python -B -m trona build CASE DESTINATION --pin DIGEST
python -B -m trona verify-images CASE SYSTEM_FILE VENDOR_FILE --pin DIGEST
python -B -m trona simulate CASE DESTINATION/manifest.json --pin DIGEST --json
```

`build` checks the external image **pins** inside the early verifier. The separate `verify-images` command streams two local, uncompressed regular files and checks their actual lengths and hashes. The simulator reads the manifest and evidence only. It never opens a build's binary outputs or verifies that they still exist. Exit 0 means the requested offline check finished. Exit 1 indicates a stop. Invalid command syntax returns 2. Keep any partial output separate and inspect the failure before trying a fresh directory.

## Record format

Use ASCII JSON with sorted keys, compact separators and exactly one trailing LF, up to 128 KiB per document. [The encoder and checks](../trona/contract.py) define the format. A file record has exactly two fields, `bytes` (positive integer) and `sha256` (64 lowercase hexadecimal digits). Digests cover the raw file. Record maps use role names without filename extensions. No local paths or timestamps belong in the contract.

The reference has exactly the following keys.

| Key | Meaning |
| --- | --- |
| `schema`, `tool`, `model` | `trona-reference-1`, `0.1.0`, `KFTRWI` |
| `mode`, `scenario` | `components` or `replay` with `upgrade`. Built-in `example` also supports `first-install`. |
| `unit` | Digest of the original same-unit tree. Keep it private. |
| `snapshot`, `toolchain` | Digests identifying the independently reviewed baseline receipt and build environment. The compiler is external to this tool. |
| `layout` | Exactly the `LAYOUT` object in the contract. Pairs are start and length in 512-byte sectors. This describes one researched 32 GB layout. |
| `before`, `after` | Maps for `boot`, `guard`, `checks`, `system`, `vendor`, `profile`, `recovery`, `gpt_primary` and `gpt_backup`. Only the synthetic first install omits system, vendor and profile from the starting map. |
| `inputs` | The mode's exact input records. Empty in examples. |
| `evidence` | An object containing `inventory` and `backup`, each the digest of that separate document. Use `null` for historical reconstruction without rehearsal evidence. This makes simulation stop. |

## Private inputs

Supply ordinary files named `ROLE.bin` in `CASE/inputs` with no extra entries. Keep trusted references outside that subdirectory. Input data must already have been acquired and reviewed. Use a private, local, unshared directory. The tool has no acquisition or download step.

| Roles | Contents |
| --- | --- |
| `guard`, `checks` | Previous Omarchy guard and its matching checksum document, as raw bytes. |
| `prior_tree`, `original_tree` | Previous prepared tree and the same unit's original tree, including platform properties. |
| `menu`, `verifier` | Pinned compiled menu and unmodified pre-token early verifier. |
| `token`, `filesystem`, `profile_id` | Eight ASCII marker bytes and two separate lowercase, 32-digit hexadecimal filesystem identifiers without separators or line endings. |
| `omarchy_image`, `omarchy_initrd`, `omarchy_cmdline` | Three existing Omarchy files as consumed by the selector. Command lines include their final LF. |
| `lineage_image`, `lineage_initrd`, `lineage_cmdline` | Existing Lineage wrapper and the two other files copied by the selector. |
| `effective` | Earlier reference wrapper used to check the regions replaced in RAM. |
| Replay only | `boot`, the full previous padded image. |
| Components only | `header`, `kernel`, `outer`, `selector`, `module`, `inner`, `original_init` and `gzip_os`. The menu is supplied once. |

For a previously validated baseline, [components.decompose](../trona/components.py) defines how to separate private templates in memory. The header has its sizes and image ID cleared. The two uncompressed `newc` templates contain ordered metadata and empty slots for replaced files. Inactive historical assets remain opaque. The original host byte in the gzip header is retained. The component build reconstructs and checks the prior image, then generates the target without accepting a whole boot image as an input. An independently pinned target remains mandatory. Different compression library versions can cause a mismatch.

[The independent reader](../trona/hardware.py) checks the Android envelope, ramdisk contents, system and vendor bindings, profile and shared filesystem identities, payload roles and the selector's expected RAM operations. Its checks are specific to this known historical script. It does not execute or evaluate arbitrary shell programs.

## Rehearsal evidence and results

Both evidence documents repeat the reference's `unit`, `snapshot`, `layout` and `before` fields exactly. The backup schema is `trona-backup-1` and requires `external`, `verified` and `restore_on_copy` to be true. Never fill these in without independent proof.

The inventory schema is `trona-inventory-1`. The model requires `mounted`, `dirty`, `links` and `leftovers` to be false and `charging_verified` true. The numeric fields are `battery_percent` (60–100), `free_bytes` on shared storage and `external_free_bytes` available for backups. These are conservative simulation assumptions. [Actual Linux charging remains unresolved](battery.md).

The report separates space for new files, working copies, a backup of the modeled roles and a 4 GiB shared-storage reserve. The 2 GiB Android profile is a separate allocation. Neither free-space figure proves adequate space inside a filesystem image. A whole-device backup would cover more than this small model.

Builder emits `trona-manifest-1` with the reference digest, baseline, target, tool, identities, layout, scenario, input and state records. It also names consumers and lists creation, preservation and change order. The simulator uses short synthetic markers for matching records and changes only its own temporary files. It reports modeled interruption points and rollback outcomes. A blank profile's initial digest stops being useful once Android writes to it. An upgrade must preserve the observed profile for its own snapshot.
