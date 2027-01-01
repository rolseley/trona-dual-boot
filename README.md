# Trona dual boot

> [!CAUTION]
> **Do not install this dual-boot setup or run hardware experiments until further notice.** We have paused installation work and live testing. The public tools remain available for offline research on a computer.
>
> After a period of inactivity, our Fire HD 10 (2021, KFTRWI, `1441` variant) repeatedly flashed the Amazon logo on a charger. It later [booted LineageOS 18.1 at a reported 1%](docs/battery.md#how-lineageos-started-again). **Charging in Fastboot is still a theory.** Linux charging remains unresolved. [Another 1441 owner reported a flat battery under Linux](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/issues/4#issuecomment-8265563304). We cannot confirm a common cause.
>
> [Follow the investigation](https://github.com/rolseley/trona-dual-boot/issues/1) · [Read the battery evidence](docs/battery.md)

**Earlier results on one 32 GB tablet.** We powered on without USB or a microSD card, saw the Amazon splash, and chose either Omarchy or LineageOS 18.1 with the tablet's buttons. A normal restart brought the menu back. Volume Down during startup still opened TWRP.

This is unofficial research from **one tablet**. The public tools run on a computer. There is no live installer, ROM, boot image or flashing procedure here.

> [!WARNING]
> Android ran with permissive SELinux and unencrypted data. Keep personal accounts and sensitive data off this build. Ordinary system updates could break the shared boot path. A full storage restore has not been tested.

## Trona Rescue

[**Download Rescue 0.1.0**](https://github.com/rolseley/trona-dual-boot/releases/tag/rescue-v0.1.0) · [Walkthrough, evidence and limits](docs/rescue.md)

Try a backup and restore on your computer. Extract the source, open a terminal in the folder containing this README and run this with Python 3.11 or newer on Windows or Linux. Use `python3` on Linux if needed.

```sh
python -B -m trona rescue demo
```

Rescue copies a tiny invented snapshot, verifies it, restores it into a new folder and detects a damaged copy. For private research it can also check an existing offline AB42 snapshot against a separate trusted record. You need to supply that evidence yourself. **Rescue never connects to or restores a tablet.**

## Trona Doctor

[**Get Trona Doctor 0.1.0**](trona-doctor.html) · [Instructions and example](docs/doctor.md)

Click **Download raw file** on GitHub, then open the saved HTML file in a browser. Try **Omarchy delay** to see how a tablet can detect a charger while charging is disabled. You can also paste one boot log or select symptoms without a log. The tool works offline and prepares a summary you can review before sharing. It has no connection to the tablet.

## Trona Builder and Installer simulator

[**Download the source**](https://github.com/rolseley/trona-dual-boot/releases/tag/tools-v0.1.0) · [Walkthrough and limits](docs/offline-tools.md) · [Evidence format](docs/manifest.md)

Try both tools without a tablet. Extract the source, open a terminal in the folder containing this README and run the following command with Python 3.11 or newer. On Linux use `python3` if needed.

```sh
python -B -m trona demo
```

Builder creates two tiny examples. The simulator shows which files change, what survives an interruption and why restoring only the boot image can leave the two Omarchy checks out of sync. The private reconstruction mode needs historical components and separately verified hashes. No tablet files are included.

## What worked

| Test on the tablet | Result | Limit |
| --- | --- | --- |
| Cold start, no cable or card | Omarchy desktop and LineageOS lock screen or desktop on separate starts | Tested on AB38 |
| Normal restart | Both directions through the menu, using Volume to select and Power to confirm | Rescue card present for the two-way check |
| Android persistence | Setup and a two-minute screen timeout survived distinct boots | Dedicated 2 GiB data image |
| Linux startup on battery | First Wayland session at 20.932 s from Linux entry | USB serial login disabled for that boot |
| Android hardware | Wi-Fi networks visible, Bluetooth on, rear and front previews worked | AB42 previews with the rescue card inserted and USB logging. Photos, video and pairing untested |

AB numbers identify experiments. They do not refer to Android update slots. AB38 is the strongest standalone test. AB42 is the latest build we tested on both systems.

## How it works

```mermaid
flowchart TD
    A["Power on · Amazon splash"] -->|Normal start| B["Local boot menu"]
    A -->|Volume Down| C["Existing TWRP recovery"]
    B -->|Choose Omarchy| D["Linux kernel and Omarchy desktop"]
    B -->|Choose LineageOS| E["Android kernel and early image checks"]
    E --> F["LineageOS 18.1 · Android 11"]
    D -.->|Restart| A
    F -.->|Restart| A
```

The boot menu loads a new kernel from internal storage. Omarchy keeps its existing filesystem. Android uses files on that filesystem for its system, vendor and persistent data. A computer helped us prepare and observe the experiment. Neither OS needed one to start.

## Where to start

| If you want to… | Read |
| --- | --- |
| Diagnose a frozen logo, missing battery or camera reset | [Symptom guide](docs/diagnosis.md) |
| Understand the storage layout, kernel handoff and recovery limits | [Architecture](docs/architecture.md) |
| Check how the boot tests and timing comparisons were measured | [Results and measurements](docs/results.md) |
| Understand the two battery families | [Charging investigation](docs/battery.md) |
| See what failed and how the human and AI roles differed | [Research diary](docs/lessons.md) |
| Share observations without uploading private logs | [Reporting guide](CONTRIBUTING.md) |

## Credits

The starting points were [Cesarus85’s native Omarchy port](https://github.com/Cesarus85/omarchy-amazon-fire-hd10) and the [unofficial Trona LineageOS 18.1 release](https://github.com/amazon-oss/releases/releases/tag/lineage-18.1-trona-v0.2). [MultiROM](https://github.com/Tasssadar/multirom/wiki/Introduction) documented Android and Linux multiboot years earlier. We studied how to combine these two Trona systems while keeping the existing recovery and partition layout. We make no claim of worldwide priority.

The tablet owner operated the hardware, chose the goals and checked real behaviour. OpenAI Codex assisted with research, implementation, testing and documentation. These results have yet to be reproduced on a second tablet.
