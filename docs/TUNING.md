# Tuning

The default patterns are generic English development verbs. Your repo has its
own vocabulary. Tune from **your own dispatch history**, not from guessing.

## 1. Collect evidence first

Turn on the decision log and work normally for a few days:

```bash
export CALIBRATOR_LOG=~/.claude/logs/calibration.jsonl
```

Then look at what it decided:

```bash
# distribution of tiers
python3 - <<'EOF'
import json, collections, pathlib
recs = [json.loads(l) for l in
        (pathlib.Path.home()/".claude/logs/calibration.jsonl").read_text().splitlines()]
print(collections.Counter((r["reason"], r["model"]) for r in recs).most_common())
EOF
```

The two numbers that matter:

- **`unclassified` share.** These dispatches inherit your session model, i.e.
  they are not being optimized at all. High share → add patterns.
- **Anything routed `low` that should not have been.** These are the ones that
  can cost you a wrong answer. Read the descriptions, not just the counts.

## 2. Add your vocabulary

Create `~/.claude/calibrator.json`. Patterns are Python regexes, matched
case-insensitively against `description` + `prompt`:

```json
{
  "patterns": {
    "judgment": "\\b(audit|review|design|architect|threat[- ]model|postmortem|rfc)\\b",
    "write":    "\\b(implement|refactor|fix|migrate|scaffold|codemod)\\b",
    "discovery":"\\b(find|grep|list|where is|inventory|which tests?)\\b"
  }
}
```

Overrides are merged per top-level key, so supplying `patterns` replaces all
three bands. Supply every band you want, not just the one you are changing.

**Use word boundaries.** `\bfix\b` matches "fix the parser"; `fix` alone also
matches "prefix", "suffix", and "fixture".

## 3. Prefer agent types over patterns

A pattern is a guess about wording. An agent type is a fact about capability.
If you dispatch the same kind of work repeatedly, give it an agent and pin the
tier there instead:

```json
{ "agent_tiers": { "changelog-writer": "low", "threat-modeler": "high" } }
```

Or, better, in the agent's own frontmatter — which this hook then defers to:

```yaml
---
name: changelog-writer
model: haiku
effort: low
---
```

Frontmatter is preferable because it keeps the choice next to the thing it
describes, and it survives someone deleting your config file.

## 4. Verify a change before trusting it

```bash
python3 - <<'EOF'
import calibrate
cases = [
    "find every caller of parse_config",
    "threat-model the new upload endpoint",
    "write a codemod for the deprecated API",
]
for c in cases:
    print(f"{calibrate.classify({'prompt': c})!s:<28} {c}")
EOF
```

Add cases that matter to `test_calibrate.py` so a later pattern edit cannot
silently regress them:

```python
def test_our_vocabulary(self):
    self.assertTier({"prompt": "threat-model the upload endpoint"}, "opus")
```

Then `python3 -m unittest -q`.

## 5. Tuning direction

When a rule is ambiguous, escalate. The cost asymmetry is not symmetric and it
is not close:

| Mistake | Cost | Do you notice? |
|---|---|---|
| search task routed **up** | some tokens | no, and it doesn't matter |
| judgment task routed **down** | a confident wrong answer | **no** — and it does |

A wrong answer from a cheaper model does not announce itself. It looks exactly
like a right one until something downstream breaks. If you are unsure which band
a phrase belongs to, put it in the higher one; you can always demote it later
once you have evidence from the log.
