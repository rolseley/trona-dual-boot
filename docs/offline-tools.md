# Rehearse a Trona update offline

**Try the demo first.** A boot image and two Omarchy checks have to agree. Suppose the new guard file is already in place when power fails. The old boot image can still be intact, yet the three files disagree. This demo shows how to spot that state and what a matched rollback would have to restore.

Use a Windows or Linux computer with Python 3.11 or newer and its standard library. No extra packages, admin privileges, tablet, card or network connection are needed to run it. [Download the source ZIP](https://github.com/rolseley/trona-dual-boot/releases/tag/tools-v0.1.0), extract it and open a terminal in the directory containing `README.md`. On Linux, substitute `python3` for `python` if needed.

```sh
python -B -m trona demo
```

The command creates a reference and two evidence records for each scenario, builds sample files, checks the results and runs the simulator. The demo removes its own temporary folders on exit. The two examples use tiny placeholders.

| Scenario | What changes | What rollback leaves |
| --- | --- | --- |
| Upgrade | Guard, checks, then boot | All three return to the previous set. The existing profile stays intact. |
| First install, synthetic only | New system, vendor and blank profile, then the three files | The previous set returns. The new files stay for inspection. Recovery is partial. |

## Keep an example for inspection

Run the following in a fresh source folder. The names `sample` and `result` must be unused. If either exists, choose another name and use it consistently.

```sh
python -B -m trona example upgrade sample
python -B -m trona build sample result
python -B -m trona simulate sample result/manifest.json
python -B -m trona simulate sample result/manifest.json --json
```

The first command creates `reference.json`, `inventory.json` and `backup.json`. Builder writes a new folder containing `boot.bin`, `guard.bin`, `checks.bin` and `manifest.json`. In this example the three binary files contain harmless text. For the other example, use `first-install` and new folder names.

The short report counts modeled outcomes, not crashes on real hardware. For detail, find `interruptions` in the JSON report and look at `install`, then `guard.rename`. Compare the failure just before the change with the observation immediately after it. Look at `boot.write` to see how a short write differs from an intact previous or new image.

| Observation | Interpretation |
| --- | --- |
| `previous` | Original files match. Evidence still needs review before another attempt. |
| `mixed` | Some recognized new files coexist with old ones. Rehearse recovery of the whole set using verified backups. |
| `candidate` | All expected new bytes are present. This says nothing about whether an OS boots. |
| `previous-with-files` | Original boot and checks are present but new payloads remain. |
| `inspect` | Bytes, write completion or backup availability are uncertain. Stop and retain evidence. |

The simulator checks all **seven** nonempty combinations of changes to the three files. It writes, syncs, renames and rereads small temporary files, then classifies possible observations at each step. Failures, directory persistence and lost media are modeled. No machine is power-cycled. The tool has no connection to a tablet, no live mode and no mechanism to run supplied files. It does not repair storage.

## What Builder can reproduce

AB41 and AB42 are consecutive research builds for one previously provisioned KFTRWI. They are project labels, unrelated to Android update slots.

* **Replay** starts with a pinned AB41 boot image and prior Omarchy checks.
* **Components** takes separate kernel, header, menu, keypad module, early verifier, archive templates and other pinned inputs. It reconstructs the baseline, verifies its digest and assembles the new image. The templates preserve historical metadata and inactive assets.
* Both paths prepare the device tree from the unit's own evidence, update the active ramdisks and bind the resulting boot image to both check files. A separate reader unpacks both levels, compares retained entries and reconstructs the image that the selector prepares in memory.
* The expected target is fixed in advance. This is a reproducibility check. Building a new port from upstream sources, compiling the two operating systems and preparing a factory tablet are outside this release.

For this release we compared two private replay runs and two private component runs with archived AB42 files. All four matched the boot image and both checks byte for byte. Historical system and vendor image contents were checked separately. No current restore proof was available for that archive, so a private installation rehearsal stopped at the evidence check. The public demo exercises the full rehearsal with invented records. The public tests also construct small inert ramdisks to exercise packing and rejection cases.

## Limits and privacy

Keep all real inputs, manifests and output files **outside the repository**, in a private local folder with no concurrent writers. They can identify your tablet or contain device-specific data. Use a trusted local temporary directory. Windows drive checks reject reparse points and extra streams, including some download metadata. Linux checks filesystem types and temporary directory permissions. Unusual filesystems, shared folders and arbitrary untrusted archives are unsupported.

A successful simulation checks the proposed record set. It cannot verify the truth or age of a backup, inspect an attached device, certify an output folder, prove power-loss durability or recover personal data. A real build still requires a trusted independent reference. Never use these files as an installation package. Read [the record format](manifest.md), [storage and boot architecture](architecture.md) and [the unresolved charging findings](battery.md).

Run the Python tests from the source directory. The separate Doctor suite uses Node.js.

```sh
python -B -m unittest discover -s tests
node --test tests/doctor.test.cjs
```

For bug reports, share the command name, Python version, operating system, synthetic scenario and short error message. Follow [the reporting guide](../CONTRIBUTING.md). Keep your private records and images local.
