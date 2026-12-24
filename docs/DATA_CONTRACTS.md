# Data contracts

Revision 4, 2026-11-22. These are the shapes the agent, the server, the executor, the wrapper,
the CLI and the lab agree on. `schemas/` holds the machine-readable form, `examples/` holds one
valid document per schema, and `tests/test_schemas.py` checks them against each other.

If this text and a schema disagree, that is a bug. Fix both in one commit.

Sections 1, 5 and 6 are frozen: they are what a signature covers. Sections 2 to 4 and 7 to 9
are a first version. Change them when the lab shows a reason, bump the schema version, and
write one line in `DECISIONS.md`.

## 1. Conventions

### 1.1 Ids

| Thing | Form | Made by |
|---|---|---|
| Evidence record | `ev-` plus a 26 character ULID, for example `ev-01M7Z7A5YCRCX73RRAZVPTJAX8` | The agent, at observation time (`orbit.core.ids.new_id`) |
| Investigation | `INV-0042` | The server, from a counter |
| Plan | `PLAN-0118` | The server, from a counter |
| Scorecard session | `2026-12-03-1`: the date and a counter | The scorecard runner |

Evidence ids sort by creation time as plain strings. A record keeps its id through spooling
and replay, so the server drops a duplicate by id alone.

### 1.2 Time

- Evidence records carry `ts` (when it happened) and `observed_at` (when the collector saw
  it) as epoch seconds with fractions. When the scheduler gives no time, `ts` equals
  `observed_at` and `payload.ts_source` says `"observed"`.
- Plans and approvals are hashed or signed, so they carry whole epoch seconds only.
- Every time is UTC. Reports print ISO 8601 with a `Z`.

### 1.3 Cells and subjects

A cell is one scheduler instance with its nodes: `slurm-lab`, `lsf-lab`. A cell name is 1 to
32 characters of `a-z`, `0-9` and `-`. Every record and every document carries its cell.

A subject says what a record or a document is about:

```json
{"type": "node", "id": "compute-01"}
```

`type` is one of `node`, `job`, `partition`, `config`, `cell`, `investigation`, `plan`. A job
id is the scheduler's own, as a string. An array task is `"1234_7"`.
A config's id is the file's absolute path, such as `/etc/slurm/slurm.conf`.

### 1.4 Canonical JSON

A plan is approved by its SHA-256 and an approval is signed as bytes, so each document must
have exactly one byte form. `orbit.core.canonical` implements these rules:

- UTF-8, no byte order mark, no trailing newline.
- Object keys are lower-case field names (`^[a-z][a-z0-9_]{0,63}$`), sorted, never repeated.
- No whitespace between tokens.
- Numbers are integers that fit in 53 bits. Floats are rejected.
- Strings may hold any text. Non-ASCII characters are written as themselves.
- `true`, `false` and `null` are allowed.
- At most 32 levels of nesting.

A reader of a hashed or signed document must refuse input that is valid JSON but not in this
form (`canonical.loads`). `examples/canonical-vectors.json` holds test vectors. The wrapper
carries its own copy of the logic and is tested against the same file.

### 1.5 Versions

Each document names its schema: `orbit.evidence/1`, `orbit.verdict/1`, `orbit.plan/1`,
`orbit.approval/1`, `orbit.truth/1`, `orbit.run/1`. A reader refuses a schema it does not
know. Adding an optional field keeps the number. Anything else raises it.

Version 1 is pre-release until ORBIT's own code writes the first document of a schema, or the
first run artifact is committed. Until then a change keeps the number and gets a line in
`DECISIONS.md`. See D-21.

## 2. Evidence

### 2.1 The record

```json
{
  "schema": "orbit.evidence/1",
  "id": "ev-01M7Z7A5YCRCX73RRAZVPTJAX8",
  "cell": "slurm-lab",
  "ts": 1795270447.0,
  "observed_at": 1795270449.1,
  "source": "slurm.scontrol",
  "kind": "node.out_of_service",
  "subject": {"type": "node", "id": "compute-01"},
  "payload": {
    "mode": "closed",
    "busy": false,
    "note": "[HC] forced_failure",
    "set_by": "root",
    "since": 1795270447,
    "native_state": "IDLE+DRAIN",
    "before": {"native_state": "IDLE"}
  },
  "raw": "NodeName=compute-01 ... State=IDLE+DRAIN ... Reason=[HC] forced_failure [root@2026-11-21T14:14:07]",
  "collector": "recorder@3f2c1ab"
}
```

| Field | Meaning |
|---|---|
| `id`, `cell`, `ts`, `observed_at` | See section 1. |
| `source` | Where the fact came from: `slurm.scontrol`, `slurm.squeue`, `slurm.sacct`, `slurm.sacctmgr`, `slurm.conf`, `lsf.bhosts`, `lsf.bjobs`, `lsf.badmin`, `syslog` (a forwarded log file), `journald` (a unit's journal on the admin host), `probe`, `orbit.agent` (the agent itself, for example a `collector.gap` from its spool), `orbit.exec`, `orbit.server`. |
| `kind` | One of the kinds in 2.2. |
| `subject` | What the record is about. |
| `payload` | Normalised fields. The same kind has the same payload on every scheduler. |
| `raw` | The scheduler or log text the payload was read from, cut at 8192 characters. Reports quote it. |
| `collector` | Collector name and the git commit of the agent that wrote it. |

The evidence table is append-only. A correction is a new record, never an edit.

### 2.2 Kinds

| Kind | Subject | Payload | Written by |
|---|---|---|---|
| `node.out_of_service` | node | `mode`, `busy`, `note`, `set_by`, `since`, `native_state`, `before` | recorder |
| `node.in_service` | node | `native_state`, `before` | recorder |
| `job.seen` | job | `name`, `user`, `partition`, `submit_time`, `request` (`cpus`, `mem_mb`, `nodes`, `time_limit_s`, `required_nodes`, `features`, `exclusive`), `array` (`job_id`, `task_id`, `max_running`) or null, `dependency` or null, `state`, `reason`, `reason_class` | recorder |
| `job.state_change` | job | `before` and `after` (each: `state`, `reason`, `reason_class`), `nodes` | recorder |
| `job.ended` | job | `state`, `exit_code`, `signal`, `nodes`, `start`, `end`, `req_mem_mb`, `max_rss_mb`, `oom_killed` | accounting |
| `partition.changed` | partition | `before` and `after` (each: `state`, `nodes`, `max_time_s`, `max_nodes`) | recorder |
| `health.check_run` | node | `ok`, `checks` (list of `name`, `ok`, `detail`), `action` (`none` or `drain`), `duration_ms`. The line's own `ts`, the node's clock when the run started, becomes the record's `ts`. | journal |
| `log.match` | node or cell | `pattern` (an id from the pattern list), `unit` | journal |
| `config.revision` | config | `path`, `sha256`, `previous_sha256`, `diff`, `changed_keys` (list of `scope`, `key`, `before`, `after`) | confwatch |
| `accounting.node_event` | node | `state`, `reason`, `start`, `end`, `user` | accounting |
| `probe.node` | node | `reachable`, `daemon_active`, `daemon_process_state`, `port_listening`, `port_reachable_from_admin_host`, `uptime_s` | nodeprobe |
| `probe.health_check` | node | Same as `health.check_run`, with `on_demand: true`. The check runs with `--check-only` as `orbit-probe`. It never drains and never writes to syslog, so it is never also recorded as a `health.check_run`. | nodeprobe |
| `collector.gap` | cell | `collector`, `command`, `error`, `since` | any collector |
| `exec.observed` | plan | `action`, `nodes`, `would_run` (the argument list) | executor |
| `exec.action` | plan | `action`, `nodes`, `command`, `exit_code`, `stdout`, `stderr`, `approver`, `key_fingerprint`, `nonce` | executor |
| `exec.refusal` | plan | `reason_code`, `detail`, `checked_by` (`exec` or `wrapper`) | executor |
| `verify.check` | plan | `check`, `passed`, `evidence` (ids), `detail` | server |
| `model.call` | investigation | `backend`, `model`, `input_tokens`, `output_tokens`, `tool_calls`, `latency_ms`, `usd`, `outcome` (`ok`, `deadline`, `error`, `skipped`) | server |

The recorder writes a record only when something changed, with the value before and after.
`health.check_run` is the exception: every run is recorded, because a playbook counts passes.

Times on job records: `job.seen` is timed at the job's submit time, a `job.state_change` into
a running state at its start time, one into an ended state at its end time. A change of
pending reason has no time from the scheduler, so it is timed when it was seen. A job's
`request.mem_mb` and `request.time_limit_s` are null when the scheduler does not say.

`job.ended.max_rss_mb` is the job's largest per-step peak memory as accounting stored it,
which on Slurm 23.11 is `steps[].tres.requested.max` for `mem`, in bytes, shown in MB. An
`accounting.node_event` is written when an event is first seen, timed at its start, and
again when it gains an end. Its `user` is what accounting stored, which is not always who
asked (scheduler-facts 1.4). The agent runs scheduler commands with `TZ=UTC`, so the
wall-clock times they take and print are UTC.

A `config.revision` without the earlier text, on a first look or when the kept copy is
missing or does not match its hash, has `diff` and `changed_keys` null, never an empty list.
`changed_keys` holds at most 500 keys, with `truncated: true` when it was cut. The value of
any key whose name holds `pass` or `secret` is `REDACTED` in `raw`, `diff` and
`changed_keys`, so it never leaves the admin host.

The node probe runs in the poll after a node goes out of service, then every five minutes
while it stays out, at most two nodes per poll. Only a host ssh could not connect to
(a connection timeout, a refusal, no route) is `reachable: false`. Every other failure, such
as a refused key, a changed host key, a name that does not resolve, the probe exiting
non-zero or an answer about another node, is a `collector.gap` naming the node, never an
unreachable node. A failed on-demand health check is a gap too.

The first log patterns: `slurmctld.node_not_responding`, `slurmctld.invalid_registration`,
`kernel.oom_kill`, `slurmd.oom_event`. A pattern is a named regular expression kept in one
file, with a recorded log line as its test.

### 2.3 Node state, in one vocabulary

A node that takes no new work is out of service. `payload.mode` says how it left:

| `mode` | Meaning | Slurm (expected, confirm on the lab) | LSF (expected, confirm on the lab) |
|---|---|---|---|
| `closed` | An admin action took it out: a person, or the health check acting as root. | State has the `DRAIN` flag: `IDLE+DRAIN`, `MIXED+DRAIN`, `DRAINED`. The note is `Reason`. | `closed_Adm`. The note is the `badmin hclose -C` comment. The lock id is in `payload.lock_ids`. |
| `lost` | The scheduler lost contact with the node's daemon. | `DOWN` with the `NOT_RESPONDING` flag. | `unavail` or `unreach`. |
| `rejected` | The scheduler refused the node's registration. | `INVAL`, or `DOWN+INVALID_REG`, with a reason such as `Low RealMemory`. | No direct equivalent expected. |

`busy` is true while jobs still run on the node. `native_state` always holds the scheduler's
own string, so nothing is lost in the mapping.

A node may show a mode and a second condition at once, for example drained and not
responding. The recorder writes the mode by this precedence: `rejected`, then `lost`, then
`closed`, and puts the full flag list in `payload.native_state`.

### 2.4 Why a job is pending, in one vocabulary

`payload.reason` keeps the scheduler's string. `payload.reason_class` is one of:

| `reason_class` | Slurm reason strings (expected, confirm on the lab) |
|---|---|
| `resources` | `Resources`, `Priority` |
| `array_limit` | `JobArrayTaskLimit` |
| `dependency` | `Dependency` |
| `dependency_never` | `DependencyNeverSatisfied` |
| `required_nodes_unavailable` | `ReqNodeNotAvail`, and the long form that starts with `Nodes required for job are DOWN, DRAINED` |
| `partition_or_qos_limit` | `PartitionTimeLimit`, `PartitionNodeLimit`, `PartitionDown`, reasons that start with `QOS` or `Assoc` |
| `held` | `JobHeldUser`, `JobHeldAdmin` |
| `begin_time` | `BeginTime` |
| `other` | Anything else. The string is kept. |

A job that is not pending has `reason` and `reason_class` null.

The LSF column is filled in on Day 9 from `bjobs -p` output seen on the lab. The mapping is
one table in each adapter, with a recorded sample for every row.

## 3. Investigation and verdict

### 3.1 The verdict

```json
{
  "schema": "orbit.verdict/1",
  "investigation": "INV-0042",
  "cell": "slurm-lab",
  "created_at": 1795271400.2,
  "evidence_until": 1795271398.7,
  "diagnoser": "rules",
  "subject": {"type": "job", "id": "1234"},
  "terminal_state": "pending",
  "sub_domain": "node_health",
  "cause_code": "hc_drain_outlived_cause",
  "at_fault": [{"type": "node", "id": "compute-01"}],
  "confidence": "high",
  "claims": [
    {
      "n": 1,
      "text": "Job 1234 requires compute-01, which has been out of service since 14:14:07Z.",
      "evidence": ["ev-01M7Z7A5YCRCX73RRAZVPTJAX8", "ev-01M7Z7BVN4Z4QQ59D097YBAKKR"],
      "produced_by": "rules"
    }
  ],
  "ruled_out": [
    {"cause_code": "daemon_stopped", "text": "slurmd on compute-01 is active and answers.", "evidence": ["ev-01M7Z860F8ETZC2A9F7ADFNPGX"]}
  ],
  "not_checked": [],
  "open_hypotheses": [],
  "next_step": {"kind": "playbook", "name": "resume_after_health_recovery"},
  "dropped_claims": 0,
  "produced_by": {"rules": "3f2c1ab", "model": null}
}
```

| Field | Meaning |
|---|---|
| `evidence_until` | `observed_at` of the newest record the investigation could see. A report states its age. |
| `diagnoser` | `reason_code`, `rules` or `rules+model`. |
| `terminal_state` | `pending`, `failed`, `node_out_of_service` or `healthy`. |
| `sub_domain` | See 3.2. |
| `cause_code` | See 3.3. `null` when the sub-domain is `ambiguous` or `unattributed`, or when a rule can name the sub-domain but not the cause. |
| `at_fault` | A list of subjects. Empty when nothing is broken or nothing can be named. |
| `confidence` | `high` when every required and every supporting evidence kind of the rule is cited. `medium` when every required kind is cited and a supporting kind is missing. `null` for the two abstentions. Set by rules only. |
| `claims` | Numbered statements. Each cites at least one evidence id. `produced_by` is `rules` or `model`. |
| `ruled_out` | Causes that were tested and excluded, with the records that exclude them. |
| `not_checked` | What the investigation could not look at, and why. A `collector.gap` lands here. |
| `open_hypotheses` | For `ambiguous`: each cause that still fits, with what record would settle it. |
| `next_step` | `kind` is `playbook`, `handoff`, `report_to_owner` or `none`. |
| `dropped_claims` | How many claims the validator removed. |

### 3.2 Sub-domains

`node_health`, `node_daemon`, `network`, `config`, `memory_limit`, `dependency`,
`policy_limit`, `capacity`, `operator_hold`, `ambiguous`, `unattributed`.

The last two are valid results, not errors. They follow the meaning NVIDIA Attribution gives
the same words:

- `ambiguous`: several causes fit and no record separates them.
- `unattributed`: the evidence is not enough to name any cause.

"Nothing is broken" is a verdict whose sub-domain is `capacity`, `policy_limit` or
`operator_hold`, or whose terminal state is `healthy`.

### 3.3 Cause codes

Names are scheduler-neutral, so the same fault gives the same verdict on Slurm and on LSF.
The claim text names the real daemon and the real state string.

| `cause_code` | `sub_domain` | Meaning | Evidence kinds the rule requires | Next step |
|---|---|---|---|---|
| `hc_drain_outlived_cause` | `node_health` | The health check closed the node. The failing check has passed K times in a row since, and every note segment is a known check. | `node.out_of_service` (closed, note starts with `[HC]`), `health.check_run` | `playbook` |
| `hc_drain_active` | `node_health` | Closed by the health check, and the check still fails or has not yet passed K times. | Same | `handoff` |
| `hc_flapping` | `node_health` | The same check failed in two or more separate episodes inside the window. | `health.check_run` | `handoff`. The playbook refuses. |
| `operator_drain` | `operator_hold` | Closed by an admin action whose note does not start with `[HC]`. A person's decision. | `node.out_of_service` (closed) | `none` |
| `daemon_stopped` | `node_daemon` | The scheduler lost contact. The host answers and the node daemon's unit is inactive. | `node.out_of_service` (lost), `probe.node` | `handoff` |
| `daemon_hung` | `node_daemon` | The host answers, the unit is active, the process is stopped. | Same | `handoff` |
| `daemon_port_blocked` | `network` | The host answers, the daemon listens, the admin host cannot reach its port. | Same | `handoff` |
| `config_mismatch_node` | `config` | The scheduler rejected the node, and a config revision set a value the hardware does not have. | `node.out_of_service` (rejected), `config.revision` | `handoff`, with the diff |
| `partition_limit_lowered` | `config` | A config revision lowered a partition limit below a pending job's request after the job was submitted. | `job.seen`, `config.revision` | `handoff`, with the diff |
| `request_exceeds_limit` | `policy_limit` | The job asks for more than the partition allows, and no revision changed that limit after submit. | `job.seen`, `partition.changed` or the current partition state | `report_to_owner` |
| `oom_request_too_small` | `memory_limit` | The job was killed at its memory limit, and its peak reached the request. | `job.ended` | `report_to_owner`, with peak and limit |
| `dependency_upstream_failed` | `dependency` | The job waits on a dependency that can no longer be met, because an upstream job ended badly. | `job.seen` or `job.state_change`, `job.ended` of the upstream job | `report_to_owner`, naming the upstream job |
| `waiting_on_upstream` | `dependency` | The upstream job is still pending or running. | `job.seen` | `none` |
| `waiting_for_resources` | `capacity` | Every eligible node is in service and busy. | `job.seen`, node states | `none` |
| `array_task_limit` | `policy_limit` | The array's own throttle holds the task back. | `job.seen` with `array.max_running` | `none` |

Defaults: K is 10 consecutive passes. The flapping window is 60 minutes. An episode is a run
of consecutive failing checks. Both values are config, and each run of the scorecard records
the values it used.

Held jobs and begin-time waits get `unattributed` with the reason string quoted in v0.1.
Add a cause code when a fault case needs one, not before.

### 3.4 The report

Markdown, in this order: summary (three lines at most), timeline, findings with citations,
ruled out, not checked, verdict, next step. A finding ends with its evidence ids in brackets.
The footer states the diagnoser, the commit, the age of the newest evidence and the number
of dropped claims.

## 4. Plan

### 4.1 The plan document

```json
{
  "schema": "orbit.plan/1",
  "id": "PLAN-0118",
  "cell": "slurm-lab",
  "investigation": "INV-0042",
  "playbook": {"name": "resume_after_health_recovery", "version": 1},
  "action": {"name": "slurm-resume", "nodes": ["compute-01"]},
  "inverse": {"name": "slurm-redrain", "nodes": ["compute-01"], "note": "[ORBIT] rollback PLAN-0118"},
  "scope": [{"partition": "eda", "in_plan": 1, "total": 2}],
  "excluded": [],
  "preconditions": [
    {"name": "closed_by_health_check", "ok": true, "evidence": ["ev-01M7Z7A5YCRCX73RRAZVPTJAX8", "ev-01M7Z7A55CG72QCFNZ4RWRQZT3"]},
    {"name": "every_note_segment_known", "ok": true, "evidence": ["ev-01M7Z7A5YCRCX73RRAZVPTJAX8"]},
    {"name": "passes_since_last_failure", "ok": true, "evidence": ["ev-01M7Z7MH38Z69WTS4A0TYSRX59", "ev-01M7Z7WRZ0KGDFCN78M92KY9SE"]},
    {"name": "not_flapping", "ok": true, "evidence": ["ev-01M7Z7A55CG72QCFNZ4RWRQZT3"]},
    {"name": "node_answers", "ok": true, "evidence": ["ev-01M7Z860F8ETZC2A9F7ADFNPGX"]}
  ],
  "expected_state": [
    {"node": "compute-01", "mode": "closed", "note": "[HC] forced_failure", "since": 1795270447}
  ],
  "created_at": 1795271460,
  "expires_at": 1795275060
}
```

`sha256` is the SHA-256 of the canonical bytes of this document. It is stored beside the
plan, not inside it.

- `expected_state` is what the executor must still find on the live scheduler. Any
  difference is a refusal with `state_changed`.
- `scope` lists, for each partition a node belongs to, how many of its nodes the plan
  touches. More than half of any partition is a refusal with `scope_too_large`.
- `excluded` lists nodes the investigation named that the playbook left out, each with a
  reason code.
- A plan lives for one hour. An approval lives for 15 minutes at most.

### 4.2 Plan states

`awaiting_approval`, `approved`, `apply_requested`, then one of `observed`, `refused`,
`applying`. `applying` leads to `applied` or `failed`. `applied` leads to `verified` or
`verify_failed`. `verify_failed` leads to `rolled_back`. `expired` can follow
`awaiting_approval` or `approved`. The diagram is in `ARCHITECTURE.md`, section 5.1.

A state change is an appended row: plan, state, time, actor (`server`, `operator:<name>`,
`exec:<cell>`), and the evidence id that caused it.

## 5. Approval

### 5.1 The approval document

```json
{
  "schema": "orbit.approval/1",
  "plan": "PLAN-0118",
  "plan_sha256": "a7be1863c8636718db3eb1fa7952eba5e7d5e06c7cf55d5bffc819c5edfd727a",
  "cell": "slurm-lab",
  "action": "slurm-resume",
  "nodes": [
    "compute-01"
  ],
  "approver": "aj",
  "issued_at": 1795271500,
  "expires_at": 1795272400,
  "nonce": "5f2b8c0e9a714d3fb6a1c2d3e4f50617"
}
```

Exactly these ten fields. `nodes` is sorted and has no repeats. `nonce` is 32 lower-case hex
characters from the operating system's random source. `expires_at` is at most 900 seconds
after `issued_at`.

### 5.2 The signature

`orbit approve PLAN-0118` shows the plan, builds this document, writes its canonical bytes
and signs those bytes with the operator's SSH key in the namespace `orbit-approval`:

```
ssh-keygen -Y sign -f ~/.ssh/orbit-approver -n orbit-approval approval.json
```

The server stores the exact bytes and the armored signature. It never re-serialises the
document. Anyone can check an approval with:

```
ssh-keygen -Y verify -f /etc/orbit/allowed_signers -I aj -n orbit-approval -s approval.json.sig < approval.json
```

`orbit.core.sshsig` wraps both commands. One behaviour to remember: when the signature file
already exists, `ssh-keygen -Y sign` asks whether to overwrite it and still exits 0 if it
gets no answer. Always sign in a new directory.

### 5.3 Who may approve

`/etc/orbit/allowed_signers` on the admin host, owned by root, one line per person:

```
aj namespaces="orbit-approval" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... orbit approver aj
```

The `namespaces` option means this key can approve ORBIT plans and nothing else, and that a
signature the same person made for another purpose is not an approval. Use a key made for
approvals, with a passphrase, not the login key.

### 5.4 Who checks what

| Check | Server, on upload | Executor | Wrapper |
|---|---|---|---|
| The bytes are canonical and have exactly the ten fields | Yes | Yes | Yes |
| `plan_sha256` equals the hash of the plan | Yes | Yes, recomputed from the plan it pulled | No. It never sees the plan. |
| The signature verifies for `approver` in `allowed_signers` | No. The server stores it and cannot vouch for it. | Yes | Yes |
| `cell` is this cell | Not applicable | Yes | Yes |
| Forward action: now is between `issued_at` and `expires_at`, with 60 seconds of skew | Yes | Yes | Yes |
| Inverse action: the forward action ran, the inverse has not, and at most 30 minutes have passed since the forward action as the wrapper recorded it. The approval's expiry does not apply. | No | Yes, from the plan's states | Yes. Its nonce record is the authority. |
| The nonce was never used | No | Yes | Yes. Its root-owned log is the authority. |
| `action` is a known action | Yes | Yes | Yes, from a fixed table |
| `nodes` equals the plan's action nodes | Yes | Yes | Not applicable |
| Mode is `approve` and the acknowledgement switch is on | No | Yes | Yes, from the same root-owned file |
| Live state equals `expected_state` | No | Yes | Each node is closed and its note starts with `[HC]` |
| No partition is touched by more than half | At plan time | Yes | No |

The wrapper repeats what matters because it is the only code that runs as root. It must not
depend on the executor being honest.

## 6. Actions, refusals and verification

### 6.1 The only commands ORBIT can run with authority

| Action | Scheduler | Exact command | When |
|---|---|---|---|
| `slurm-resume` | Slurm | `scontrol update nodename=<list> state=resume` | A valid approval, and each node is closed with an `[HC]` note |
| `slurm-redrain` | Slurm | `scontrol update nodename=<list> state=drain reason="[ORBIT] rollback <plan id>"` | The inverse. Same approval, only after its forward action ran, only once, within 30 minutes of the forward action as the wrapper recorded it. The approval's expiry does not apply to it. A node already out of service is left as it is. |
| `lsf-open` | LSF | `badmin hopen -C "<plan id>" -i orbit_hc <hosts>` | Day 9 onward. Only hosts closed under the lock id `orbit_hc`. |
| `lsf-reclose` | LSF | `badmin hclose -C "[ORBIT] rollback <plan id>" -i orbit_hc <hosts>` | The inverse of `lsf-open`. |

A node name is 1 to 63 characters of `a-z`, `0-9` and `-`. The wrapper builds an argument
list, never a shell string. Adding a row to this table is a design change: it needs an entry
in `DECISIONS.md` and the owner's approval first.

A rollback note starts with `[ORBIT]`, not `[HC]`. ORBIT therefore treats its own rollback
like a person's drain and never resumes it by itself.

What an inverse costs in trust: a signed resume also authorises one redrain of the same nodes, within 30 minutes of the resume as the wrapper recorded it. The server decides when to ask for it. So the server, the `orbit-exec` user, or anyone who can tamper with the executor's plain-HTTP connection in the lab can drain again, once, the nodes ORBIT resumed in the last 30 minutes, and nothing else. The mode and the acknowledgement switch still apply. See `DECISIONS.md` D-24.

### 6.2 Reason codes for a refusal

| Code | Meaning |
|---|---|
| `no_approval` | Apply was asked for a plan with no stored approval. |
| `not_canonical` | The approval bytes are not canonical JSON or have the wrong fields. |
| `signature_invalid` | The signature does not verify for the named approver. |
| `approval_expired` | Outside the approval's time window. |
| `plan_expired` | The plan is older than its lifetime. |
| `plan_hash_mismatch` | The plan's hash is not the approved hash. |
| `cell_mismatch` | The approval names another cell. |
| `nonce_reused` | This approval was already used, or its inverse already ran. |
| `unknown_action` | The action is not in the wrapper's table. |
| `bad_node_name` | A node name is malformed or unknown to the scheduler. |
| `node_not_in_plan` | The approval's nodes differ from the plan's. |
| `node_not_hc_drained` | A node in scope is not closed by the health check. A person's drain lands here. |
| `state_changed` | Live state differs from the plan's `expected_state`. |
| `scope_too_large` | The plan touches more than half of a partition. |
| `not_acknowledged` | Mode is `approve` but the acknowledgement switch is off. |
| `rollback_too_late` | An inverse arrived more than 30 minutes after its forward action. |
| `no_forward_action` | An inverse arrived for an approval whose forward action never ran. |

A refusal's `detail` is fixed text chosen by the check that refused. It never contains bytes
from the input that was refused.

In `observe` mode the executor writes `exec.observed` instead. That is the normal outcome of
the mode, not a refusal.

### 6.3 Verification

After `applied`, `orbit verify` checks postconditions against evidence newer than the action:

| Check | Passes when |
|---|---|
| `nodes_in_service` | Each node has a `node.in_service` record after the action and no later `node.out_of_service`. |
| `health_check_passes` | Each node has a `health.check_run` that is `ok`, run by the real health check after the action. An on-demand `probe.health_check` asked for after the action is kept as supporting evidence. It does not decide the check. |
| `waiting_job_started` | If the investigation's subject was a pending job, it has a `job.state_change` to running. Otherwise `not_applicable`. |

Verification waits up to 90 seconds for fresh evidence, three intervals of the lab's health
check. If the lab shows that is too short, the wait is raised in config and the value seen is
recorded in the scheduler-facts skill. v0.1 runs no canary job.

## 7. HTTP API, version 1

Every call carries `Authorization: Bearer <token>`. A token has one role. In the lab the
transport is plain HTTP inside the VPC (see `DECISIONS.md`, D-06).

| Method and path | Role | Purpose |
|---|---|---|
| `GET /healthz` | none | Liveness. No data. |
| `POST /v1/cells/{cell}/evidence` | agent, exec | A batch of records. Returns how many were new and how many were duplicates. |
| `POST /v1/cells/{cell}/heartbeat` | agent, exec | Version, collector status, and for an executor its mode and acknowledgement switch. |
| `GET /v1/cells/{cell}/agent/requests` | agent | Probe requests the server queued. Only `probe_node` and `probe_health_check` exist. |
| `POST /v1/cells/{cell}/agent/requests/{id}/done` | agent | Marks a probe request as answered. |
| `GET /v1/cells/{cell}/exec/next` | exec | The next plan in `apply_requested`, or a rollback request, with the approval bytes and signature. 204 when there is none. |
| `POST /v1/plans/{plan}/result` | exec | The outcome: observed, refused, applied or failed. |
| `GET /v1/cells` | operator, viewer | Cells with heartbeat ages and modes. |
| `GET /v1/cells/{cell}/summary` | operator, viewer | Counts of nodes and jobs by state. |
| `GET /v1/cells/{cell}/timeline` | operator, viewer | Records for one subject in a time window. Query: `subject`, `since`, `until`, `kinds`. |
| `GET /v1/cells/{cell}/export` | operator | An evidence window as JSON lines. |
| `GET /v1/evidence/{id}` | operator, viewer | One record. |
| `POST /v1/investigations` | operator | Body: `cell`, `subject`, `diagnoser`, optional `as_of`. Returns the verdict. `as_of` limits the investigation to evidence observed up to that time, so a run can be re-diagnosed later with the same input. |
| `GET /v1/investigations/{inv}` | operator, viewer | The verdict. |
| `GET /v1/investigations/{inv}/report.md` | operator, viewer | The report. |
| `POST /v1/investigations/{inv}/plans` | operator | Freezes a plan, or returns 409 with the reason no playbook applies. |
| `GET /v1/plans/{plan}` | operator, viewer | The plan, its hash, its states. |
| `POST /v1/plans/{plan}/approvals` | operator | Body: the approval bytes and the signature. |
| `POST /v1/plans/{plan}/apply` | operator | Moves an approved plan to `apply_requested`. |
| `POST /v1/plans/{plan}/verify` | operator | Runs the verifier and returns its checks. |
| `GET /` and pages below it | operator, viewer | The console, from Day 8. GET only. |

The operator token lets someone ask for an investigation or queue a plan. It cannot approve.
Approving needs the signing key, which never reaches the server.

Evidence is accepted by role, following the "Written by" column of section 2.2. An agent
token may send the recorder, journal, confwatch, accounting and nodeprobe kinds and
`collector.gap`, from any source but `orbit.exec` and `orbit.server`. An exec token may send
`exec.observed`, `exec.action`, `exec.refusal` and `collector.gap`, from `orbit.exec` only.
`verify.check` and `model.call` are written by the server itself and never accepted over
HTTP, so no token can forge a passed verification. A record that breaks the contract is a
422; one the role may not write is a 403. A request body is at most 12 MiB and a heartbeat
16 KiB.

## 8. Model stage

Input: the rules verdict and these read-only tools, each limited to the investigation's cell
and to evidence up to `evidence_until`:

| Tool | Returns |
|---|---|
| `get_job(job_id)` | The job's records |
| `get_node(node)` | The node's current state and its last 20 records |
| `timeline(subject, since, until, kinds)` | Records for a subject |
| `search_logs(pattern_id, since, until, node)` | `log.match` records. The model picks from the pattern list. It cannot supply a regular expression. |
| `health_history(node, since, until)` | `health.check_run` records |
| `config_diff(since, until)` | `config.revision` records |
| `related_jobs(job_id)` | Dependencies, array siblings, jobs on the same nodes |

Each call returns at most 50 records and says when it cut the list.

Output, as JSON:

```json
{
  "extra_claims": [{"text": "...", "evidence": ["ev-..."]}],
  "narrowing": {"cause_code": "daemon_hung", "evidence": ["ev-..."]},
  "hypotheses": [{"text": "...", "evidence": ["ev-..."], "would_settle": "..."}],
  "explanation": "..."
}
```

The acceptor, which is plain code, then applies these rules:

1. `extra_claims` go to the validator like any other claim.
2. `narrowing` is accepted only when the rules verdict has a sub-domain and a null cause
   code, the proposed cause belongs to that sub-domain, and the cited records cover every
   evidence kind the rule for that cause requires.
3. A verdict of `ambiguous` or `unattributed` stays as it is. Hypotheses are attached.
4. Nothing in the output can change `terminal_state`, `at_fault` or `next_step`.
5. `explanation` is shown under a heading that says a model wrote it.

Limits: 60 seconds, 12 tool calls, and a token cap from config. Output that is late,
malformed or over a limit is discarded whole, and the report says so. Every call writes a
`model.call` record.

## 9. Configuration files

`/etc/orbit/agent.toml`, read by the agent:

```toml
cell = "slurm-lab"
scheduler = "slurm"
server_url = "http://10.20.1.20:8080"
token_file = "/etc/orbit/agent.token"
spool_dir = "/var/lib/orbit-agent/spool"
state_dir = "/var/lib/orbit-agent/state"
poll_seconds = 5

[journal]
health_logs = ["/var/log/remote/*/slurm-healthcheck.log"]   # forwarded health check lines
units = ["slurmctld"]                                      # journald units matched against the log patterns

[confwatch]
paths = ["/etc/slurm/slurm.conf"]   # absolute, at most 128 characters each

[probe]
user = "orbit-probe"
ssh_key = "/var/lib/orbit-agent/probe_key"
known_hosts = "/var/lib/orbit-agent/known_hosts"
```

`/etc/orbit/exec.toml`, owned by root, read by the executor and by the wrapper:

```toml
cell = "slurm-lab"
scheduler = "slurm"
server_url = "http://10.20.1.20:8080"
token_file = "/etc/orbit/exec.token"
mode = "observe"                        # observe or approve
acknowledge_scheduler_actions = false   # must be true before anything runs
max_partition_share = 0.5
```

Changing the mode means editing a root-owned file on the admin host. Nothing on the server
can do it. The list of people who may approve is always `/etc/orbit/allowed_signers`. The
wrapper takes that path from nowhere else.

`~/.config/orbit/config.toml`, read by the CLI:

```toml
server_url = "http://127.0.0.1:8080"    # the local end of the SSH tunnel
token_file = "~/.config/orbit/operator.token"
default_cell = "slurm-lab"
approver = "aj"
signing_key = "~/.ssh/orbit-approver"
```

The server reads its settings from environment variables set in `deploy/compose/orbit.env`,
which is never committed: the database path, the token file (tokens are stored as SHA-256
hashes with a role and a cell), and the model backend, model name, base URL, key file and
limits.

## 10. Lab files

`truth.json`, the run artifact layout and the summary row are defined in `FAULT_LAB.md`,
with schemas in `schemas/truth.schema.json` and `schemas/run.schema.json`.
