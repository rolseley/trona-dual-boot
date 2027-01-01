# A charger was present. Was the battery charging?

[Overview](../README.md) · [USB desktop results](results.md#omarchy-and-the-usb-host) · [Report an observation](../CONTRIBUTING.md)

> [!CAUTION]
> **Do not install this setup or run hardware experiments until further notice.** Linux charging remains unresolved on our `1441` unit. A connected cable, a desktop icon or a single percentage reading cannot establish that the battery is charging. [Follow the investigation](https://github.com/rolseley/trona-dual-boot/issues/1).

## Startup failure after inactivity

The tablet went unused after the successful dual-boot tests. On the first attempt to use it again, TWRP appeared briefly twice without a visible battery indicator. The screen went black. The dual-boot menu also appeared, then the tablet went dark again. With a charger connected, the Amazon logo flashed for a fraction of a second every 8–10 seconds.

We have no voltage or battery-current reading from this incident. We cannot confirm whether the tablet stayed fully powered off during storage, whether the battery discharged deeply, or whether the two owners encountered the same fault. The older Linux journal below predates the failure.

## Earlier evidence and independent report

| Evidence source | Observation | Limit |
| --- | --- | --- |
| Our Omarchy journal | At 108.164 s the source advertised 5 V / 3 A. The selected input limit was 1.5 A and the log said `charge=off`. The battery module repeatedly failed. | No direct battery-current measurement on this run. The advertised source current and the input limit do not measure current entering the cell. |
| Our LineageOS tests | Android initially shut down seconds after USB removal. Correcting which vendor file early init actually mounted restored the gauge service and unplugged operation. | This establishes a working Android boot on battery. It leaves Linux charging, gauge accuracy and off-state charging open. |
| [Independent owner's report](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/issues/4#issuecomment-8265563304) | A different 1441 unit lacked BAT0 and reported zero battery current on a wall charger. The owner reported deep discharge. | We have no comparable measurement for our startup failure or verified recovery procedure. |

## Comparing the profiles

We compared the first four characters of the product family field with the profile IDs and labels in two local hardware descriptions, the original tree and the prepared Android tree. Both mapped the families as follows.

| Family prefix | Firmware label | Evidence from the upstream profile comparison |
| --- | --- | --- |
| `1441` | NVT / ATL | None of the 15 corresponding curves matched the published table. |
| `1456` | SCUD / CosMX | All 15 corresponding curves matched. |

These are firmware labels. We did not open the pack or verify its physical manufacturer. For each of three variants we compared five temperature curves in the same order, a total of 4,500 numeric values. We compared numeric cells rather than text formatting.

The [Linux driver's board check](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/blob/a744f8eec8ddb6f85d942aa59f47dbef01d22d56/drivers/battery/trona_battery.c#L214-L218) in the reviewed revision accepts the `1456` prefix. Its [profile header](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/blob/a744f8eec8ddb6f85d942aa59f47dbef01d22d56/drivers/battery/trona_battery_profile.h#L1-L9) identifies the CosMX set. This is a plausible explanation for the module failure. There are also other driver prerequisites. We did not establish the exact loaded binary and runtime tree on the failed Linux boot.

## What would help

- A visible warning when battery telemetry is absent or charging is disabled, even if a desktop session never opens.
- Existing measurements that distinguish source capability, charge state, current direction and the trend over time. Give the units and the driver's sign convention if known. Please do not run new tests.
- A maintainer review of the correct 1441 data and protection policy before changing support. A profile mismatch alone does not establish which charging parameters are safe.

Do not spoof a pack ID, force charging, substitute a different pack's profile or drain a tablet to reproduce this issue. The serial-login workaround affects the desktop only. No off-state charging behaviour or flat-battery revival method has been verified here.
