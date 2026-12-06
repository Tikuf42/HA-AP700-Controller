"""Lamp addresses for the development tools.

Your own lamp IPs are never committed. They come from, in order:
  1. the AP700_LAMPS environment variable, e.g.  AP700_LAMPS="Right=192.168.1.20,Left=192.168.1.21"
  2. tools/lamps.local.json (gitignored), e.g.   {"Right": "192.168.1.20", "Left": "192.168.1.21"}

The committed capture fixtures use documentation addresses (RFC 5737) instead of real ones.
"""

from __future__ import annotations

import json
import os
import pathlib

LOCAL_FILE = pathlib.Path(__file__).with_name("lamps.local.json")

# Addresses used in docs/captures/*.jsonl (anonymised): lamp R, lamp L and the phone running the Kessil app.
FIXTURE_LAMPS = {"192.0.2.12": "R", "192.0.2.13": "L"}
FIXTURE_SERIALS = {"R": "KD00000001", "L": "KD00000002"}


def local_lamps() -> dict[str, str]:
    """name -> ip for your own lamps; empty if none configured."""
    env = os.environ.get("AP700_LAMPS", "").strip()
    if env:
        return dict(part.split("=", 1) for part in env.split(",") if "=" in part)
    if LOCAL_FILE.exists():
        return json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
    return {}


def require_local_lamps() -> dict[str, str]:
    lamps = local_lamps()
    if not lamps:
        raise SystemExit("No lamps configured: set AP700_LAMPS or create tools/lamps.local.json (see tools/lamps.py)")
    return lamps


def ip_to_label() -> dict[str, str]:
    """ip -> short label (R/L or the first letter of your lamp's name), fixtures included."""
    labels = dict(FIXTURE_LAMPS)
    for name, ip in local_lamps().items():
        labels[ip] = name[:1].upper()
    return labels
