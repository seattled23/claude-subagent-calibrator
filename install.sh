#!/usr/bin/env bash
# Register calibrate.py as a PreToolUse hook on the Agent tool.
# Idempotent: running twice does not create a duplicate entry.
set -euo pipefail

HOOK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/calibrate.py"
SETTINGS="${CLAUDE_SETTINGS:-$HOME/.claude/settings.json}"
CMD="python3 $HOOK"

command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }
[ -f "$HOOK" ] || { echo "calibrate.py not found at $HOOK" >&2; exit 1; }

mkdir -p "$(dirname "$SETTINGS")"
[ -f "$SETTINGS" ] || echo '{}' > "$SETTINGS"
cp "$SETTINGS" "$SETTINGS.bak"

python3 - "$SETTINGS" "$CMD" <<'PY'
import json, sys
path, cmd = sys.argv[1], sys.argv[2]
with open(path) as fh:
    cfg = json.load(fh)
pre = cfg.setdefault("hooks", {}).setdefault("PreToolUse", [])
entry = next((e for e in pre if e.get("matcher") == "Agent"), None)
if entry is None:
    entry = {"matcher": "Agent", "hooks": []}
    pre.append(entry)
if any(h.get("command") == cmd for h in entry["hooks"]):
    print("already installed — nothing to do")
    sys.exit(0)
entry["hooks"].append({"type": "command", "command": cmd})
with open(path, "w") as fh:
    json.dump(cfg, fh, indent=2)
print(f"registered in {path}")
PY

echo
echo "Backup written to $SETTINGS.bak"
echo "RESTART Claude Code — hooks are loaded at session start."
