# Research diary

[Overview](../README.md) · [Architecture](architecture.md) · [Results](results.md)

The useful question changed from “Will Android start?” to “What is different when the same Android kernel starts through our menu?” A working direct boot gave us a reference for that comparison.

## Direct boot controls

| Experiment | Observation | Decision |
| --- | --- | --- |
| Test 09 | The patched Android kernel left no verified entry or userspace trace. A 289-second panic belonged to an older run. A Linux control reached init through a different file loader. | Verify freshness and the exact loader path before comparing results. |
| Test 10 | The unmodified Android rebuild produced a fresh battery gauge mutex fault at about 287–291 seconds. Seven stack addresses and offsets matched its kernel symbol map. | This proved kernel execution. Userspace init and the effect of the earlier patch remained unproven. |
| Tests 14–15 | The release Lineage kernel ran a diagnostic first process, PID 1. The next test verified the outer filesystem read-only, then failed before opening the images. | The probe used numeric file flags from the wrong architecture. The original error number was missing, so this defect alone cannot explain the entire failure. |
| Tests 16–18 | Correct ARM64 flags allowed the storage checks to progress. Inherited virtual filesystem mounts then interfered with the next init. A clean handoff progressed through the real second-stage init. | Check inherited state at each process boundary. |
| Tests 19–20 | The first root `post-fs` and `post-fs-data` checkpoints were reached in separate bounded runs. The previous reader was restored and checked. | The Test 20 evidence parser initially rejected a valid record. A corrected offline parser reinterpreted the same evidence. There was no new boot. |
| Test 21 | The observer saw Android 11, init, Zygote and SurfaceFlinger. The owner saw animation and returned to recovery. | The observation ended early. It proved neither completed startup nor a crash. |
| Tests 23–24 | An unavailable Keymaster path stopped the framework. After correcting that path, both boot-complete properties and the active Setup Wizard were observed. | Keep this successful direct path as a control for selector experiments. |

## Moving to a standalone selector

- **AB06–14.** Identical builds on two hosts did not guarantee a visible menu. We separated framebuffer drawing, input readiness, payload checks and actual transfer. A loader acknowledgement never counted as target execution.
- **AB15–23.** The Android kernel exposed an incorrect memory description and missing board data. Reusing the entire live tree also failed. We compared the data needed by specific consumers. Omarchy could reach userspace while the menu image remained on screen.
- **AB24–27.** The display trace exposed panel identification failures. Extending the boot arguments also shifted the initial RAM disk fields by 12 bytes. The old patch positions were wrong. Check the final serialized tree after every change, including changes to unrelated strings.
- **AB29–33.** The experiments addressed slow serial output, DRAM information, the hardware identity used to select `fstab.mt8183`, five reserved regions and a mapped framebuffer. Lineage reached setup with USB connected.
- **AB34–36.** Trace the file actually consumed. AB34 checked a new vendor image while the embedded early init still named the older image. Correcting that binding restored the gauge service and battery operation. A persistent data image retained setup. Wi-Fi scanning worked.
- **AB37–42.** AB37 was a host-only intermediate. AB38 established the standalone cold starts. Later trials reduced boot latency and repaired camera preview. [See the measured results](results.md).

## The owner's timing experiment

After a long wait and display corruption, recovery showed an empty persistent log. The owner changed one thing. On a repeat of AB24, the owner interrupted the run **before** the distortion. This time the log contained 14.7 seconds of target kernel activity.

On a subsequent run the owner used the first visible distortion as the timing cue. The saved trace reached 73.1 seconds and included failed panel identification during display takeover. Some buffered messages continued after the power-key event. The last timestamp does not measure when the key was pressed.

We still cannot say that the glitch erased the first log. We learned that the display could provide a useful timing cue even while its text was stale. Repeated forced shutdowns carry a data-loss risk.

## How we would shorten the investigation

The owner could distinguish a blink, a beep, a normal shutdown, a forced restart and an interactive desktop. The AI assistant compared builds and logs, prepared controlled changes and maintained the evidence trail. At several points a correction from the owner overruled an apparently positive result.

For a new study, we would write the cable-free and card-free acceptance tests first. We would also keep one direct-boot reference, compare the final packed inputs with the files actually mounted, and prepare evidence collection before the first risky boot. One reusable test harness would reduce the number of hand-edited variants.

[Trona Doctor](doctor.md) now checks selected log markers and reports missing evidence offline. It cannot verify the files behind a mount, determine the actual battery current or establish that a tablet is safe to flash.
