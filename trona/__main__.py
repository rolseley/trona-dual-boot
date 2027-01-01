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


def parser():
    cli = argparse.ArgumentParser(prog="python -m trona", description="Offline Builder and Installer simulator")
    cli.add_argument("--version", action="version", version=__version__)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("demo", help="Run both synthetic cases in temporary folders")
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


def main(args=None):
    cmd = parser().parse_args(args)
    try:
        if cmd.action == "demo":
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
    except Exception:
        print("STOP | Check supported local paths, file contents, evidence and available space.",
              "Retain partial output separately. No automatic retry.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
