"""Partition guard used by the public replication runner."""

import json
import os
import platform
from importlib.metadata import version

from .schedules import TABLES
from .shared import BACK, DATA, PACKAGE, ROOT, SPLITS, SYMS, save_json, sha256


def guard(split):
    if split not in SPLITS:
        raise ValueError("Unknown partition")
    if split == "test" and os.environ.get("INDIAOPTS_BATCH") != "frozen":
        raise PermissionError("Use the release command after verifying development and validation.")


def locked_paths():
    inputs = [
        "profile.json",
        "spot.parquet",
        *(f"{name}.csv" for name in TABLES),
        *(f"{split}_{sym}.parquet" for split in SPLITS for sym in SYMS),
    ]
    files = {name: sha256(DATA / name) for name in sorted(inputs)}
    source = {
        p.relative_to(PACKAGE).as_posix(): sha256(p)
        for p in sorted(PACKAGE.rglob("*"))
        if p.suffix in {".py", ".json"}
    }
    env = {name: version(name) for name in ("numpy", "pandas", "pyarrow", "scipy", "scikit-learn")}
    return dict(inputs=files, code=source, python=platform.python_version(), dependencies=env)


def verify_lock():
    lock = json.loads((ROOT / "lock.json").read_text())
    if type(lock.get("full")) is not bool or lock["frozen"] != locked_paths():
        raise ValueError("Frozen code, environment or inputs have changed")
    return lock["full"]


def verify_split(split):
    folder = BACK / split
    manifest = json.loads((folder / "checksums.json").read_text())
    if not manifest or any(
        (ROOT / k).resolve().parent
        not in {folder.resolve(), (ROOT / "experiments" / split).resolve()}
        or sha256(ROOT / k) != v
        for k, v in manifest.items()
    ):
        raise ValueError(f"Output changed for {split}")
    if json.loads((folder / "inputs.json").read_text()) != json.loads(
        (ROOT / "lock.json").read_text()
    ):
        raise ValueError(f"Input lock changed for {split}")


def execute(action, full=False, hold=False):
    if action not in ("run", "verify", "release"):
        raise ValueError("Unknown action")
    from .run import one

    if action == "run":
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=False)
        save_json(ROOT / "lock.json", dict(frozen=locked_paths(), full=full))
        for split in ("development", "validation"):
            verify_lock()
            one(split, full)
        from .selection import run as stability

        stability()
        save_json(ROOT / "diagnostics.json", diagnostic_hashes())
        save_json(ROOT / "pretest.json", pretest_hashes())
        if hold:
            print("Test unopened. Use release with the same input and output directories.")
            return
    full = verify_lock()
    if json.loads((ROOT / "pretest.json").read_text()) != pretest_hashes():
        raise ValueError("Held study or pre-test manifest changed")
    if json.loads((ROOT / "diagnostics.json").read_text()) != diagnostic_hashes():
        raise ValueError("Pre-test diagnostics changed")
    for split in ("development", "validation"):
        verify_split(split)
    if action != "verify":
        with (ROOT / "test-opened.json").open("x") as file:
            json.dump({"pretest": sha256(ROOT / "pretest.json")}, file)
        os.environ["INDIAOPTS_BATCH"] = "frozen"
        try:
            one("test", full)
        finally:
            os.environ.pop("INDIAOPTS_BATCH", None)
        verify_lock()
        save_json(ROOT / "completed.json", {s: sha256(BACK / s / "checksums.json") for s in SPLITS})
    if json.loads((ROOT / "test-opened.json").read_text()) != {
        "pretest": sha256(ROOT / "pretest.json")
    }:
        raise ValueError("Release marker changed")
    if json.loads((ROOT / "completed.json").read_text()) != {
        s: sha256(BACK / s / "checksums.json") for s in SPLITS
    }:
        raise ValueError("Output manifests changed")
    verify_split("test")
    print("Verified input lock and all three result manifests.")


def diagnostic_hashes():
    return {
        name: sha256(ROOT / "diagnostics" / name)
        for name in ("rank_stability.csv", "kelly_training.csv")
    }


def pretest_hashes():
    return {
        "lock": sha256(ROOT / "lock.json"),
        "diagnostics": sha256(ROOT / "diagnostics.json"),
        **{s: sha256(BACK / s / "checksums.json") for s in ("development", "validation")},
    }
