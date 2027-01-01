"""Run with python -B -m trona from the source directory."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import __version__, builder, contract as c, example, installer, local


def demo(scenario):
    with TemporaryDirectory(dir=local.temp_parent()) as directory:
        root = Path(directory)
        case, destination = root / "case", root / "result"
        local.write_set(case, example.files(scenario))
        builder.build(case, destination)
        return installer.rehearse(case, destination / "manifest.json")


def report(result):
    print(result["scenario"], "|", result["scope"])
    print("  Rehearsed", " -> ".join(result["install_order"]))
    print("  Preserved", ", ".join(result["preserved"]))
    counts = result["counts"]
    print(f"  {counts['fault_cases']:,} modeled interruptions across {counts['steps']} steps,"
          f" {counts['matched_rollbacks']} matched rollbacks.")
    for line in result["conclusions"]:
        print(" ", line)


class _Once(argparse.Action):
    """Refuse ambiguous reference or stage arguments before reading any files."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"--{self.dest} may only be specified once")
        setattr(namespace, self.dest, values)


def parser():
    cli = argparse.ArgumentParser(prog="python -m trona", description="Offline Trona research tools")
    cli.add_argument("--version", action="version", version=__version__)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("demo", help="Run both synthetic cases in temporary folders")
    rescue = commands.add_parser("rescue", help="Back up and restore local files to new folders")
    tasks = rescue.add_subparsers(dest="task", required=True)
    tasks.add_parser("demo", help="Rehearse backup, recovery and damage detection")
    tasks.add_parser("example", help="Create a synthetic source").add_argument("destination", type=Path)
    for action, help_text in (("backup", "Copy a frozen local set into a fresh backup"),
                              ("verify", "Check an exact stage against the trusted record"),
                              ("restore-copy", "Restore a verified backup to a fresh folder")):
        task = tasks.add_parser(action, help=help_text)
        task.add_argument("folder", type=Path)
        if action == "verify":
            task.add_argument("--stage", action=_Once, choices=("source", "backup", "restored"), required=True)
        else:
            task.add_argument("destination", type=Path)
        task.add_argument("--pin", action=_Once, help="Independent SHA-256 of the Rescue reference")
        task.add_argument("--json", action="store_true", help="Emit only a redacted result")
    make = commands.add_parser("example", help="Create synthetic evidence in a new local folder")
    make.add_argument("scenario", choices=c.SCENARIOS)
    make.add_argument("destination", type=Path)
    for name, description in (
        ("build", "Rebuild and verify into a new local folder"),
        ("simulate", "Rehearse from manifest and independent records using synthetic files"),
        ("verify-images", "Compare two local, uncompressed images to the private reference"),
    ):
        cmd = commands.add_parser(name, help=description)
        cmd.add_argument("case", type=Path)
        cmd.add_argument("--pin", help="Independent SHA-256 of private reference.json")
        if name == "simulate":
            cmd.add_argument("manifest", type=Path)
            cmd.add_argument("--json", action="store_true", help="Include the interruption matrix")
        elif name == "build":
            cmd.add_argument("destination", type=Path)
        else:
            cmd.add_argument("system", type=Path)
            cmd.add_argument("vendor", type=Path)
    return cli


def rescue_command(cmd):
    from . import rescue
    if cmd.task == "example":
        local.write_set(cmd.destination, rescue.sample())
        print("Created a synthetic Rescue source. No tablet files.")
        return
    if cmd.task == "demo":
        result = rescue.demo()
        print("Backed up the example, checked the backup and restored it to a new folder.")
        print("The original and restored files matched. Same-size damage stopped the next backup.")
    else:
        last = None

        def progress(phase, done, total):
            nonlocal last
            point = (phase, done * 10 // total)
            if total >= 64 * c.MIB and point != last:
                print(phase, str(done * 100 // total) + "%", file=sys.stderr, flush=True)
                last = point

        result = rescue.run(cmd.task, cmd.folder, getattr(cmd, "destination", None),
                            pin=cmd.pin, stage=getattr(cmd, "stage", None),
                            progress=None if cmd.json else progress)
        if cmd.json:
            print(json.dumps(result, sort_keys=True))
            return
    print(f"Verified {result['mode']} {result['stage']} | {result['roles']} files,"
          f" {result['bytes']:,} bytes plus records.")
    print("Offline files only. Device recovery and bootability remain untested.")


def main(args=None):
    cmd = parser().parse_args(args)
    try:
        if cmd.action == "rescue":
            rescue_command(cmd)
        elif cmd.action == "demo":
            for scenario in c.SCENARIOS:
                report(demo(scenario))
        elif cmd.action == "example":
            local.write_set(cmd.destination, example.files(cmd.scenario))
            print("Created synthetic reference, inventory and backup records.")
        elif cmd.action == "build":
            mode = builder.build(cmd.case, cmd.destination, cmd.pin)
            print("Verified", mode, "outputs and manifest. Keep private. No installation.")
            if mode != "example":
                print("System and vendor pins checked. Use verify-images to check image bytes.")
        elif cmd.action == "simulate":
            result = installer.rehearse(cmd.case, cmd.manifest, cmd.pin)
            if cmd.json:
                print(json.dumps(result, indent=2, sort_keys=True))
            else:
                report(result)
        else:
            builder.verify_images(cmd.case, cmd.system, cmd.vendor, cmd.pin)
            print("System and vendor bytes matched the independent reference.")
        return 0
    except c.Stop as exc:
        print("STOP |", exc, file=sys.stderr)
    except KeyboardInterrupt:
        print("STOP | Interrupted. Retain any partial output separately.", file=sys.stderr)
        return 130
    except Exception:
        print("STOP | Check supported local paths, file contents, evidence and available space.",
              "Retain partial output separately. No automatic retry.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
