"""CLI entrypoint for deterministic-tool-mock-harness."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import (
    DeterministicToolHarness,
    FaultRule,
    MockHarnessError,
    ToolExpectation,
)


def _run_demo() -> Dict[str, Any]:
    expectations = [
        ToolExpectation(
            tool_name="fetch_issue",
            expected_args={"id": 42},
            match_mode="subset",
            response_payload={"id": 42, "title": "Fix race condition", "status": "open"},
            max_calls=3,
            fault_rule=FaultRule(fault_type="rate_limit_429", on_call_numbers=(1,)),
        ),
        ToolExpectation(
            tool_name="post_comment",
            expected_args={"id": 42},
            match_mode="subset",
            response_payload={"ok": True, "comment_id": 901},
            max_calls=2,
        ),
    ]
    harness = DeterministicToolHarness("demo-retry-flow", expectations, strict_order=True)
    harness.replay_calls(
        [
            ("fetch_issue", {"id": 42}),
            ("fetch_issue", {"id": 42}),
            ("post_comment", {"id": 42, "body": "Patched"}),
        ]
    )
    return {"demo": True, "report": harness.verify().to_dict()}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="deterministic-tool-mock-harness",
        description="Replay agent tool calls against deterministic expectations and fault rules.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in 429 retry recovery demo")
    parser.add_argument("--input", type=str, help="Path to JSON scenario with expectations and calls")
    args = parser.parse_args(argv)

    if args.demo:
        print(json.dumps(_run_demo(), indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <scenario.json> or --demo")

    try:
        raw: Dict[str, Any] = json.loads(Path(args.input).read_text(encoding="utf-8"))
        exps: List[ToolExpectation] = []
        for e in raw["expectations"]:
            fr_raw = e.get("fault_rule")
            fr = (
                FaultRule(
                    fault_type=str(fr_raw["fault_type"]),
                    on_call_numbers=tuple(int(n) for n in fr_raw.get("on_call_numbers", (1,))),
                    status_code=int(fr_raw.get("status_code", 429)),
                    message=str(fr_raw.get("message", "")),
                    drift_rename_fields=dict(fr_raw.get("drift_rename_fields", {})),
                    drift_drop_fields=tuple(fr_raw.get("drift_drop_fields", ())),
                )
                if fr_raw
                else None
            )
            exps.append(
                ToolExpectation(
                    tool_name=str(e["tool_name"]),
                    expected_args=dict(e.get("expected_args", {})),
                    match_mode=str(e.get("match_mode", "subset")),
                    response_payload=dict(e.get("response_payload", {})),
                    max_calls=int(e.get("max_calls", 10)),
                    required=bool(e.get("required", True)),
                    fault_rule=fr,
                )
            )
        harness = DeterministicToolHarness(
            scenario_name=str(raw["scenario_name"]),
            expectations=exps,
            strict_order=bool(raw.get("strict_order", True)),
        )
        calls = [(str(c["tool_name"]), dict(c.get("args", {}))) for c in raw["calls"]]
        harness.replay_calls(calls)
        report = harness.verify()
    except (OSError, KeyError, TypeError, ValueError, MockHarnessError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
