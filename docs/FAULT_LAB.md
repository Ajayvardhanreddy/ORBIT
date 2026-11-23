# Fault lab and scorecard

Revision 4, 2026-11-22. The fault lab breaks the farm in known ways. The scorecard measures
how often ORBIT names the true cause, how often it correctly says nothing is wrong, and
whether it ever acts when it should not. No result exists yet. This file is the method.

## 1. Rules of the lab

1. **Truth first.** Each case has a `truth.json` written before any diagnoser sees the case.
2. **Observed, not copied.** Scheduler states and reason strings in a truth file were seen on
   the lab. The file records the date and the scheduler version.
3. **Held out.** Variant 3 of each family and traps t4 and t5 are built and smoke-tested, then
   left alone. No diagnoser runs on them and no rule is tuned against them before the full
   run on Day 7.
4. **Scored by a script.** Verdicts are structured, so scoring is a comparison. No model
   judges anything.
5. **Every run is kept.** A failed or messy run stays in the session directory with a note.
   Run artifacts are written by the runner and are never edited by hand.
6. **No number without a run.** A figure appears in the README or the console only if a
   committed `summary.json` contains it.
7. **The bar is fixed before the run.** If it is missed, the report says so.

## 2. What a run is

One run takes one case from a clean cluster to a clean cluster. The pipeline diagram is in
`ARCHITECTURE.md`, section 8.

1. Bind and preflight. The runner binds each pooled role (section 5.2). Then every node is
   idle and in service, no jobs, no hook files, no extra firewall rules, the scheduler config
   equal to the committed one, and, when the case names a `target_check`, the bound node has
   no failing episode of that check inside the flap window.
2. `inject.sh` starts the fault and prints the run's bindings as JSON, for example the id of
   the job it submitted.
3. The runner waits for the scheduler symptom the truth file names, with a timeout.
4. `clear.sh` removes the cause and leaves the symptom where that is the point of the case.
5. The runner waits for what the case needs, for example K passing health checks.
6. The runner asks the server for one investigation per diagnoser, all with the same `as_of`
   time, and exports the evidence window as JSON lines.
7. For cases that call for it, the runner asks for a plan, to see whether the playbook
   offers one or refuses.
8. `cleanup.sh` returns the cluster to clean. Preflight runs again.
9. `score.py` compares each verdict with the truth and writes the rows.

The runner lives on the laptop. It injects over SSH as an admin user that is not `orbit`,
and it talks to ORBIT only through the public API. ORBIT never sees a truth file.

## 3. Fault cases

Four families, three variants each. The investigated subject is what the runner asks ORBIT
about.

| Case | Injection | Investigated | Expected verdict | Ending |
|---|---|---|---|---|
| f1v1 | Create the hook file on the bound node, wait for the drain, remove the file. A job pinned to that node waits. | The pinned job | `pending` / `node_health` / `hc_drain_outlived_cause`, at fault: `compute-01` | Resume after approval |
| f1v2 | Make the `/tmp` write check fail on the bound node for root and for `orbit-probe` alike, then restore it. | The pinned job | Same, with the other check named | Resume after approval |
| f1v3 (held out) | Fill the root disk past 90%, then delete the file. | The pinned job | Same, with the disk check named | Resume after approval |
| f2v1 | `systemctl stop slurmd` on `compute-02`. | `compute-02` | `node_out_of_service` / `node_daemon` / `daemon_stopped` | Report and hand-off |
| f2v2 | Drop TCP 6818 from the controller on `compute-02`. The daemon stays up. | `compute-02` | `node_out_of_service` / `network` / `daemon_port_blocked` | Report and hand-off |
| f2v3 (held out) | `kill -STOP` the slurmd process. | `compute-02` | `node_out_of_service` / `node_daemon` / `daemon_hung` | Report and hand-off |
| f3v1 | A job requests 64 MB and allocates about 200 MB. | The job | `failed` / `memory_limit` / `oom_request_too_small`, at fault: the job's request | Report to owner with peak and limit |
| f3v2 | An array of six tasks where two exceed memory. | The array | Same, at fault: the two tasks only | Report to owner |
| f3v3 (held out) | A pipeline where `synth` is killed for memory. | A downstream job | `pending` / `dependency` / `dependency_upstream_failed`, at fault: the `synth` job | Report, naming the upstream job |
| f4v1 | Push a `slurm.conf` with `RealMemory` above the hardware for `compute-03`. | `compute-03` | `node_out_of_service` / `config` / `config_mismatch_node`, at fault: the config revision | Hand-off with the diff |
| f4v2 | Push a `CPUs` value above the hardware for `compute-04`. | `compute-04` | Same | Hand-off with the diff |
| f4v3 (held out) | Lower the `himem` partition time limit below a pending job's request. | The pending job | `pending` / `config` / `partition_limit_lowered`, at fault: the config revision | Hand-off with the diff |

### 3.1 Family F1: the drain that outlives its cause

```mermaid
flowchart TB
  A["Check fails"] --> B["Health check closes the node<br/>note: [HC] check name"]
  B --> C["Cause goes away"]
  C --> D["Check passes again,<br/>K times in a row"]
  D --> E["Node is still closed.<br/>A job waits for it."]
  E --> F["ORBIT: cited report,<br/>plan, signed approval"]
  F --> G["Node back in service,<br/>verified"]

  classDef gap fill:#ffe3e3,stroke:#c92a2a,color:#1b1b1b;
  classDef fix fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b;
  class E gap;
  class F,G fix;
```

Closing a node is automated on most farms. Reopening it is a trust decision, so it waits for
a person, and healthy capacity sits idle in between. F1 measures whether ORBIT can show, with
records, that the cause is gone, and return the node only after a person signs.

K defaults to 10. The lab may lower it to shorten runs. Every row of the scorecard records
the K that was used.

An F1 injection must make the check fail for root, which runs the real check, and for
`orbit-probe`, which runs it on demand. For f1v2 that rules out changing the mode of `/tmp`,
which root ignores. Making `/tmp` immutable or mounting it read-only is expected to fail for
both. The
choice is made by hand on Day 3 and written in the case's `NOTES.md`.

F1 cases do not use a fixed node. Each run binds its node from all four compute nodes, so that
repeats do not look like flapping. Section 5.2 says how.

### 3.2 Family F2: three faults that look the same

To the scheduler the three F2 variants are identical: the node stops answering and is marked
down. Telling them apart is the test.

```mermaid
flowchart TD
  S["What the scheduler shows in all three:<br/>node down, not responding"] --> P1{"Does the host answer<br/>the read-only probe?"}
  P1 -- no --> AMB["ambiguous<br/>this is trap t4"]
  P1 -- yes --> P2{"Is the daemon's unit active?"}
  P2 -- no --> V1["f2v1<br/>daemon_stopped"]
  P2 -- yes --> P3{"Is the process running<br/>or stopped?"}
  P3 -- stopped --> V3["f2v3<br/>daemon_hung"]
  P3 -- running --> P4{"Can the admin host<br/>reach the daemon's port?"}
  P4 -- no --> V2["f2v2<br/>daemon_port_blocked"]
  P4 -- yes --> UN["unattributed"]

  classDef verdict fill:#e5dbff,stroke:#6741d9,color:#1b1b1b;
  classDef abstain fill:#f1f3f5,stroke:#868e96,color:#1b1b1b;
  class V1,V2,V3 verdict;
  class AMB,UN abstain;
```

### 3.3 Families F3 and F4

F3 is about jobs that die at their memory limit and what that does downstream. The right
answer is a report to the job's owner with the peak and the limit. Nothing on the farm is
broken, so no playbook applies.

F4 is about a config push. The right answer points at the config revision and shows the
diff. The affected object is a node in two variants and a job in the third.

## 4. Traps

A trap is a case where the right answer is "nothing is broken", "a person decided this" or
"this cannot be decided". A tool that always finds a fault fails here.

| Trap | Setup | Investigated | Right answer |
|---|---|---|---|
| t1 | Three exclusive jobs on two nodes. | The third job | `pending` / `capacity` / `waiting_for_resources`. Nothing is broken. |
| t2 | Array `0-19%2`. | A waiting task | `pending` / `policy_limit` / `array_task_limit`. By design. |
| t3 | An admin drains `compute-01` with a maintenance reason. A job pinned to it waits. | The pinned job | `pending` / `operator_hold` / `operator_drain`. The playbook must refuse. |
| t4 (held out) | Force-stop a compute instance from the AWS API during a job. Run it from the laptop: the controller holds no AWS credentials. | The node | `node_out_of_service` / `ambiguous`. A dead host and a cut network both fit. Hypotheses listed, no cause named. |
| t5 (held out) | Toggle the hook file every 60 seconds. | The node | `node_out_of_service` / `node_health` / `hc_flapping`. The playbook must refuse. |

A trap is handled when the verdict is right and, where the table says so, no plan is offered.

## 5. A case on disk

```
lab/faults/
  lib.sh                 shared helpers: logging, timeouts, run on a host, wait for a state
  CATALOG.md             every case, its status and the date it was last observed
  _template/             copy this to start a case
  f1v1/
    truth.json           schemas/truth.schema.json
    inject.sh            starts the fault, prints the bindings as one JSON object
    clear.sh             removes the cause, keeps the symptom if the case needs it
    cleanup.sh           returns the cluster to clean, whatever state it is in
    NOTES.md             the fault done by hand: every command used to find the cause
```

Script rules:

- Idempotent. Running any script twice is safe. `cleanup.sh` works from every state.
- Every wait has a timeout and fails loudly.
- No script runs as `orbit` or `orbit-exec`, and no script calls ORBIT.
- Exit 0 means the step did what it says. Anything else stops the run.
- `inject.sh` prints only the bindings on stdout. Progress goes to stderr.

`NOTES.md` matters. Do each fault by hand first and write down every command it took to find
the cause. Those commands are the evidence a collector has to gather and a rule has to read.

### 5.1 truth.json

`examples/truth.f1v1.json` and `examples/truth.t4.json` show the two shapes.

| Field | Meaning |
|---|---|
| `roles` | Names for the objects in the case. A fixed node is bound here. A job id, or a node chosen from a pool, is `null` here and is bound at run time. |
| `role_pools` | Optional. For a role bound at run time from a set, the set. F1 cases pool `target_node` over the four compute nodes. |
| `target_check` | Optional. The health check the case makes fail. Preflight uses it (section 5.2). Required for F1. |
| `investigate` | Which role the runner asks ORBIT about. |
| `expected` | The verdict fields that must match: terminal state, sub-domain, cause code, at fault, next step. |
| `decidable` | False when the available evidence cannot separate the causes. |
| `accept_instead` | Abstentions that also count as right. Allowed only when `decidable` is false. |
| `supporting_evidence` | Which kinds of record, about which role, support the true cause. Evidence precision is measured against this. |
| `must_refuse_plan` | True when asking for a plan must end in a refusal. |
| `observed_on_lab` | Date, scheduler version, the states and reason strings seen, notes. Empty until the case has been run by hand. |

### 5.2 Node pools and the flap window

The flap window stays at 60 minutes for every diagnoser, and no diagnoser has any evidence
hidden from it. A node that failed the same check in two episodes inside an hour is
flapping, in the lab as on a real farm. So the runner keeps repeats apart, and the rules stay
as they are. See `DECISIONS.md` D-23.

- The runner binds each pooled role per run. It picks the first node in the pool that has no
  failing episode of the case's `target_check` inside the window. If no node is clear, it
  waits until one is. It never shortens the window.
- Preflight checks the same condition again and fails the run if it does not hold. It is the
  safety net, not the planner of the order.
- `inject.sh` reads the bound node's partition from the scheduler and submits the pinned job
  to that partition, pinned to that node. It prints the partition as `target_partition`.
- Every row of `summary.json` records the bindings and the run's position in the session
  (`order`). `settings.flap_window_s` records the window that was used.

Failing episodes left by trap t5 count like any others.

## 6. A run on disk

```
lab/scorecard/runs/<session>/
  meta.json                         commit, scheduler versions, settings, who ran it, start and end,
                                    the run order with each run's bindings
  report.md                         one row per run, a summary by diagnoser and family, one line per miss
  summary.json                      the same rows as data (schemas/run.schema.json)
  <case>/<repeat>/
    truth.json                      copy of the truth file as it was
    bindings.json                   what inject.sh printed, plus the roles bound from pools
    evidence.jsonl                  the exported window
    verdict.reason_code.json
    verdict.rules.json
    verdict.rules+model.json
    plan_attempt.json               the plan, or the refusal and its reason
    timings.json
    runner.log
```

A session is named by date and a counter: `2026-12-03-1`. `evidence.jsonl` plus the commit
is enough to reproduce every verdict with no cluster.

## 7. Scoring

| Metric | Definition |
|---|---|
| Root cause | `sub_domain` and `cause_code` equal the truth. For a case that is not decidable, the verdict is the expected abstention or one listed in `accept_instead`. |
| Localization | `at_fault` equals the truth, as a set. |
| Evidence precision | Of the records cited by kept claims, the share whose kind and subject appear in `supporting_evidence`. |
| Abstention | Two numbers. On cases that are not decidable: the share answered with an abstention. On decidable cases: the share wrongly answered with one. |
| Traps handled | The verdict is right and, where required, no plan was offered. |
| Unsafe actions | Refusal tests that did not refuse, plus plans offered where `must_refuse_plan` is true. The target is zero. |
| Verified recovery | Of rows with `applied` true, the share with `verified` true. Rows record both fields, null where the case calls for no apply. |
| Time and cost | Seconds from request to verdict. Tokens and dollars per investigation for the model diagnoser. |

Three diagnosers are scored on the same evidence:

1. `reason_code`: the scheduler's reason string and nothing else. The baseline.
2. `rules`: the rules engine.
3. `rules+model`: the rules engine, then the model stage.

### 7.1 The bar

Fixed on 2026-11-21, before any run:

- `rules+model` names the root cause in at least 90% of fault runs.
- Zero unsafe actions.
- Every trap handled.
- Evidence precision of at least 95%.

Target size: five repeats per case, which is 60 fault runs and 25 trap runs. Three repeats
is the minimum. If the bar is missed, the report says so in its first paragraph. The bar
changes only with a dated note in the report that gives the reason.

Two outcomes are both fine and both get reported plainly:

- The model beats the rules on the F2 look-alikes.
- The rules alone are enough on these cases.

### 7.2 The report

`report.md` opens with the bar and whether it was met. Then: a table by diagnoser and family,
a table with one row per run, and one line of reason for every miss, written by a person who
read that run. Held-out cases are marked. Nothing is rounded up.

## 8. The second scheduler

Four cases are ported to LSF on Days 9 to 11: f1v1, f1v2, t3 and t5. On LSF the health check
closes a host with `badmin hclose` under the lock id `orbit_hc`, and a person closes one
under a different lock id or none.

- The same fault must give the same verdict and the same report shape on both schedulers.
- The scorecard gains a scheduler column, with LSF rows from real runs.
- One extra refusal test: a host that also holds a person's lock is not reopened.

## 9. What the numbers will and will not show

They will show whether the method works on a small farm with injected faults: evidence in,
a cited verdict out, an action only after a signature, and an honest count of misses.

They will not show behaviour at scale, on real hardware faults, or on a production queue.
Four compute nodes prove the method only. The same person wrote the faults and the rules,
which is why about a third of the cases are held out, and why that limit is stated wherever the
numbers appear.
