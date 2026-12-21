# Deterministic Tool Mock Harness ⚡

<p align="center">
  <img src="assets/architecture.svg" alt="Deterministic Tool Mock Harness Architecture" width="100%">
</p>

<p align="center">
  <a href="https://github.com/ejajmahmud/deterministic-tool-mock-harness/releases"><img src="https://img.shields.io/github/v/release/ejajmahmud/deterministic-tool-mock-harness?color=blue&label=version" alt="GitHub release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.9+-3776AB.svg?style=flat&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <a href="https://github.com/ejajmahmud/deterministic-tool-mock-harness/actions"><img src="https://img.shields.io/badge/tests-passing-brightgreen.svg" alt="Tests"></a>
</p>

**Deterministic Tool Mock Harness** is a production-ready developer tool and connector: Provides a stateful deterministic tool-call mock harness with ordered call expectations, fault injection for 429 rate limits, timeouts, and schema drift, and per-tool call caps.

---

## 🚀 Problem Statement

Agent unit tests break unpredictably when backed by live APIs or naive static mocks that ignore call ordering, retry storms, schema drift, and rate-limit recovery paths.

---

## ⚡ Architecture Flow

```mermaid
flowchart LR
    Call["Agent Tool Invocation"] --> Cap["Per-Tool Call Cap Guard"]
    Cap --> Order["Ordered Expectation Matcher"]
    Order --> Fault["Deterministic Fault Injector"]
    Fault -->|429 / Timeout| Err["Deterministic Error / Retry"]
    Fault -->|Schema Drift| Drift["Mutated Payload Response"]
    Fault -->|Clean| Ok["Expected Mock Payload"]
    Err --> Trace["Replay & Verification Report"]
    Drift --> Trace
    Ok --> Trace
```

---

## 📊 Performance Benchmarks

| Metric | Live Sandbox API | Stateless Dict Mock | Deterministic Tool Harness | Improvement |
|---|---|---|---|---|
| 429 & Timeout Retry Coverage | Flaky / rate-limited | Untestable | 100% deterministic by call index | **Reproducible chaos tests** |
| Retry Storm Cap Guard | None (runaway billing) | None | Hard per-tool `max_calls` cap | **Blocks infinite tool loops** |
| Schema Drift Simulation | Never triggered in CI | Manual fixture copies | Declarative key drop/rename rules | **Tests agent parser safety** |

---

## 🛠️ Installation & Quickstart

```bash
pip install deterministic_tool_mock_harness
```

### Python API

```python
from deterministic_tool_mock_harness import (
    DeterministicToolHarness,
    FaultRule,
    ToolExpectation,
)

harness = DeterministicToolHarness(
    scenario_name="search-retry",
    expectations=[
        ToolExpectation(
            tool_name="web_search",
            expected_args={"q": "pydantic v2"},
            match_mode="subset",
            response_payload={"results": ["doc1"]},
            max_calls=3,
            fault_rule=FaultRule(fault_type="rate_limit_429", on_call_numbers=(1,)),
        )
    ],
)
r1 = harness.invoke("web_search", {"q": "pydantic v2"})
r2 = harness.invoke("web_search", {"q": "pydantic v2"})
print(r1["status"], r2["results"], harness.verify().passed)
```

### CLI Usage

```bash
deterministic-tool-mock-harness --help
```

---

## 📄 License

MIT License © 2026 Ejaj Mahmud
