"""Unit tests for deterministic-tool-mock-harness."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from deterministic_tool_mock_harness import (
    DeterministicToolHarness,
    FaultRule,
    ToolCallCapExceededError,
    ToolExpectation,
    ToolFaultError,
    UnexpectedToolOrderError,
)
from deterministic_tool_mock_harness.cli import main as cli_main


class TestDeterministicToolMockHarness(unittest.TestCase):
    def test_429_fault_injection_then_recovery_passes(self) -> None:
        h = DeterministicToolHarness(
            "retry-429",
            [
                ToolExpectation(
                    "search",
                    {"q": "agents"},
                    response_payload={"hits": 3},
                    fault_rule=FaultRule("rate_limit_429", on_call_numbers=(1,)),
                ),
                ToolExpectation("summarize", {"hits": 3}, response_payload={"ok": True}),
            ],
        )
        r1 = h.invoke("search", {"q": "agents", "limit": 5})
        self.assertEqual(r1["status"], 429)
        r2 = h.invoke("search", {"q": "agents"})
        self.assertEqual(r2["hits"], 3)
        r3 = h.invoke("summarize", {"hits": 3})
        self.assertTrue(r3["ok"])
        rep = h.verify()
        self.assertTrue(rep.passed)
        self.assertEqual(rep.faulted_calls, 1)
        self.assertEqual(rep.succeeded_calls, 2)

    def test_schema_drift_mutates_response_deterministically(self) -> None:
        h = DeterministicToolHarness(
            "drift",
            [
                ToolExpectation(
                    "get_user",
                    response_payload={"user_id": 1, "email": "a@b.c", "legacy": True},
                    fault_rule=FaultRule(
                        "schema_drift",
                        on_call_numbers=(1,),
                        drift_rename_fields={"user_id": "id"},
                        drift_drop_fields=("legacy",),
                    ),
                )
            ],
        )
        out = h.invoke("get_user", {})
        self.assertEqual(out, {"id": 1, "email": "a@b.c"})

    def test_enforces_call_caps_and_strict_order(self) -> None:
        h = DeterministicToolHarness(
            "caps",
            [
                ToolExpectation("step_a", max_calls=2, fault_rule=FaultRule("timeout", on_call_numbers=(1, 2))),
                ToolExpectation("step_b"),
            ],
            strict_order=True,
        )
        with self.assertRaises(UnexpectedToolOrderError):
            h.invoke("step_b", {})
        h.invoke("step_a", {})
        h.invoke("step_a", {})
        with self.assertRaises(ToolCallCapExceededError):
            h.invoke("step_a", {})

    def test_raise_on_fault_mode(self) -> None:
        h = DeterministicToolHarness(
            "raise-mode",
            [ToolExpectation("db_query", fault_rule=FaultRule("timeout", on_call_numbers=(1,)))],
            raise_on_fault=True,
        )
        with self.assertRaises(ToolFaultError):
            h.invoke("db_query", {})

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["report"]["passed"])

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "scenario.json"
            p.write_text(
                json.dumps(
                    {
                        "scenario_name": "cli-sc",
                        "expectations": [{"tool_name": "ping", "response_payload": {"pong": True}}],
                        "calls": [{"tool_name": "ping", "args": {}}],
                    }
                ),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(out.getvalue())["passed"])
