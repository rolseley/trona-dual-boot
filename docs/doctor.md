# Trona Doctor 0.1.0

A single offline page for owners investigating the Fire HD 10 (2021, KFTRWI / Trona). It looks for clues from the [dual-boot study](../README.md) in evidence you already have. No installation, account, tablet access or internet connection is required after download.

> [!WARNING]
> If battery capacity is falling while plugged in or charging is uncertain, stop testing while a normal shutdown is still possible. Use saved observations. Never force charging, drain the battery or recreate a crash for a report. [Why a connected cable can mislead](battery.md)

## Try it in a minute

1. Open [trona-doctor.html](../trona-doctor.html) on GitHub. Click **Download raw file** near the top right of the file. If you see source text, save the file with the exact `.html` extension.
2. Open the saved file in a current desktop browser with JavaScript enabled. It works with the internet disconnected.
3. Choose **Omarchy delay**. This synthetic example shows the desktop service starting at 19.601 s and the Wayland session appearing at 154.002 s. The **134.401 s** gap and the nearby USB link are clues. They cannot establish why login waited. The battery warnings are a separate issue.
4. Try **LineageOS boot** for a different example. The menu and Android use separate clocks. The example reports a 4.220 s handoff interval and 16.966 s of image checks. Neither measures the entire boot.
5. Click **Clear all** before entering your own evidence.

## Check your tablet's symptoms

**Without a log**, expand **Add observations without a log**, choose what you observed and leave everything else unknown. Click **Analyse evidence**. For example, choose **Needed USB host** only if a computer connection made the difference. A wall charger supplies different evidence.

**With a log**, use **Open text file** or paste a short excerpt from one boot. Add any observations for that same case, then click **Analyse evidence**. Opening a file or sample clears earlier observations. Clear the page between cases when pasting. Compare the summaries separately.

This synthetic excerpt works on its own.

```text
# Trona Doctor synthetic example
Model: KFTRWI
productid2: 1441
[  11.400] modprobe: could not insert 'trona_battery': No such device
[ 108.164] Trona USB sink: source=3000 mA/5000 mV, input=1500 mA, charge=off
```

Here the source advertises 3 A, the input limit is 1.5 A and the policy reports charging off. None of those values measures current entering the battery. The family label comes from firmware data. The physical pack and the loaded driver still need independent confirmation.

## What counts as evidence?

| Finding | What Doctor can recognise | What remains unknown |
| --- | --- | --- |
| Battery | Family prefixes 1441 and 1456, missing BAT0, module or service errors, supply and charge flags, Android gauge state | Actual charging, cell health and safe battery profiles |
| Linux desktop | Desktop service, Wayland session, USB link and serial login markers | Touch response and the cause of a delay |
| Android startup | Selector, keypad, verification stages, mount configuration and boot completion property | Whether the display is usable or the log is fresh |
| Camera and drivers | A specific bandwidth fault, missing platform fields, I²C timeouts, audio interrupt and VPU warnings | The exact cause and whether a hardware feature works |
| Storage | Four loop mounts, filesystem and read/write modes, mount failures, filesystem warnings | Backing file identity, free space, persistence and recovery |

**Priority** marks a power or storage concern to check first. **Review** highlights uncertainty, conflicts and possible explanations. **Observed** summarises a marker or owner observation. No result grants clearance to install, upgrade, erase or modify a device.

## Input and timing limits

- Use UTF-8 text up to 4 MiB, 100,000 lines and 65,536 characters per line. Binary journal files, JSON arrays, screenshots and device-tree blobs are unsupported.
- Text can include kernel lines, [journalctl](https://www.freedesktop.org/software/systemd/man/latest/journalctl.html) short-monotonic output, Android property lines or six-column Linux mount rows. Timings need ordered seconds since startup such as `[ 19.601]`. Dates and wall-clock labels do not establish durations.
- For journal JSON lines use one object per line, with a single 32-digit hexadecimal `_BOOT_ID`, a decimal microsecond string `__MONOTONIC_TIMESTAMP` and a single-line text `MESSAGE`. Doctor skips unavailable, binary and multiline messages with a warning. Keep JSON and plain text separate.
- Doctor checks for explicit reboot boundaries, conflicting boot IDs, changing verification labels, incompatible targets, repeated handoffs and backwards time within a stage. Keep the selector milestones together, either before or after the target milestones. The tool cannot detect every splice or stale log. A marker quoted in a message can resemble an event. Check the original context privately.
- A changing supply or input limit produces a review prompt. Doctor shows one sample, giving priority to a disabled charging flag. Use the original timeline to check the order of changes.
- Missing, duplicated or unordered timing markers cannot produce a duration. Timestamps beyond seven days are excluded from calculations. A 30 s desktop delay and a USB link within five seconds before Wayland are review prompts chosen for this study. They are not platform specifications.
- These checks cover selected English markers from one device study. An unrecognised line, an empty recovery log or the absence of a warning leaves the corresponding question open. See the [symptom guide](diagnosis.md) and [original measurements](results.md).

## Share only what you choose

Open **Review the GitHub summary**. Read the Markdown and use **Copy summary** if you want to share it. If automatic copy is unavailable, copy the selected text manually. Paste only the parts you want to publish into the [observation template](../CONTRIBUTING.md). Nothing is posted automatically.

Doctor builds the summary from fixed descriptions, selected categories and bounded measurements. It omits filenames, raw lines, paths, full identifiers and absolute timestamps. A combination of observations may still be recognisable. Keep the original file private. The page has no telemetry, network calls or saved history. Your browser, extensions and clipboard manager may retain content. Use a trusted browser and clear the page after use.

## Check the implementation

The [test suite](../tests/doctor.test.cjs) runs directly against the two scripts embedded in the HTML. From the repository root, run `node --test tests/doctor.test.cjs` with Node.js 24. No package install is required. Tests use synthetic inputs and check the content policy hashes, timing rules, missing and contradictory evidence, local file handling and report privacy. Script edits require updating the corresponding SHA-256 hashes in the page's content security policy.
