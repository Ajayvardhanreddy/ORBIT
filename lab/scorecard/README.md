# Scorecard

The scorecard runs fault cases against ORBIT and compares each verdict with the case's
truth file. The method, the metrics and the bar are in
[`docs/FAULT_LAB.md`](../../docs/FAULT_LAB.md), sections 6 and 7.

## Status

Not built. No run exists, so no result exists. The three programs arrive on these days of
[`docs/BUILD_PLAN.md`](../../docs/BUILD_PLAN.md):

| File | Day | What it does |
|---|---|---|
| `run.py` | 3 | Preflight, inject, wait, clear, ask ORBIT, export the evidence, clean up. Writes one run directory. Refuses to start from a dirty working tree. |
| `score.py` | 7 | Compares each verdict with the truth and writes `summary.json`. Plain comparison, no model. |
| `report.py` | 7 | Builds `report.md` from `summary.json`: the bar, a summary by diagnoser and family, one row per run, one line per miss. |

## What a session looks like on disk

```
runs/<session>/
  meta.json          commit, scheduler versions, settings, start and end
  report.md
  summary.json       one row per run and diagnoser (schemas/run.schema.json)
  <case>/<repeat>/
    truth.json  bindings.json  evidence.jsonl
    verdict.reason_code.json  verdict.rules.json  verdict.rules+model.json
    plan_attempt.json  timings.json  runner.log
```

`examples/run.f1v1.json` shows one row. Its values are made up to show the shape.

## Rules

- Only `run.py` and `score.py` write under `runs/`.
- Every run is kept, including the ones that failed or were cut off.
- A number may be quoted anywhere else in this repository only if a committed
  `summary.json` contains it.
