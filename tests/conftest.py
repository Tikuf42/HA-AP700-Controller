"""Tests check the protocol and color model against frames captured from the real lamps and the iOS app.
Behaviour against a lamp is tested on the real lamps, not a simulated one."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Import as top-level `protocol`, without Home Assistant.
sys.path.insert(0, str(ROOT / "custom_components" / "kessil_ap700"))
sys.path.insert(0, str(ROOT / "tools"))
