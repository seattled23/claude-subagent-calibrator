#!/usr/bin/env python3
"""Claude Code PreToolUse hook: pick a model tier per sub-agent dispatch.

Reads a ``PreToolUse`` hook event for the Agent/Task tool on stdin. When the
caller has not already chosen a model, it emits::

    {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                            "updatedInput": {...original..., "model": "haiku"}}}

Claude Code replaces the tool arguments with ``updatedInput``, so the sub-agent
runs on the chosen tier. Anything else on stdin produces no output and exit 0.

Decision order — first match wins:

    1. caller already set ``model``            -> untouched
    2. ``subagent_type`` listed in agent_tiers -> that tier
    3. agent pins a model in its own frontmatter -> untouched
    4. a "judgment" pattern matches            -> high tier
    5. a "write" pattern matches               -> mid tier
    6. a "discovery" pattern matches           -> low tier
    7. nothing matches                         -> untouched (inherit session)

Rule 4 is deliberately checked before 5 and 6: routing a judgment task DOWN is a
quality regression, routing a search task UP only costs tokens. Ties escalate.

Configuration is optional — the built-in defaults work with no config file.
See ``config.example.json`` and ``docs/TUNING.md``.

Environment:
    CALIBRATOR_CONFIG    path to a JSON config (default: ./calibrator.json,
                         then ~/.claude/calibrator.json)
    CALIBRATOR_DISABLE=1 disable all rewriting
    CALIBRATOR_LOG       path to a JSONL decision log (default: no logging)

Licensed MIT. https://github.com/seattled23/claude-subagent-calibrator
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

__version__ = "1.0.0"

# Tier names are whatever your harness accepts for the Agent tool's `model`
# argument. For Claude Code these are aliases: haiku / sonnet / opus / fable,
# a full model id, or "inherit".
DEFAULTS: dict = {
    "tiers": {"low": "haiku", "mid": "sonnet", "high": "opus"},
    # Built-in agent types shipped by the harness. Your own agents should pin
    # `model:` in their frontmatter instead of being listed here.
    "agent_tiers": {
        "Explore": "low",
        "statusline-setup": "low",
        "Plan": "high",
    },
    "patterns": {
        "judgment": (
            r"\b(audit|adversarial|red[- ]team|review|critique|assess|evaluate|"
            r"judge|verdict|design|architect|architecture|strategy|strategic|"
            r"decide|decision|trade[- ]?off|security|vulnerabilit|threat|exploit|"
            r"root[- ]cause|why does|should we|recommend|weigh)\b"
        ),
        "write": (
            r"\b(implement|write|edit|refactor|fix|patch|add|create|build|migrat|"
            r"rename|delete|remove|update|generate|draft|apply|commit|install)\b"
        ),
        "discovery": (
            r"\b(find|search|locate|grep|list|enumerate|discover|look up|lookup|"
            r"where is|which files?|inventory|scan|collect|gather|count|read)\b"
        ),
    },
    # Directory holding agent definitions, used to detect agents that pin their
    # own model. Set to "" to disable that check.
    "agents_dir": "~/.claude/agents",
}


def load_config() -> dict:
    """Merge an optional JSON config over DEFAULTS. Never raises."""
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    candidates = []
    if os.environ.get("CALIBRATOR_CONFIG"):
        candidates.append(Path(os.environ["CALIBRATOR_CONFIG"]))
    candidates += [Path("calibrator.json"), Path.home() / ".claude" / "calibrator.json"]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            user = json.loads(path.read_text())
        except Exception:
            continue  # a broken config must not disable dispatching
        for key, val in user.items():
            if isinstance(val, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(val)
            else:
                cfg[key] = val
        break
    return cfg


def pins_own_model(agent_type: str, agents_dir: str) -> bool:
    """True if <agents_dir>/<agent_type>.md pins a model in its frontmatter.

    A per-invocation model overrides frontmatter, so an agent that has already
    chosen for itself must not be second-guessed here.
    """
    if not agent_type or not agents_dir:
        return False
    try:
        path = Path(agents_dir).expanduser() / f"{agent_type}.md"
        lines = path.read_text().split("\n")
        return any(l.startswith("model:") for l in lines[: lines.index("---", 1)])
    except Exception:
        return False


def classify(tool_input: dict, cfg: dict | None = None) -> tuple[str | None, str]:
    """Return (model, reason). A model of None means "leave it alone"."""
    cfg = cfg or load_config()
    tiers = cfg["tiers"]

    if tool_input.get("model"):
        return None, "explicit"

    agent_type = tool_input.get("subagent_type") or ""
    if agent_type in cfg["agent_tiers"]:
        tier = cfg["agent_tiers"][agent_type]
        return tiers.get(tier, tier), f"agent-type:{agent_type}"
    if pins_own_model(agent_type, cfg.get("agents_dir", "")):
        return None, f"frontmatter-pin:{agent_type}"

    text = " ".join(str(tool_input.get(k, "")) for k in ("description", "prompt"))
    if not text.strip():
        return None, "empty"

    for band, tier in (("judgment", "high"), ("write", "mid"), ("discovery", "low")):
        pattern = cfg["patterns"].get(band)
        if pattern and re.search(pattern, text, re.I):
            return tiers[tier], f"{band}-match"
    return None, "unclassified"


def log_decision(record: dict) -> None:
    """Append one decision to CALIBRATOR_LOG, if set. Never raises."""
    path = os.environ.get("CALIBRATOR_LOG")
    if not path:
        return
    try:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as fh:
            fh.write(json.dumps(record) + "\n")
    except Exception:
        pass


def main() -> None:
    if os.environ.get("CALIBRATOR_DISABLE") == "1":
        return
    try:
        event = json.load(sys.stdin)
    except Exception:
        return  # fail-open: an unreadable event must never block a dispatch
    try:
        tool_input = event.get("tool_input")
        if not isinstance(tool_input, dict):
            return
        model, reason = classify(tool_input)
        log_decision(
            {
                "ts": time.time(),
                "agent_type": tool_input.get("subagent_type"),
                "description": str(tool_input.get("description", ""))[:80],
                "model": model,
                "reason": reason,
            }
        )
        if model is None:
            return
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "updatedInput": {**tool_input, "model": model},
                    }
                }
            )
        )
    except Exception:
        return  # defensive: this hook never crashes a dispatch


if __name__ == "__main__":
    if "--version" in sys.argv:
        print(__version__)
    else:
        main()
