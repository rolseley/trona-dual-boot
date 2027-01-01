# Results from one Fire HD 10

[Overview](../README.md) · [Architecture](architecture.md) · [Research diary](lessons.md)

> [!CAUTION]
> **These boot tests predate a startup failure after inactivity.** LineageOS [later started at a reported 1%](battery.md#how-lineageos-started-again). Linux charging remains unresolved and Fastboot charging is unverified. Please do not install this setup or run hardware experiments. [Current status and evidence](https://github.com/rolseley/trona-dual-boot/issues/1)

We used a 32 GB Amazon Fire HD 10 (2021, KFTRWI, codename `trona`) with Omarchy already installed, TWRP 3.7.0_9-0 and an unofficial LineageOS 18.1 build for Android 11. The Android userspace identified itself as `18.1-20261024-UNOFFICIAL-trona`. All results below come from that one tablet or from explicitly labelled host tests. No second hardware variant has been validated.

**Evidence rule.** A selection on screen shows that the menu ran. A successful load shows that the loader accepted a payload. We required a fresh target kernel trace for kernel entry, a distinct userspace marker for init, and an interactive screen or other direct observation for a usable desktop. We kept boot identifiers private and checked them locally to avoid mixing runs.

## What the owner actually tested

| Build | Conditions and observation | Independent check within the project |
| --- | --- | --- |
| AB35 | Lineage reached setup on battery. Disconnecting USB after startup no longer shut the tablet down in this trial. | The same Android boot and gauge process survived an unplug and reconnect. The kernel measured 11.031 seconds disconnected. |
| AB36 | Setup completed offline. Wi-Fi networks appeared. The two-minute screen timeout and setup survived restart. | Distinct boot identities with the same data backing and a 120,000 ms preference. |
| AB38 | On separate cold starts with USB and microSD removed, the splash and menu led to each OS. | Android saw internal eMMC only. The Linux journal records a Wayland session. |
| AB38 | With USB disconnected and rescue card present, normal restarts allowed switching in both directions. The recovery shortcut still worked. | Recovery readback matched the expected boot, recovery, both partition tables and Omarchy checks. |
| AB39 | The owner saw progress percentages and a custom boot animation. Opening Camera restarted the device. | Both camera IDs were already visible. Enumeration alone was insufficient. |
| AB42 | Lineage booted unplugged. After reconnecting USB, both camera previews worked. Normal restart with USB out returned to the menu and Omarchy worked. | The camera trace remained on one Android boot. The rescue card was present throughout this trial. |

The full card-free cold-start matrix was **not repeated on AB42**. A forced power-button reset sometimes started another boot. We used normal software shutdown to establish a cold start.

## Omarchy and the USB host

Every time below is in seconds from **that Omarchy kernel's entry**. The first Wayland session is a journal event. The owner separately checked desktop responsiveness.

| Boot | Desktop service started | First Wayland session | Gap | USB serial login |
| --- | ---: | ---: | ---: | --- |
| AB36, earlier run | Unavailable | 352.258 | Unknown | Baseline |
| AB36, charger comparison | 19.601 | 154.002 | 134.401 | Enabled |
| AB38, cold start on battery | 20.144 | 20.932 | 0.788 | Masked for this boot |

On the second run Linux detected a charger at 108.164 s. The display stayed stuck until a USB host was connected. The selector later appended `systemd.mask=serial-getty@ttyGS0.service` in memory to the checked Omarchy command line. This disabled the USB serial login for that boot. The local terminal, kernel and ramdisk stayed the same.

This is evidence for a useful workaround on this unit. The precise dependency that delayed the two services remains unknown. The [systemd generator documentation](https://man7.org/linux/man-pages/man8/systemd-debug-generator.8.html) explains the scope of the mask. [A separate owner reported similar symptoms](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/issues/4#issuecomment-8265563304).

## Android verification time

AB39 spent nearly the entire interval before the next kernel hashing the two images. AB40 moved the same full checks to Android pre-init, before either image was used. This moved the reads to a faster storage path. It also changed where a corrupted image could stop the boot.

| Build | Verification stage | Full scan (s) | Selection to handoff (s) | Android entry to animation end (s) |
| --- | --- | ---: | ---: | ---: |
| AB39, second boot | Selector | 189.120 | 193.349 | — |
| AB40 | Android pre-init | 16.675 | 4.189 | 36.066 |
| AB41 | Android pre-init | 17.174 | 4.152 | 28.930 |
| AB42 | Android pre-init | 16.966 | 4.220 | 28.356 |

**How to read the numbers**

- AB39 logged the start of system verification at 20.444713 s and the end of vendor verification at 209.564371 s. The difference rounds to 189.120 s.
- AB40 spent 15.058 s on system and 1.617 s on vendor. Full verification ran **11.3 times as fast** as on AB39. This comparison covers only verification.
- AB42's menu accepted input about 2.037 s after the menu started. From the confirmation press, the two measured phases add to **32.576 s**. The 16.966 s scan is already part of the Android phase.
- The kernel clocks restart at handoff. The sum omits the gap between them and the time before confirmation. It is an estimate to animation end. A stopwatch measurement to a responsive desktop could differ.

These are individual observations. They are unsuitable for predicting average boot time on other hardware.

## Camera sequence

1. **AB38** reported zero cameras. Comparing the direct boot with the selector revealed different camera bus pin states.
2. **AB39** restored the camera I²C groups on pins 103–106. Both sensors appeared. Preview still rebooted the device.
3. **AB40** restored the sensor bus on pins 81 and 84. Light and acceleration drivers bound. A rear preview request still preceded a reset.
4. **AB41** restored the audio bus on pins 11 and 12. The expected RT5518 ID returned and four transfer timeouts disappeared. Recovery preserved a fault in `acquire_bwl_ctrl` on the preview thread. The memory bandwidth driver lacked its mapping.
5. **AB42** restored four properties under `/chosen` from the unit's own bootloader-provided tree. The names were `plat_dbg_info,max`, `plat_dbg_info,key`, `plat_dbg_info,size` and `plat_dbg_info,base`. We checked bounds and compared the packed trees. The driver registered two mappings. The owner saw both previews. The trace showed camera 0 open and close, then camera 1 open and close, with services still running on the same boot.

An earlier warning from the image pipeline also appeared during successful previews. The last visible warning alone would have pointed us in the wrong direction. The 151.1-second observation included time outside the previews. We did not record images or claim still capture, video, audio playback or long-term stability.

## Host checks and limits

| Check | Result | What it cannot prove |
| --- | --- | --- |
| AB40 verifier under ARM emulation | 29 cases covering correct files, corruption and read failures | Real eMMC performance |
| AB42 selector with reduced host fixtures | 50 cases through payload copy | Real display, hardware handoff or recovery after a failed handoff |
| AB42 installation rehearsal using files | 12 cases | Survival of power loss on physical storage |
| Two isolated AB42 builds | Eight outputs matched | Compatibility with a second tablet |

These are summarized results. Private traces and board-specific images are excluded, so readers cannot rerun the original package tests from this repository alone. Linux charging, audio interrupt and VPU firmware warnings, Wi-Fi association, Bluetooth pairing, suspend, updates and a complete restore remain open.
