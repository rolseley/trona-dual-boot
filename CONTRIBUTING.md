# Contributing observations

We welcome results from other Trona owners, especially evidence that disagrees with this report. A useful observation can come from an existing Linux installation. You do not need to install dual boot or repeat a failure.

## Three useful comparisons

1. **Charging.** Does Linux expose a battery supply and report charging? Is there a measured battery current or a capacity trend? Include units and the meaning of the sign if known. Stop early if charging is uncertain.
2. **USB-dependent login.** Does an existing journal show when the desktop service started and when a real Wayland session opened? A charger and a computer provide different evidence.
3. **Hardware handoff.** Does a working direct boot expose a hardware property that a failing menu boot lacks? Property names and presence or absence are enough. Keep values private.

## Share a summary

[Trona Doctor](docs/doctor.md) can prepare an optional Markdown summary offline. Review it before posting and remove any measurements or categories you prefer to keep private. Leave synthetic examples out of hardware reports.

Use the [observation template](.github/ISSUE_TEMPLATE/observation.md) in a [new issue](https://github.com/rolseley/trona-dual-boot/issues/new/choose). Report only what you already know. Mark other fields unknown. Separate what you saw, what a log measured and what you think explains it.

**Everything posted in a public issue may be copied.** Omit serials, full product identifiers, boot IDs, UUIDs, addresses, account names, networks, local paths and precise timestamps. Use relative seconds and labels such as “boot A” and “boot B”. For the battery family, share only a known four-character prefix if comfortable.

Keep raw logs, complete command lines, device trees, private backups, photographs, firmware and boot images off the issue tracker. A summary is enough. Never run down a battery, deliberately crash a working tablet or modify storage to answer a question here.

## Scope of this repository

This research archive contains original explanations, selected measurements, an offline diagnostic tool and an observation form. It does not redistribute the upstream operating systems, their artwork or any tablet-specific package. The [overview](README.md#credits) links to the original projects.
