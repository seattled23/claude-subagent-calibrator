# claude-subagent-calibrator

A single-file [Claude Code](https://code.claude.com) hook that picks a **model tier per sub-agent dispatch**, so file-discovery work stops running on your most expensive model.

No dependencies. One Python file. Fail-open by design.

---

## Why

Sub-agents are easy to under-notice in a token budget. Each one runs in its own context window, and unless a model is pinned, each one inherits the main session's model.

Measured on one real workstation over 14 days (2328 API calls, parsed from local Claude Code transcripts):

| | share |
|---|---|
| tokens spent in **sub-agent** context | **50.1%** |
| cache-creation tokens from sub-agents | 60% |
| sub-agent calls running on the top-tier model | 100% |
| average context per request | ~169k tokens |

Half the budget was sub-agents, and all of it was frontier-tier — including agents whose entire job is `grep`. That is the gap this closes.

> **On measuring savings honestly:** a percentage from a token-compression tool is not a percentage off your bill. If you want to know whether this helped *you*, record a baseline before installing and compare after. `usage-report.py` in this repo does that from your own local transcripts. Don't trust a number you didn't measure — including the ones above, which are one machine's.

---

## Install

```bash
git clone https://github.com/seattled23/claude-subagent-calibrator
cd claude-subagent-calibrator
./install.sh           # registers the hook in ~/.claude/settings.json
```

Then **restart Claude Code** — hooks are loaded at session start.

Manual install, if you'd rather see the edit: add this to `hooks.PreToolUse` in `~/.claude/settings.json`.

```json
{
  "matcher": "Agent",
  "hooks": [
    { "type": "command", "command": "python3 /absolute/path/to/calibrate.py" }
  ]
}
```

Verify it is live:

```bash
echo '{"tool_name":"Agent","tool_input":{"prompt":"find the config loader"}}' \
  | python3 calibrate.py
# {"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{...,"model":"haiku"}}}
```

---

## How it decides

First rule that matches wins.

| # | Condition | Result |
|---|---|---|
| 1 | caller already passed `model` | **untouched** |
| 2 | `subagent_type` is in `agent_tiers` | that tier |
| 3 | the agent pins `model:` in its own frontmatter | **untouched** |
| 4 | prompt matches a **judgment** pattern | high tier (`opus`) |
| 5 | prompt matches a **write** pattern | mid tier (`sonnet`) |
| 6 | prompt matches a **discovery** pattern | low tier (`haiku`) |
| 7 | nothing matches | **untouched** (inherit session) |

**Ties escalate.** Judgment is checked before write, and write before discovery, so `"refactor and then review the design"` routes to `opus`, not `sonnet`. This is deliberate and it is the single most important property of the design:

> Routing a search task **up** costs tokens. Routing a judgment task **down** costs correctness. Only one of those is recoverable.

Rules 1 and 3 exist because a per-invocation `model` argument *overrides* an agent's frontmatter. Without them, this hook would silently defeat every deliberate model choice you already made.

Full detail, including the failure modes considered: [`docs/HOW-IT-WORKS.md`](docs/HOW-IT-WORKS.md).

---

## What it does not do

**It cannot set `effort`.** Claude Code exposes `effort` to hooks as *read-only* input; there is no output field to change it. Per-agent effort must be pinned statically in your agent's frontmatter:

```yaml
---
name: my-agent
description: ...
model: sonnet
effort: medium      # low | medium | high | xhigh | max
---
```

Any tool claiming to auto-calibrate *both* model and effort per dispatch is not doing the second one.

**It does not classify semantically.** It is a keyword-and-agent-type heuristic, on purpose. Calling a model to decide which model to call adds a round-trip and a token cost to every dispatch, which is the thing you are trying to reduce. If the heuristic mis-routes for your repo, [tune the patterns](docs/TUNING.md) — that is cheaper and more predictable than a classifier.

**It does not reduce your context size.** Model tier and context size are independent levers. If your baseline context is large, this will not fix it.

---

## Safety

This hook sits in front of every sub-agent dispatch, so it is built to get out of the way:

- **Fail-open.** Malformed event, unreadable config, unexpected exception → exit 0, no output, dispatch proceeds untouched. There is no input that makes it block a dispatch.
- **Kill switch.** `CALIBRATOR_DISABLE=1`.
- **No network, no writes** other than an optional decision log you opt into with `CALIBRATOR_LOG`.
- **Non-destructive rewrite.** `updatedInput` is the original `tool_input` plus one key.

```bash
python3 -m unittest -v    # 17 tests, stdlib only
```

---

## Configuration

Optional — defaults work with no config file. Create `~/.claude/calibrator.json`:

```json
{
  "tiers":       { "low": "haiku", "mid": "sonnet", "high": "opus" },
  "agent_tiers": { "Explore": "low", "Plan": "high", "my-linter": "low" },
  "agents_dir":  "~/.claude/agents"
}
```

| Env var | Meaning |
|---|---|
| `CALIBRATOR_CONFIG` | path to a JSON config |
| `CALIBRATOR_DISABLE` | `1` disables all rewriting |
| `CALIBRATOR_LOG` | path to a JSONL decision log |

See [`docs/TUNING.md`](docs/TUNING.md) for tuning the patterns against your own dispatch history.

---

## Measuring the effect

```bash
python3 usage-report.py --days 14
```

Reads `~/.claude/projects/**/*.jsonl` — the transcripts Claude Code already writes locally. No API key, no network. Dedupes by `requestId`; usage blocks repeat across transcript lines and counting them naively inflates totals several-fold.

```
last 14d — 62 sessions, 2328 requests (deduped)
model                 ctx          reqs          in    cache-wr      cache-rd       out
claude-opus-5         subagent     1420       5,116  14,702,074   193,294,707   388,422
claude-opus-5         main          756       2,734   6,626,826   164,369,191   852,658

sub-agent share : 50.1% of all tokens
avg context/req : 168,691 cache-read tokens
```

Run it before installing, and again a week later. If `subagent` rows have not moved to cheaper models, the hook is not firing — check that you restarted Claude Code and that `CALIBRATOR_LOG` shows decisions.

---

## License

MIT. See [LICENSE](LICENSE).
