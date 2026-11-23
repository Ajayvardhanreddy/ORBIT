# ORBIT

Fault investigation and supervised recovery for batch compute farms.

A scheduler tells you a job is pending and gives a reason code. The cause is usually somewhere
else: node health, a daemon, the network, a config push, a memory limit. ORBIT records what the
scheduler and the nodes say, reaches a verdict from rules, writes a report in which every
statement cites a stored record, and can return one class of drained node to service after a
person signs the exact plan.

It targets Slurm first and LSF second, on a small lab, and it comes with a fault lab and a
scorecard that measure how often its verdicts are right.

## Status

**Designed, not built.** There are no results yet, so this README contains none.

| Exists today | Not built yet |
|---|---|
| The design, the data contracts, the test method and a day-by-day build plan | Collectors, the server, the rules, the model stage |
| A tested core: sortable ids, canonical JSON, SSH signature calls | The executor and the root-owned wrapper |
| JSON Schemas with samples, and the `orbit` command skeleton with `orbit doctor` | The fault cases, the scorecard, the console |
| The Slurm lab it attaches to, in `farm/` | The LSF lab |

[`docs/BUILD_LOG.md`](docs/BUILD_LOG.md) says where the build stands. When the first scorecard
run is committed, this section will lead with it.

## How it is put together

![ORBIT architecture: the operator's laptop holds the orbit command and the signing key, the server host holds orbit-server, and the cell holds orbit-agent, orbit-exec and the root-owned wrapper orbit-run.](docs/diagrams/orbit-architecture.svg)

ORBIT is split by what each part is allowed to do.

- **`orbit-agent`** runs next to the scheduler as an unprivileged user. It reads state, logs,
  config and node probes, and pushes evidence out. It cannot change anything.
- **`orbit-server`** runs on its own host. It stores evidence, runs the rules, optionally asks
  a model for extra cited evidence and wording, validates every claim, and freezes plans. It
  holds no scheduler credential and no key that can approve.
- **`orbit-exec`** and the root-owned wrapper **`orbit-run`** live next to the scheduler. They
  act only on a plan a person has signed with their own SSH key, and the wrapper verifies that
  signature itself before running its one command.
- **`orbit`** is the command on the operator's laptop: `why`, `plan`, `approve`, `apply`,
  `verify`.

If the server or the model is fully compromised, it can write a false report. It cannot make
the farm change, with one bounded exception. A signed resume also authorises one redrain of
the same nodes, within 30 minutes of the resume as the wrapper recorded it. The server
decides when to ask for it. So the server, the `orbit-exec` user, or anyone who can tamper
with the executor's plain-HTTP connection in the lab can drain again, once, the nodes ORBIT
resumed in the last 30 minutes, and nothing else. The mode and the acknowledgement switch
still apply.

The full design, with sequence and state diagrams, is in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Design rules

1. **Read-only by construction.** The agent's user cannot change scheduler state.
2. **Rules first.** A deterministic verdict is stored before any model call.
3. **The model never decides.** It may add cited evidence and wording.
4. **Every claim cites records.** A validator drops the ones that do not.
5. **"Not determined" is a valid result.** `ambiguous` and `unattributed` are answers.
6. **Observe by default.** Acting needs an explicit switch on the scheduler's side and a
   signature for each plan.
7. **One command shape per scheduler,** run by a wrapper that checks the signature itself.
8. **Verify after acting,** with code that shares nothing with the executor.
9. **No number without a run.** Results come from committed run artifacts only.
10. **Label what is synthetic.**

## How it will be judged

The fault lab injects known faults and compares each verdict with a truth file written
beforehand. Scoring is a script, not a model.

- Four fault families with three variants each, and five traps where the right answer is
  "nothing is broken", "a person decided this" or "this cannot be decided".
- About a third of the cases are held out until the full run.
- Three diagnosers on the same evidence: the scheduler's reason code alone, the rules, and the
  rules plus a model.
- The bar was fixed before any run: at least 90% root cause for rules plus model, zero unsafe
  actions, every trap handled, at least 95% evidence precision. If it is missed, the report
  will say so.

The method is in [`docs/FAULT_LAB.md`](docs/FAULT_LAB.md).

## Try what exists

```
make setup        # creates .venv and installs the package
make check        # lint, text check, shell check, tests
.venv/bin/orbit doctor
```

`orbit doctor` checks Python and makes a throwaway SSH key to prove that an approval signature
verifies and that a changed document does not.

## Repository

```
src/orbit/    the package: core is built, the rest is laid out with its rules
sbin/         contracts for the root-owned wrapper and the node probe
schemas/      JSON Schemas          examples/   one valid sample per schema
lab/          fault cases and the scorecard (templates so far)
deploy/       server host, compose, site install, Helm chart (not built)
farm/         the Slurm lab ORBIT attaches to
docs/         design, contracts, test method, build plan, decisions, research
tests/        unit tests. None needs a cluster.
```

| Document | What it answers |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | What runs where, who trusts whom, and why |
| [`docs/DATA_CONTRACTS.md`](docs/DATA_CONTRACTS.md) | Record shapes, ids, the API, the approval format, reason codes |
| [`docs/FAULT_LAB.md`](docs/FAULT_LAB.md) | Fault cases, truth files, scoring, the bar |
| [`docs/BUILD_PLAN.md`](docs/BUILD_PLAN.md) | The order of work and how each day is judged done |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | Each design choice, with what else was considered |
| [`docs/RESEARCH.md`](docs/RESEARCH.md) | Related tools and what ORBIT borrows from them |
| [`docs/GLOSSARY.md`](docs/GLOSSARY.md) | Words with one fixed meaning |

[`docs/concept/ORBIT_Redesign.html`](docs/concept/ORBIT_Redesign.html) is the concept page
that came before the design. Open it in a browser. Its numbers are illustrative, and it
calls an approval a token. The design makes that token concrete: an approval document signed
with the operator's SSH key.

## Limits

- The lab is four small compute nodes. It proves a method, not behaviour at scale.
- Faults are injected, and the same person writes the faults and the rules. Held-out cases
  reduce that problem and do not remove it.
- v0.1 has one playbook: returning a node that the health check closed and whose cause has
  cleared. Everything else ends in a report and a hand-off to a person.
- Inside the lab network the API is plain HTTP with bearer tokens. A real site needs TLS with
  client certificates. See [`docs/DECISIONS.md`](docs/DECISIONS.md), D-06.

## Related work

ORBIT borrows its conventions from tools NVIDIA has published for GPU training jobs: a rules
engine that produces a verdict with an evidence trail, observe mode by default, and scoring
against injected faults. It applies them to a part of a batch farm those tools do not
describe: jobs that never start, and drained nodes that are healthy again. The comparison and
the links are in [`docs/RESEARCH.md`](docs/RESEARCH.md).
