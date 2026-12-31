# A charger was present. Was the battery charging?

[Overview](../README.md) · [USB desktop results](results.md#omarchy-and-the-usb-host) · [Report an observation](../CONTRIBUTING.md)

> [!WARNING]
> **Linux charging remains unresolved on our 1441 unit.** A second owner reported a tablet that drained and stopped booting. If charge status is unknown or falling, stop the experiment while you still have power for a normal shutdown. Do not rely on a cable, a desktop battery icon or a single percentage reading.

## Three different observations

| Evidence source | Observation | Limit |
| --- | --- | --- |
| Our Omarchy journal | At 108.164 s the source advertised 5 V / 3 A. The selected input limit was 1.5 A and the log said `charge=off`. The battery module repeatedly failed. | No direct battery-current measurement on this run. The advertised source current and the input limit do not measure current entering the cell. |
| Our LineageOS tests | Android initially shut down seconds after USB removal. Correcting which vendor file early init actually mounted restored the gauge service and unplugged operation. | This establishes a working Android boot on battery. It leaves Linux charging, gauge accuracy and off-state charging open. |
| [Independent owner's report](https://github.com/Cesarus85/omarchy-amazon-fire-hd10/issues/4#issuecomment-8265563304) | A different 1441 unit lacked BAT0 and reported zero battery current on a wall charger. The owner reported deep discharge. | We did not repeat the deep-discharge experiment. No recovery procedure is established here. |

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
- Reports from owners who already have measurements, separating source capability, charge state, current direction and the trend over time. Give the units and the driver's sign convention if known.
- A maintainer review of the correct 1441 data and protection policy before changing support. A profile mismatch alone does not establish which charging parameters are safe.

Do not spoof a pack ID, force charging, substitute a different pack's profile or drain a tablet to reproduce this issue. The serial-login workaround affects the desktop only. No off-state charging behaviour or flat-battery revival method has been verified here.
