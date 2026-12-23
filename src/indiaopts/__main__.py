"""Command line for locked daily backtests, verification and offline examples."""

import argparse
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="indiaopts", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name, text in [
        ("demo", "Generate a synthetic market and run all three partitions"),
        ("generate", "Write a complete example of the normalized input contract"),
        ("run", "Freeze inputs and execute the study"),
        ("release", "Open the test partition once after a held run"),
        ("verify", "Recheck source, normalized inputs and result hashes"),
        ("risk", "Simulate five-year paths from a verified full run"),
        (
            "funding",
            "Replay the funded-account comparison with matched NAV and settlement calendars",
        ),
        ("minutes", "Replay entry clocks from local normalized minute data"),
    ]:
        command = sub.add_parser(name, help=text)
        if name not in ("demo", "generate"):
            command.add_argument(
                "--data", required=True, type=Path, help="Normalized input directory"
            )
        command.add_argument(
            "--out",
            required=True,
            type=Path,
            help="New output directory or existing run for verification, release and diagnostics",
        )
        if name in ("demo", "run"):
            command.add_argument(
                "--full",
                action="store_true",
                help="Include variants, other sizes, controls, bank and weekly studies",
            )
        if name == "run":
            command.add_argument("--hold-test", action="store_true", help="Stop after validation")
        if name == "funding":
            command.add_argument(
                "--funds", required=True, type=Path, help="Directory with five fund calendars"
            )
        if name == "minutes":
            command.add_argument(
                "--legacy-clock",
                action="store_true",
                help="Reproduce the original pre-grid filter as a sensitivity only",
            )
            command.add_argument(
                "--bars", required=True, type=Path, help="Minute bars and coverage files"
            )
    args = parser.parse_args()
    out = args.out.expanduser().resolve()
    if args.action in ("generate", "demo"):
        from .synthetic import generate

        if args.action == "generate":
            generate(out)
            return
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        data = out / "inputs"
        generate(data)
        out = out / "results"
    else:
        data = args.data.expanduser().resolve(strict=True)
    if data == out or data in out.parents or out in data.parents:
        parser.error("Keep input and result directories separate")
    os.environ.update(INDIAOPTS_OUT=str(out), INDIAOPTS_DATA=str(data))
    os.environ.pop("INDIAOPTS_BATCH", None)
    from .gate import execute, verify_lock

    if args.action in ("risk", "minutes", "funding"):
        execute("verify")
        os.environ["INDIAOPTS_BATCH"] = "frozen"
        try:
            if args.action == "risk":
                if not verify_lock():
                    parser.error("Risk replay requires a --full run")
                from .risk import run

                run()
            elif args.action == "funding":
                from .funding_grid import run

                run(args.funds)
            else:
                from .intraday import run

                run(args.bars, args.legacy_clock)
        finally:
            os.environ.pop("INDIAOPTS_BATCH", None)
        return
    action = "run" if args.action == "demo" else args.action
    hold = getattr(args, "hold_test", False)
    execute(action, getattr(args, "full", False), hold)
    if action != "verify" and not hold:
        from .report import render

        render()
        print("Open", out / "report.html")


if __name__ == "__main__":
    main()
