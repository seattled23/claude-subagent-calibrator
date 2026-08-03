# How it works

## The mechanism

Claude Code fires a `PreToolUse` hook before it runs a tool. A hook is any
executable: it receives the event as JSON on stdin and may print JSON on stdout.

If a `PreToolUse` hook prints

```json
{ "hookSpecificOutput": { "hookEventName": "PreToolUse", "updatedInput": { ... } } }
```

then `updatedInput` **replaces the tool's arguments** before the tool runs. The
Agent tool takes a `model` argument, so setting that key in `updatedInput`
chooses the model the sub-agent will run on.

That is the entire trick. The hook is registered against the `Agent` matcher:

```json
{
  "matcher": "Agent",
  "hooks": [{ "type": "command", "command": "python3 /path/to/calibrate.py" }]
}
```

### Why not the other hook events

`PermissionRequest` also supports `updatedInput` (nested inside `decision`), but
it only fires when a permission prompt is involved, so it would miss
auto-approved dispatches. `PostToolUse` can rewrite the tool *result*, which is
too late to influence which model ran. `PreToolUse` is the only event that sees
every dispatch before execution.

---

## The decision table

```
                      ┌─────────────────────────────┐
   Agent dispatch ───▶ │ 1. caller passed `model`?   │──yes──▶ untouched
                      └──────────────┬──────────────┘
                                     │ no
                      ┌──────────────▼──────────────┐
                      │ 2. subagent_type in config? │──yes──▶ configured tier
                      └──────────────┬──────────────┘
                                     │ no
                      ┌──────────────▼──────────────┐
                      │ 3. agent pins own `model:`? │──yes──▶ untouched
                      └──────────────┬──────────────┘
                                     │ no
                      ┌──────────────▼──────────────┐
                      │ 4. judgment pattern?        │──yes──▶ high  (opus)
                      │ 5. write pattern?           │──yes──▶ mid   (sonnet)
                      │ 6. discovery pattern?       │──yes──▶ low   (haiku)
                      └──────────────┬──────────────┘
                                     │ no match
                                     ▼
                               untouched (inherit)
```

### Rule 1 — never override an explicit choice

If the caller wrote `model` into the dispatch, they decided. A hook that
overrides an explicit argument is a hook you cannot reason about.

### Rule 2 — agent type beats prompt text

An agent's *type* is stronger evidence than the wording of one prompt.
`Explore` is a read-only search agent; a prompt that happens to contain the word
"audit" does not change what `Explore` is capable of doing.

### Rule 3 — defer to frontmatter

This is the rule that is easy to miss, and it caused a real bug during
development.

A per-invocation `model` argument **overrides** an agent definition's `model:`
frontmatter. So a hook that classifies by keyword will silently defeat every
model choice you deliberately encoded in your agent definitions. Concretely:
dispatching `worker-fix` (pinned to `sonnet`) with the prompt *"audit the
parser"* would match the judgment pattern and get bumped to `opus` — overriding
the pin, in the opposite direction from what the pin was for.

The fix is to read the agent's frontmatter at dispatch time and stay out of the
way if it pins a model. It is read from disk rather than hardcoded so that
adding an agent requires no change here.

### Rules 4–6 — ties escalate

The bands are checked high-to-low, so a prompt matching more than one band gets
the *highest* matching tier.

| prompt | matches | result |
|---|---|---|
| `find every caller of parse_config` | discovery | `haiku` |
| `find and fix the null deref` | discovery + write | `sonnet` |
| `find the root-cause of the crash` | discovery + judgment | `opus` |
| `refactor and then review the design` | write + judgment | `opus` |

The asymmetry is the point. Mis-routing a search task up wastes tokens and you
still get the right answer. Mis-routing a judgment task down produces a
confident wrong answer that looks the same as a right one. The second failure is
much more expensive, and it is the one you will not notice.

### Rule 7 — unclassified inherits

When nothing matches, the hook emits nothing and the dispatch inherits the
session model. Unclassified means *"no evidence"*, not *"probably cheap"*.
Guessing downward on no evidence would apply the expensive failure mode to
exactly the dispatches the heuristic understands least.

---

## Failure modes and how they are handled

| Failure | Behaviour |
|---|---|
| Malformed JSON on stdin | exit 0, no output, dispatch proceeds |
| `tool_input` is not an object | exit 0, no output |
| Config file missing | built-in defaults |
| Config file unparseable | built-in defaults (not a crash) |
| `agents_dir` missing or unreadable | frontmatter check returns false |
| `subagent_type` contains a path traversal | treated as a missing file |
| Decision log path unwritable | silently skipped |
| Any unexpected exception | caught, exit 0 |

There is no input that causes this hook to block a dispatch. That is a deliberate
constraint: a hook on the dispatch path that can fail closed is a hook that can
take your whole session down, and the worst case here — losing an optimization —
is much cheaper than the worst case of failing closed.

---

## What this cannot do

**`effort` is read-only to hooks.** Claude Code passes `effort` *into* hooks but
provides no output field to change it. There is no way to set effort
per-dispatch from a hook. Effort is configured statically per agent:

```yaml
---
name: my-agent
model: sonnet
effort: medium
---
```

Model is dynamic (per dispatch, via this hook); effort is static (per agent, via
frontmatter). Those are the two surfaces the harness actually exposes.

**`CLAUDE_CODE_SUBAGENT_MODEL` overrides everything.** If that environment
variable is set to anything other than `inherit`, it takes precedence over both
this hook and agent frontmatter. If calibration appears to do nothing, check it
first:

```bash
env | grep CLAUDE_CODE_SUBAGENT_MODEL     # expect no output
```

---

## Verifying it is actually running

Registration is not the same as execution — hooks load at session start.

```bash
export CALIBRATOR_LOG=~/.claude/logs/calibration.jsonl
# restart Claude Code, run any task that spawns a sub-agent, then:
tail ~/.claude/logs/calibration.jsonl
```

```json
{"ts":1754150400.0,"agent_type":"Explore","description":"find callers","model":"haiku","reason":"agent-type:Explore"}
```

If the log stays empty, the hook is not firing. If it fills but tier assignments
look wrong for your work, see [TUNING.md](TUNING.md).
