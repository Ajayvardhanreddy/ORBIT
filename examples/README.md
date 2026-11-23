# Examples

Hand-written samples that show the shape of each document. They are not lab output and they
are not results. Anything that would name a commit says `sample` instead.

| File | Schema | What it shows |
|---|---|---|
| `evidence.health-check-run.json` | `schemas/evidence.schema.json` | One failing run of the node health check |
| `evidence.node-out-of-service.json` | `schemas/evidence.schema.json` | The recorder seeing the node leave service |
| `verdict.f1v1.json` | `schemas/verdict.schema.json` | A rules verdict for a job that waits on a node whose fault has cleared |
| `plan.f1v1.json` | `schemas/plan.schema.json` | The frozen plan for that verdict |
| `approval.f1v1.json` | `schemas/approval.schema.json` | The document an operator would sign for that plan |
| `truth.f1v1.json` | `schemas/truth.schema.json` | The truth file of fault case f1v1 |
| `truth.t4.json` | `schemas/truth.schema.json` | The truth file of a case with no decidable cause |
| `run.f1v1.json` | `schemas/run.schema.json` | One scorecard row. The values are made up to show the shape. |
| `canonical-vectors.json` | none | Test vectors for canonical JSON |

All samples tell one story: at 14:14:07Z on 2026-11-21 the health check on `compute-01` fails
and closes the node, job 1234 waits for that node, the cause clears at 14:19:40Z, the check
passes ten times, and an operator approves returning the node to service.

`tests/test_schemas.py` validates every file against its schema. It also checks that
`approval.f1v1.json` carries the real SHA-256 of `plan.f1v1.json`, so the two cannot drift.
If you change the plan sample, run `python scripts/refresh_examples.py`.
