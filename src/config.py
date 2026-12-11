"""Load config.toml (the one file with every rule, weight and mapping) and check it is complete."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIGNALS = ("street", "zip", "name", "administrator", "phone")
SYNCABLE = ("name", "street", "zip", "care_type", "phone")


def load(path=None):
    cfg = tomllib.loads(Path(path or ROOT / "config.toml").read_text(encoding="utf-8"))
    missing = [s for s in SIGNALS + ("shared_address_penalty",) if s not in cfg["score"]]
    unknown = [f for f in cfg["sync"]["fields"] if f not in SYNCABLE]
    bad_signals = [s for s in cfg["match"]["second_signals"] if s not in SIGNALS]
    if missing or unknown or bad_signals or not cfg["crm"]["bellhaven_parent_id"]:
        raise ValueError(f"config.toml: missing score weights {missing}, unknown sync fields {unknown}, "
                         f"unknown second signals {bad_signals}, or no bellhaven_parent_id")
    cfg.setdefault("survivor_overrides", {})
    return cfg
