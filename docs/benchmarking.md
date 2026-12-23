---
doc_id: fusion-osagent/benchmarking
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "可复现 Computer-Use 基准", en: "Reproducible computer-use benchmarks" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-23
owner: "@dahai"
source_of_truth:
  - os_agent/benchmarks/runner.py
  - benchmarks/tasks/stub_core.json
---

# Reproducible computer-use benchmarks

## Run the deterministic baseline

```bash
fusion-osagent benchmark run \
  --tasks benchmarks/tasks/stub_core.json \
  --repeats 3 \
  --output reports/benchmarks/v1.1.4-stub-core.json
```

The task suite uses schema `1.0`. Each task requires a unique `task_id`, a
`kind`, an `expected` object and a positive finite `timeout_s`. The runner
counts every repeated attempt, enforces a timeout per attempt and writes
runtime/model/hardware fingerprints, elapsed time, steps, tokens, failure
classes and a 95% Wilson confidence interval.

The generated `reports/benchmarks/v1.1.4-stub-core.json` records 12 attempts
and 6 successful attempts. Two tasks intentionally do not pass: a business
postcondition fails despite pixel change, and a deliberately slow task times
out. A stale-target task passes only by recording `STALE_TARGET` evidence;
`STALE_TARGET` is not a runner status.

## Interpretation limits

This report exercises deterministic scoring and regression contracts. It is
not a desktop task success rate, a model comparison, or evidence of parity
with OpenAI, Anthropic, Cua or browser-use. Real comparative evaluation must
use identical tasks, environments, models, attempt counts and safety policy,
and include safety violations, host interference, privacy exposure, latency
and cost. Live GUI and VLM acceptance remains a separate release gate.

`PASS`, `FAIL`, `ERROR` and `TIMEOUT` are runner states. Business evidence
must never promote `FAIL`, `ERROR` or `TIMEOUT` to `PASS`. Pixel changes alone
do not prove business success.
