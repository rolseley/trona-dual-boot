# What the selector has to preserve

[Overview](../README.md) · [Evidence](results.md) · [Troubleshooting](diagnosis.md)

We started with a modified tablet that already ran Omarchy and had a working TWRP shortcut. This account begins there. A factory tablet has a different starting point.

## Three storage roles

The labels below describe one observed partition map. **Never infer a write target from a partition number on this page.**

| Observed location | Role | What could go wrong |
| --- | --- | --- |
| Boot, p16 | Small Linux environment, screen, buttons, verification and kernel handoff | Replacing boot with an ordinary ROM image can remove the selector. |
| Recovery, p17 | Existing TWRP, reached with the hardware shortcut | Keeping a recovery image does not guarantee access to every filesystem. |
| Existing Omarchy ext4 filesystem, p18 | Linux system, boot payloads, matching boot checks and Android image files | Both operating systems depend on the health and free space of this filesystem. |

We retained the partition table, original splash and recovery. The selector loads the chosen kernel and initial RAM filesystem into memory, then uses `kexec` to hand over execution. The second kernel inherits state from the first. Its hardware description has to agree with the board and with the memory it can safely use.

### Android inside files

| Android role | Backing | Behaviour |
| --- | --- | --- |
| System | Internal image file | Read-only |
| Vendor | Internal image file | Read-only |
| User data | Separate 2 GiB ext4 file | Writable and persistent |
| Cache | 32 MiB RAM-backed device in the persistence design | Temporary |

A loop device lets a kernel treat a file as a disk. We compared the actual backing files and read-only flags after Android started. A change to a package manifest can pass every file check while early Android still opens an older image. That happened on AB34.

The outer filesystem must accept writes to the user data file. Detaching its visible mount does not stop filesystem bookkeeping or isolate it from privileged Android code. A full data file and a full outer filesystem are different failure modes. Check both. The Android profile here is unencrypted.

## The handoff checklist

We compared a working direct Lineage boot with the menu path. A device tree describes hardware to the kernel. A packaged tree alone can omit information added during a normal boot.

| Compare on the same board | Failure seen in this investigation |
| --- | --- |
| Installed memory, reserved ranges and DRAM controller information | The kernel started with an implausible memory description or stalled before Android init. |
| Board identity and hardware selection | Missing board data stopped a driver. Android could not select the existing `fstab.mt8183` without the expected hardware identity. |
| The final packed tree and RAM filesystem locations | Longer arguments shifted fields. A patch written at previous offsets no longer described the payload correctly. |
| Display panel identity, reserved memory and framebuffer mapping | The old menu remained visible or broke into scrambled text while the new kernel was running. |
| I²C pin modes, sensor responses and platform tables | Cameras disappeared, then enumerated but crashed on preview. See [the camera sequence](results.md#camera-sequence). |

Use the same unit's direct boot as a reference. Never transfer another tablet's identity, calibration, physical addresses or complete device tree. Even this unit's unmodified live tree failed in one handoff experiment.

## Integrity and recovery boundaries

The menu checked launch files and sizes. From AB40 the Android pre-init code checked full system and vendor hashes before using either image and bound the same open files to loop devices. This improved throughput. It also moved detection of **same-size corruption** beyond the menu. A restart may then be necessary. A file digest alone gives no protection against someone who can replace the checker and the expected digest together.

The selector image and two Omarchy integrity files changed together. We saved the previous set off internal storage, checked written bytes before first boot and verified that recovery, partition tables and the existing Android profile still matched expectations. A matched rollback of those files cannot restore user data or undo arbitrary package upgrades.

A verified full backup of the Omarchy filesystem predates the final layout. We have **never demonstrated full-device restoration**. The selector and installation failure tests used ordinary files. Power interruption and arbitrary corrupted storage on real hardware remain untested.

## Updates are a separate experiment

The ordinary Trona ROM installer expects physical targets. Its assumptions differ from the file-backed layout. Omarchy upgrades can also change kernel modules, startup units and the files expected by the boot checks. We have no validated unattended update path.

Before any future update study, establish a current off-device backup, rehearse restoring that exact version on a copy, and test compatibility in isolation. Keep enough space for both the candidate and rollback. A successful desktop boot alone cannot establish update safety.
