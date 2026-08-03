#!/usr/bin/env python3
"""Tests for calibrate.py. Standard library only — run with:

    python3 -m unittest -v          (or)  python3 test_calibrate.py
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import calibrate

HOOK = str(Path(__file__).parent / "calibrate.py")
CFG = calibrate.DEFAULTS


def run_hook(stdin: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, HOOK],
        input=stdin,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
    )


class TestClassify(unittest.TestCase):
    """The decision table. Each case is a rule in docs/HOW-IT-WORKS.md."""

    def assertTier(self, tool_input, expected, msg=""):
        got, reason = calibrate.classify(tool_input, CFG)
        self.assertEqual(got, expected, f"{msg} ({reason}) input={tool_input}")

    def test_explicit_model_is_never_overridden(self):
        self.assertTier({"model": "opus", "prompt": "find files"}, None)

    def test_builtin_agent_type_beats_prompt_text(self):
        # Explore is a search agent even when the prompt says "audit"
        self.assertTier({"subagent_type": "Explore", "prompt": "audit this"}, "haiku")
        self.assertTier({"subagent_type": "Plan", "prompt": "list files"}, "opus")

    def test_judgment_wins_over_write_and_discovery(self):
        # ties escalate: a prompt with both verbs must not be routed down
        self.assertTier({"prompt": "refactor and then review the design"}, "opus")
        self.assertTier({"prompt": "find the root-cause of the crash"}, "opus")

    def test_write_verbs(self):
        self.assertTier({"prompt": "implement the retry loop"}, "sonnet")
        self.assertTier({"prompt": "find and fix the null deref"}, "sonnet")

    def test_discovery_verbs(self):
        self.assertTier({"prompt": "find every caller of parse_config"}, "haiku")
        self.assertTier({"prompt": "list the files under src/"}, "haiku")

    def test_unclassified_and_empty_inherit(self):
        self.assertTier({"prompt": ""}, None)
        self.assertTier({"prompt": "hello there"}, None)
        self.assertTier({}, None)

    def test_description_is_classified_too(self):
        self.assertTier({"description": "security audit", "prompt": ""}, "opus")


class TestFrontmatterDeference(unittest.TestCase):
    """An agent that pins its own model must not be overridden."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        (d / "pinned.md").write_text(
            "---\nname: pinned\ndescription: x\nmodel: sonnet\n---\nbody\n"
        )
        (d / "unpinned.md").write_text("---\nname: unpinned\ndescription: x\n---\nbody\n")
        self.cfg = {**CFG, "agents_dir": self.dir.name}

    def tearDown(self):
        self.dir.cleanup()

    def test_pinned_agent_is_left_alone_even_for_judgment_prompt(self):
        got, reason = calibrate.classify(
            {"subagent_type": "pinned", "prompt": "audit the parser"}, self.cfg
        )
        self.assertIsNone(got, f"pinned agent was overridden ({reason})")

    def test_unpinned_agent_still_classified(self):
        got, _ = calibrate.classify(
            {"subagent_type": "unpinned", "prompt": "audit the parser"}, self.cfg
        )
        self.assertEqual(got, "opus")

    def test_unknown_agent_name_does_not_crash(self):
        got, _ = calibrate.classify(
            {"subagent_type": "../../etc/passwd", "prompt": "find things"}, self.cfg
        )
        self.assertEqual(got, "haiku")


class TestHookContract(unittest.TestCase):
    """The stdin/stdout contract with Claude Code."""

    def test_emits_valid_updated_input_envelope(self):
        ev = json.dumps(
            {"tool_name": "Agent", "tool_input": {"prompt": "find the config loader"}}
        )
        out = json.loads(run_hook(ev).stdout)
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["updatedInput"]["model"], "haiku")

    def test_original_input_fields_are_preserved(self):
        ev = json.dumps(
            {
                "tool_name": "Agent",
                "tool_input": {
                    "prompt": "find x",
                    "description": "d",
                    "subagent_type": "general-purpose",
                },
            }
        )
        upd = json.loads(run_hook(ev).stdout)["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(upd["prompt"], "find x")
        self.assertEqual(upd["description"], "d")
        self.assertEqual(upd["subagent_type"], "general-purpose")

    def test_fail_open_on_garbage(self):
        for junk in ("", "not json", "[]", "null", '{"tool_input": "a string"}'):
            r = run_hook(junk)
            self.assertEqual(r.returncode, 0, f"nonzero exit on {junk!r}")
            self.assertEqual(r.stdout.strip(), "", f"output on {junk!r}")

    def test_kill_switch(self):
        ev = json.dumps({"tool_name": "Agent", "tool_input": {"prompt": "find x"}})
        self.assertEqual(run_hook(ev, {"CALIBRATOR_DISABLE": "1"}).stdout.strip(), "")


class TestConfig(unittest.TestCase):
    def test_user_config_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "c.json"
            cfg_path.write_text(
                json.dumps({"tiers": {"low": "my-cheap-model", "mid": "m", "high": "h"}})
            )
            ev = json.dumps({"tool_name": "Agent", "tool_input": {"prompt": "find x"}})
            out = run_hook(ev, {"CALIBRATOR_CONFIG": str(cfg_path)})
            upd = json.loads(out.stdout)["hookSpecificOutput"]["updatedInput"]
            self.assertEqual(upd["model"], "my-cheap-model")

    def test_broken_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "c.json"
            cfg_path.write_text("{ not valid json")
            ev = json.dumps({"tool_name": "Agent", "tool_input": {"prompt": "find x"}})
            out = run_hook(ev, {"CALIBRATOR_CONFIG": str(cfg_path)})
            upd = json.loads(out.stdout)["hookSpecificOutput"]["updatedInput"]
            self.assertEqual(upd["model"], "haiku")

    def test_decision_log_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "sub" / "log.jsonl"
            ev = json.dumps({"tool_name": "Agent", "tool_input": {"prompt": "find x"}})
            run_hook(ev, {"CALIBRATOR_LOG": str(log)})
            rec = json.loads(log.read_text().strip())
            self.assertEqual(rec["model"], "haiku")
            self.assertEqual(rec["reason"], "discovery-match")


if __name__ == "__main__":
    unittest.main(verbosity=2)
