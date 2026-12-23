"""Common deterministic file, date and audit utilities."""

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

PACKAGE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("INDIAOPTS_OUT", "."))
DATA = Path(os.environ["INDIAOPTS_DATA"]) if os.environ.get("INDIAOPTS_DATA") else None
PROCESSED = DATA
BACK = ROOT / "backtests"
EXP = ROOT / "experiments"
CONF = json.loads((PACKAGE / "study.json").read_text())
PROFILE = json.loads((DATA / "profile.json").read_text()) if DATA else {"profile": "standalone"}
DEMO = PROFILE == {"profile": "synthetic"}
if DEMO:
    CONF.update(
        start="2031-01-01", dev_end="2032-12-31", validation_end="2034-12-31", test_end="2036-12-31"
    )
elif DATA and PROFILE != {"profile": "historical"}:
    raise ValueError("Use the synthetic or historical profile")
START, DEV, VALID, END = [
    pd.Timestamp(CONF[x]) for x in ["start", "dev_end", "validation_end", "test_end"]
]
SEED = CONF["root_seed"]
SPLITS = {
    "development": (START, DEV),
    "validation": (DEV + pd.Timedelta(days=1), VALID),
    "test": (VALID + pd.Timedelta(days=1), END),
}
SYMS = ("NIFTY", "BANKNIFTY")


def period_of(day):
    day = pd.Timestamp(day)
    return next((k for k, (a, b) in SPLITS.items() if a <= day <= b), "warmup")


def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save_json(path, obj):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(obj, indent=2, sort_keys=True, default=str, ensure_ascii=False, allow_nan=False)
        + "\n"
    )
    tmp.replace(path)


def csv(df, path, **kw):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    args = dict(index=False, float_format="%.12g", date_format="%Y-%m-%d", lineterminator="\n")
    if path.suffix == ".gz":
        import gzip

        with (
            open(tmp, "wb") as out,
            gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0, compresslevel=5) as z,
        ):
            df.to_csv(z, **(args | kw))
    else:
        df.to_csv(tmp, **(args | kw))
    tmp.replace(path)


def parquet(df, path):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(path)


def rng_id(*tags):
    # Independent of execution order and PYTHONHASHSEED.
    h = hashlib.sha256("|".join(map(str, (SEED, *tags))).encode()).digest()
    return int.from_bytes(h[:8], "little")


def rng(*tags):
    return np.random.default_rng(rng_id(*tags))


def audit_files(paths):
    return {str(p.relative_to(ROOT)): sha256(p) for p in sorted(paths) if p.is_file()}
