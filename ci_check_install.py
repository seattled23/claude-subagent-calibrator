#!/usr/bin/env python3
"""Assert install.sh registered exactly one Agent hook (idempotency check)."""
import json, os, sys

path = os.environ["CLAUDE_SETTINGS"]
with open(path) as fh:
    cfg = json.load(fh)
entries = [e for e in cfg["hooks"]["PreToolUse"] if e["matcher"] == "Agent"]
assert len(entries) == 1, f"expected 1 Agent entry, got {len(entries)}: {cfg}"
assert len(entries[0]["hooks"]) == 1, f"expected 1 hook, got {entries[0]}"
print("idempotent OK — 1 Agent entry, 1 hook")
