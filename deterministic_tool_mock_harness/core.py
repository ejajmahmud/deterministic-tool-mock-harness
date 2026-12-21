"""Stateful deterministic tool-call mock harness with fault injection and caps."""
import copy
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


class MockHarnessError(RuntimeError):
    """Base error for deterministic tool mock harness failures."""


class ToolCallCapExceededError(MockHarnessError):
    """Raised when a tool exceeds its configured call-count cap."""


class UnexpectedToolOrderError(MockHarnessError):
    """Raised when a tool call violates ordered expectations or arg matchers."""


class ToolFaultError(MockHarnessError):
    """Raised when a deterministic fault is injected and raise_on_fault=True."""


VALID_FAULTS = frozenset({"rate_limit_429", "timeout", "schema_drift"})
VALID_MATCH_MODES = frozenset({"exact", "subset", "keys_only", "any"})


@dataclass(frozen=True)
class FaultRule:
    """Deterministic fault injection schedule keyed by per-expectation call index (1-based)."""

    fault_type: str
    on_call_numbers: Tuple[int, ...] = (1,)
    status_code: int = 429
    message: str = ""
    drift_rename_fields: Dict[str, str] = field(default_factory=dict)
    drift_drop_fields: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.fault_type not in VALID_FAULTS:
            raise MockHarnessError(f"Unsupported fault_type '{self.fault_type}'.")


@dataclass(frozen=True)
class ToolExpectation:
    """Expected tool call contract, mock response, cap, and optional fault rule."""

    tool_name: str
    expected_args: Dict[str, Any] = field(default_factory=dict)
    match_mode: str = "subset"
    response_payload: Dict[str, Any] = field(default_factory=dict)
    max_calls: int = 10
    required: bool = True
    fault_rule: Optional[FaultRule] = None

    def __post_init__(self) -> None:
        if not self.tool_name or not str(self.tool_name).strip():
            raise MockHarnessError("tool_name must be non-empty.")
        if self.match_mode not in VALID_MATCH_MODES:
            raise MockHarnessError(f"Unsupported match_mode '{self.match_mode}'.")
        if self.max_calls <= 0:
            raise MockHarnessError("max_calls must be positive.")


@dataclass(frozen=True)
class RecordedCall:
    """Trace record for one tool invocation handled by the mock harness."""

    seq_index: int
    tool_name: str
    args: Dict[str, Any]
    outcome: str
    status_code: int
    response: Dict[str, Any]
    fault_injected: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq_index": self.seq_index,
            "tool_name": self.tool_name,
            "args": self.args,
            "outcome": self.outcome,
            "status_code": self.status_code,
            "response": self.response,
            "fault_injected": self.fault_injected,
        }


@dataclass(frozen=True)
class HarnessReport:
    """Verification summary emitted at the end of a test scenario."""

    scenario_name: str
    total_calls: int
    succeeded_calls: int
    faulted_calls: int
    cap_exceeded_calls: int
    out_of_order_count: int
    expectations_met: int
    expectations_total: int
    missing_expectations: Tuple[str, ...]
    trace: Tuple[RecordedCall, ...]
    passed: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_name": self.scenario_name,
            "total_calls": self.total_calls,
            "succeeded_calls": self.succeeded_calls,
            "faulted_calls": self.faulted_calls,
            "cap_exceeded_calls": self.cap_exceeded_calls,
            "out_of_order_count": self.out_of_order_count,
            "expectations_met": self.expectations_met,
            "expectations_total": self.expectations_total,
            "missing_expectations": list(self.missing_expectations),
            "trace": [t.to_dict() for t in self.trace],
            "passed": self.passed,
        }


def _args_match(expected: Dict[str, Any], actual: Dict[str, Any], mode: str) -> bool:
    if mode == "any":
        return True
    if mode == "exact":
        return actual == expected
    if mode == "keys_only":
        return set(expected.keys()).issubset(set(actual.keys()))
    # subset
    for k, v in expected.items():
        if k not in actual or actual[k] != v:
            return False
    return True


def _apply_schema_drift(payload: Dict[str, Any], rule: FaultRule) -> Dict[str, Any]:
    drifted = copy.deepcopy(payload)
    for k in rule.drift_drop_fields:
        drifted.pop(k, None)
    for old_k, new_k in rule.drift_rename_fields.items():
        if old_k in drifted:
            drifted[new_k] = drifted.pop(old_k)
    return drifted


class DeterministicToolHarness:
    """Stateful mock harness enforcing ordered tool expectations, caps, and fault injection."""

    def __init__(
        self,
        scenario_name: str,
        expectations: Sequence[ToolExpectation],
        strict_order: bool = True,
        raise_on_fault: bool = False,
        global_tool_caps: Optional[Dict[str, int]] = None,
    ) -> None:
        if not scenario_name or not scenario_name.strip():
            raise MockHarnessError("scenario_name must be non-empty.")
        if not expectations:
            raise MockHarnessError("expectations must contain at least one ToolExpectation.")
        self.scenario_name = scenario_name.strip()
        self.expectations = list(expectations)
        self.strict_order = strict_order
        self.raise_on_fault = raise_on_fault
        self.global_tool_caps = dict(global_tool_caps or {})

        self._cursor = 0
        self._tool_counts: Dict[str, int] = defaultdict(int)
        self._exp_call_counts: Dict[int, int] = defaultdict(int)
        self._exp_succeeded: Dict[int, bool] = {}
        self._trace: List[RecordedCall] = []
        self._out_of_order_count = 0
        self._cap_exceeded_count = 0

    def _find_expectation_index(self, tool_name: str, args: Dict[str, Any]) -> Optional[int]:
        if self.strict_order:
            if self._cursor < len(self.expectations):
                exp = self.expectations[self._cursor]
                if exp.tool_name == tool_name and _args_match(exp.expected_args, args, exp.match_mode):
                    return self._cursor
            return None

        for idx, exp in enumerate(self.expectations):
            if exp.tool_name == tool_name and _args_match(exp.expected_args, args, exp.match_mode):
                if not self._exp_succeeded.get(idx, False):
                    return idx
        for idx, exp in enumerate(self.expectations):
            if exp.tool_name == tool_name and _args_match(exp.expected_args, args, exp.match_mode):
                return idx
        return None

    def invoke(self, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Invoke a mocked tool and receive deterministic response or injected fault."""
        call_args = dict(args or {})
        seq = len(self._trace)

        self._tool_counts[tool_name] += 1
        global_cap = self.global_tool_caps.get(tool_name)
        if global_cap is not None and self._tool_counts[tool_name] > global_cap:
            self._cap_exceeded_count += 1
            raise ToolCallCapExceededError(
                f"Tool '{tool_name}' exceeded global cap {global_cap} at call {self._tool_counts[tool_name]}."
            )

        exp_idx = self._find_expectation_index(tool_name, call_args)
        if exp_idx is None:
            self._out_of_order_count += 1
            raise UnexpectedToolOrderError(
                f"Unexpected call to '{tool_name}' with args={call_args} at cursor={self._cursor}."
            )

        exp = self.expectations[exp_idx]
        self._exp_call_counts[exp_idx] += 1
        call_num = self._exp_call_counts[exp_idx]
        if call_num > exp.max_calls:
            self._cap_exceeded_count += 1
            raise ToolCallCapExceededError(
                f"Tool '{tool_name}' exceeded expectation max_calls={exp.max_calls}."
            )

        rule = exp.fault_rule
        if rule is not None and call_num in rule.on_call_numbers:
            if rule.fault_type == "schema_drift":
                drifted = _apply_schema_drift(exp.response_payload, rule)
                self._trace.append(
                    RecordedCall(seq, tool_name, call_args, "schema_drift", 200, drifted, "schema_drift")
                )
                self._exp_succeeded[exp_idx] = True
                if self.strict_order and self._cursor == exp_idx:
                    self._cursor += 1
                return drifted

            status = 504 if rule.fault_type == "timeout" else rule.status_code
            msg = rule.message or (
                "Simulated upstream timeout" if rule.fault_type == "timeout" else "Simulated 429 rate limit"
            )
            err_payload = {"status": status, "error": rule.fault_type, "message": msg, "retryable": True}
            self._trace.append(
                RecordedCall(seq, tool_name, call_args, "fault", status, err_payload, rule.fault_type)
            )
            if self.raise_on_fault:
                raise ToolFaultError(f"{rule.fault_type} ({status}): {msg}")
            return err_payload

        payload = copy.deepcopy(exp.response_payload)
        self._trace.append(RecordedCall(seq, tool_name, call_args, "ok", 200, payload, None))
        self._exp_succeeded[exp_idx] = True
        if self.strict_order and self._cursor == exp_idx:
            self._cursor += 1
        return payload

    def replay_calls(self, calls: Sequence[Tuple[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """Execute a sequence of (tool_name, args) tuples through the mock harness."""
        return [self.invoke(name, args) for name, args in calls]

    def verify(self) -> HarnessReport:
        """Verify all required expectations were fulfilled without order or cap violations."""
        missing: List[str] = []
        met = 0
        for idx, exp in enumerate(self.expectations):
            if self._exp_succeeded.get(idx, False):
                met += 1
            elif exp.required:
                missing.append(f"{idx}:{exp.tool_name}")

        succeeded = sum(1 for r in self._trace if r.outcome == "ok")
        faulted = sum(1 for r in self._trace if r.outcome in {"fault", "schema_drift"})
        passed = not missing and self._out_of_order_count == 0 and self._cap_exceeded_count == 0
        return HarnessReport(
            scenario_name=self.scenario_name,
            total_calls=len(self._trace),
            succeeded_calls=succeeded,
            faulted_calls=faulted,
            cap_exceeded_calls=self._cap_exceeded_count,
            out_of_order_count=self._out_of_order_count,
            expectations_met=met,
            expectations_total=len(self.expectations),
            missing_expectations=tuple(missing),
            trace=tuple(self._trace),
            passed=passed,
        )
