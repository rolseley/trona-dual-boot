# What did the tablet actually reach?

[Overview](../README.md) · [Measurements](results.md) · [Report a finding](../CONTRIBUTING.md)

> [!CAUTION]
> **Hardware testing is paused.** Please do not install this setup or repeat a failure. Our `1441` tablet flashed the Amazon logo repeatedly on a charger and later [booted LineageOS at a reported 1%](battery.md#how-lineageos-started-again). Charging in Fastboot remains unproven. [Follow the investigation](https://github.com/rolseley/trona-dual-boot/issues/1).

This guide helps interpret observations from a tablet you already maintain. Use existing evidence. There is no need to recreate a crash, discharge a battery or change a partition to contribute.

**Start with power.** If the battery supply is missing, charge is off or capacity is falling while plugged in, end the experiment while normal shutdown is still possible. Read the [1441 investigation](battery.md). A working USB debugging connection tells you nothing about battery current.

For a guided check, open [Trona Doctor](doctor.md) locally and pick a symptom or supply an existing excerpt from one boot.

## Match the symptom

| What you see | Most useful comparison | What happened here |
| --- | --- | --- |
| Amazon logo or an old menu remains on screen | Compare the last selector event with the first event from the next kernel. Is there a fresh Linux journal or Android kernel trace? | A frozen image hid a running Linux system. Another run stopped before target entry could be established. |
| Menu shows both rows, neither selected | Look for a button-ready event and a visible change after a volume press. | Drawing the first frame worked before keypad input was reliable. |
| `VERIFY FAILED` | Compare the first failed file, size, hash and expected version locally. | The selector could return to the menu after rejecting input. Preserve that rejection instead of bypassing it. |
| `EXECUTE ARMED` | Look for a new kernel banner and a userspace init event. | The text belonged to the old kernel. It could survive the handoff. |
| Linux desktop appears only with a computer | Compare time to service start, session open and Wayland. Separate a wall charger from a USB host. | [The serial login mask](results.md#omarchy-and-the-usb-host) let the desktop start on battery. |
| Android animation starts, then the tablet shuts off | Compare reported capacity, gauge service and the actual vendor file mounted by early init. | The selector verified a new vendor image while Android opened an older one. |
| Setup returns after every restart | Compare the data loop's backing type and a harmless preference across two distinct boots. | An initial RAM seed was recreated every time. A persistent internal file retained setup. |
| Camera appears, then the device resets | Separate discovery, preview and capture. Check the original fault trace and board-specific memory mappings. | [Camera enumeration and preview](results.md#camera-sequence) had different causes. |
| Recovery shows `MTP Enabled` but ADB is missing | Separate USB enumeration, file transfer and the debugging interface. Check whether recovery still holds the previous boot's logs. | A second recovery boot sometimes restored the host connection and also displaced the evidence we needed. We have no general fix for that connection problem. |
| Recovery cannot mount Android partitions | Compare its expected physical partitions with the actual layout. | File-backed Android storage did not match recovery's ordinary expectations. **Never infer that a wipe or format is required from this message alone.** |

## Preserve the first return

The kernel's [ramoops facility](https://docs.kernel.org/admin-guide/ramoops.html) can retain console or crash messages across a restart. A subsequent boot can replace the record. An empty store cannot tell you whether the target kernel ran.

1. Note the last visible change, approximate time from selection, cable state and whether restart was spontaneous or forced.
2. On the first return to recovery, preserve any available evidence privately before restarting recovery for USB access. We used a dedicated copy to removable storage. No capture utility is distributed here.
3. Check that the retained kernel identity and timeline match this attempt. Earlier panic records can survive unrelated experiments.
4. Share a small, manually reviewed summary. Leave raw logs, hardware identifiers and photos off public issues.

A forced reset while a filesystem is writable can lose data. The [timing experiment](lessons.md#the-owners-timing-experiment) describes a historical observation, not a routine recovery method.
