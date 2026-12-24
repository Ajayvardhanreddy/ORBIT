# ORBIT architecture

Revision 4, 2026-11-22. This file says what runs where, who trusts whom, and why.
`BUILD_PLAN.md` says in what order it gets built. `DATA_CONTRACTS.md` holds the exact record
shapes. `DECISIONS.md` holds the reasons behind each choice.

Nothing here is built yet except `orbit.core`. Every sentence in the present tense describes
the design.

The diagrams are Mermaid blocks, which GitHub draws by itself. `docs/diagrams/` holds PNG
copies for reading offline. `scripts/render_diagrams.py` makes them.

## 1. What ORBIT is

A scheduler tells you that a job is pending and gives a reason code. The cause is usually in
another system: node health, a daemon, the network, a config push, a memory limit. ORBIT
records what the scheduler and the nodes say, reaches a verdict from rules, writes a report
where every statement cites a stored record, and can return one class of drained node to
service after a person approves the exact plan.

It ships with a fault lab that injects known faults and a scorecard that measures how often
the verdicts are right. The scorecard is the product's proof. Everything else serves it.

## 2. Three processes, three levels of trust

![ORBIT architecture: the operator's laptop, the server host and the cell, with the one path that can change the scheduler drawn in orange.](diagrams/orbit-architecture.svg)

ORBIT is split along what each part is allowed to do, not along features.

| Process | Runs on | Unix user | May read | May change the scheduler |
|---|---|---|---|---|
| `orbit-agent` | The admin host of each cell. In the lab that is `controller`. | `orbit` | Scheduler state, accounting, logs, config files, node probes | No. A test proves `scontrol update` fails for this user. |
| `orbit-server` | Its own VM, `orbit-01`, in containers | `orbit` inside the container | Its own evidence store. Nothing on the farm. | No. It holds no scheduler credential and no key that can approve. |
| `orbit-exec` | The admin host of each cell | `orbit-exec` | Live scheduler state, for re-checks | Only by calling the wrapper, and only with a valid signed approval |
| `orbit-run` (wrapper) | The admin host of each cell | Root-owned file, run through one sudoers rule | The approval, the signature, live node state | Yes. One forward command and its inverse per scheduler. Nothing else. |
| `orbit` (CLI) | The operator's laptop | The operator | The server API | No. It approves by signing with the operator's SSH key. |

A cell is one scheduler instance with its nodes. Every record carries its cell name. One server
serves many cells. The lab starts with `slurm-lab` and adds `lsf-lab`.

Compute nodes get one new file, a read-only probe script. They run no ORBIT process.

### 2.1 Deployment in the lab

```mermaid
flowchart TB
  subgraph LAPTOP["Operator laptop"]
    CLI["orbit CLI<br/>operator token, SSH signing key"]
    HARNESS["fault lab and scorecard runner"]
  end

  subgraph CELL["Cell slurm-lab"]
    EXEC["orbit-exec<br/>on controller, user orbit-exec"]
    WRAP["orbit-run<br/>root-owned wrapper"]
    AGENT["orbit-agent<br/>on controller, user orbit<br/>read-only"]
    SCHED["Scheduler on controller 10.20.1.10<br/>slurmctld, slurmdbd"]
    NODES["compute-01 to compute-04<br/>slurmd, health check, orbit-probe script"]
  end

  subgraph OHOST["Host orbit-01 10.20.1.20"]
    SERVER["orbit-server<br/>API, rules, model stage, validator, planner"]
    DB[("evidence.db<br/>SQLite, append-only")]
    WEB["web console<br/>read-only"]
  end

  MODEL["Model endpoint<br/>local or approved API"]

  CLI -- "SSH tunnel to port 8080:<br/>why, plan, signed approval, apply" --> SERVER
  HARNESS -- "API: investigations,<br/>evidence export" --> SERVER
  HARNESS -- "SSH: inject and clear faults" --> NODES
  AGENT -- "evidence, outbound,<br/>port 8080" --> SERVER
  EXEC -- "pulls approved plans,<br/>posts results, port 8080" --> SERVER
  EXEC -- "sudo, one rule" --> WRAP
  WRAP -- "one command shape" --> SCHED
  AGENT -- "reads state and accounting<br/>through client commands" --> SCHED
  AGENT -- "probes, reads forwarded syslog" --> NODES
  SERVER --- DB
  SERVER --- WEB
  SERVER -- "bounded tool-use calls,<br/>port 443" --> MODEL

  classDef read fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b;
  classDef decide fill:#e5dbff,stroke:#6741d9,color:#1b1b1b;
  classDef act fill:#ffe3e3,stroke:#c92a2a,color:#1b1b1b;
  classDef farm fill:#dbe4ff,stroke:#3b5bdb,color:#1b1b1b;
  class AGENT read;
  class SERVER,DB,WEB decide;
  class EXEC,WRAP act;
  class SCHED,NODES farm;
```

Directions matter more than boxes:

- The agent and the executor open connections outward to the server. The server never opens
  a connection into the farm.
- The laptop reaches the server through an SSH tunnel. The server's port is never public.
- Only the wrapper talks to the scheduler with authority, and only the executor may call it.

### 2.2 Network and ports

| From | To | Port | Carries |
|---|---|---|---|
| `controller` (agent, exec) | `orbit-01` | 8080/tcp | Evidence in, plans out, results in. Bearer token per role. |
| Laptop | `orbit-01` | 22/tcp, tunnel to 8080 | CLI and console |
| `orbit-01` | Model endpoint | 443/tcp | Model stage calls, only when a key is configured |
| `controller` | Compute nodes | 22/tcp | Probe, through a forced-command key that runs one fixed script |
| Compute nodes | `controller` | 514/tcp | rsyslog forwarding of health check and daemon lines |
| Laptop | Farm hosts | 22/tcp | Fault injection by the lab harness. Not part of ORBIT. |

Lab shortcut, stated plainly: inside the VPC the API is plain HTTP with bearer tokens, and the
security group allows traffic only between its own members. A real site needs TLS with client
certificates between cells and the server. See `DECISIONS.md` D-06.

### 2.3 Identities and what each one holds

| Identity | Holds | Does not hold |
|---|---|---|
| `orbit` on the admin host | Agent token for one cell. Forced-command probe key. Read access to logs. | Any sudo rule. Any scheduler admin right. |
| `orbit-exec` on the admin host | Exec token for one cell. One sudoers rule for `/usr/local/sbin/orbit-run`. | The operator's signing key. Any other sudo rule. |
| Root-owned wrapper | `/etc/orbit/allowed_signers` (public keys of people who may approve). The used-nonce log. | Network access. It never talks to the server. |
| `orbit-server` container | Tokens (hashed). The model API key file. The evidence store. | Scheduler credentials. Approver private keys. |
| Operator | Operator token. Private SSH key used only for approvals. | Direct scheduler admin rights are not needed for any ORBIT command. |

The consequence to remember: if the server or the model is fully compromised, it can write
false reports. It cannot make the farm change, because a change needs a signature made on the
operator's machine and checked by root-owned code on the admin host. There is one bounded
exception. A signed resume also authorises one redrain of the same nodes, within 30 minutes
of the resume as the wrapper recorded it. The server decides when to ask for it. So the
server, the `orbit-exec` user, or anyone who can tamper with the executor's plain-HTTP
connection in the lab can drain again, once, the nodes ORBIT resumed in the last 30 minutes,
and nothing else. The mode and the acknowledgement switch still apply. See `DECISIONS.md`
D-24.

No secret is placed in EC2 user data, on a command line, in Terraform state or in a traced
shell. Any local user on an instance can read its user data through IMDS, and the MUNGE key
alone is enough to forge a root credential for the scheduler. So the controller generates the
farm's secrets itself, and a laptop script copies the MUNGE key to the compute nodes over SSH.
ORBIT's own tokens follow the same rule. See `DECISIONS.md` D-22.

## 3. Inside the server

```mermaid
flowchart TB
  AGENT["orbit-agent collectors, in the cell<br/>recorder, journal, confwatch, accounting, nodeprobe"]

  subgraph SERVER["orbit-server"]
    ING["Ingest API<br/>idempotent by record id"]
    STORE[("Evidence store<br/>append-only")]
    RULES["Rules engine<br/>writes the verdict first"]
    MODEL["Model stage, optional<br/>read-only tools over the store<br/>deadline and call cap"]
    ACC["Acceptor<br/>keeps or discards model output"]
    VAL["Validator<br/>cite or drop"]
    REP["Report and verdict<br/>Markdown and JSON"]
    PLAN["Planner<br/>verdict to reviewed playbook"]
    VER["Verifier<br/>own code path"]
  end

  ACT["Operator signature, then<br/>orbit-exec and the wrapper, in the cell<br/>see section 5"]

  AGENT --> ING --> STORE --> RULES --> ACC --> VAL --> REP --> PLAN
  PLAN -- "plan and its hash" --> ACT
  RULES -. "verdict and tools" .-> MODEL
  STORE -. "typed queries" .-> MODEL
  MODEL -. "claims with evidence ids" .-> ACC
  STORE --> VER
  VER -- "postcondition results" --> STORE

  classDef read fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b;
  classDef decide fill:#e5dbff,stroke:#6741d9,color:#1b1b1b;
  classDef act fill:#ffe3e3,stroke:#c92a2a,color:#1b1b1b;
  class AGENT read;
  class ING,STORE,RULES,MODEL,ACC,VAL,REP,PLAN,VER decide;
  class ACT act;
```

Component by component:

- **Ingest API.** Accepts batches of evidence records from an agent. The agent assigns each
  record its id at observation time, so a retry after a network failure cannot create a
  duplicate.
- **Evidence store.** One SQLite file. The evidence table accepts inserts only. Triggers
  reject updates and deletes. A run can be exported as JSON lines and replayed with no cluster.
- **Rules engine.** Plain Python functions over store queries, in three groups: pending job,
  node out of service, job end. A rule returns a verdict and claims, each claim with the ids
  of the records it rests on. The verdict is written before any model call.
- **Model stage.** Optional. It receives the rules verdict and a fixed set of read-only tools
  over the store. It has no shell and no scheduler tool. It returns structured JSON: extra
  claims with evidence ids, hypotheses, and wording. It has a deadline and a cap on tool calls.
  Output that arrives late is discarded.
- **Acceptor.** Deterministic code that decides what model output is kept. The model may
  narrow a cause only when it cites the kinds of evidence the rule for that cause requires. It
  cannot turn `ambiguous` or `unattributed` into a cause, change a verdict, or name an action.
- **Validator.** Checks every claim, from rules or model, against the records it cites. A
  claim with no record of a supporting kind is dropped and counted.
- **Planner.** Matches a verdict to a reviewed playbook, evaluates the playbook's
  preconditions against evidence, and freezes a plan: scope, preconditions with evidence ids,
  action, inverse action, and the SHA-256 of the canonical JSON.
- **Verifier.** After an action, checks postconditions against fresh evidence. It shares no
  code with the executor. When it needs a fresh look at a node, it queues one of two fixed
  read-only probe requests, and the agent picks the request up on its next poll. The server
  still opens no connection into the cell.

## 4. One investigation

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator (orbit CLI)
  participant API as orbit-server API
  participant Rules as Rules engine
  participant Store as Evidence store
  participant Model as Model stage
  participant Val as Acceptor and validator

  Op->>API: POST /v1/investigations
  Note right of Op: body: cell, subject (job 1234), diagnoser
  API->>Rules: investigate(subject)
  Rules->>Store: typed queries
  Note over Rules,Store: job, eligible nodes, node events,<br/>health history, config diffs
  Store-->>Rules: records with ids
  Rules-->>API: verdict + claims with evidence ids
  Note over API: The rules verdict is stored now,<br/>before any model call.

  opt diagnoser is rules+model and a key is configured
    API->>Model: verdict + read-only tools
    Note over API,Model: deadline 60 s, at most 12 tool calls
    loop tool use
      Model->>Store: tool call
      Store-->>Model: records with ids
    end
    Model-->>Val: extra claims, hypotheses, wording
    Val-->>API: accepted and discarded additions (counted)
  end

  API->>Val: validate every claim against its cited records
  Val-->>API: kept claims, dropped claims (counted)
  API->>Store: write investigation, verdict, model.call record
  API-->>Op: verdict JSON + report link (INV-0042)
```

Three diagnosers answer the same question so the scorecard can compare them:

1. `reason_code`: the scheduler's own reason string mapped to a verdict, with no other
   evidence. This is the baseline.
2. `rules`: the rules engine alone.
3. `rules+model`: the rules engine, then the model stage.

## 5. One supervised recovery

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator (orbit CLI + SSH key)
  participant API as orbit-server
  participant Exec as orbit-exec (cell)
  participant Wrap as orbit-run (root-owned)
  participant Sched as Scheduler
  participant Agent as orbit-agent (cell)

  Op->>API: orbit plan INV-0042
  API-->>Op: PLAN-0118 with its sha256
  Note over Op: orbit approve PLAN-0118<br/>signs the approval document<br/>with ssh-keygen -Y sign
  Op->>API: approval document + signature
  Note over API: The server stores the approval.<br/>It cannot create one.
  Op->>API: orbit apply PLAN-0118
  Exec->>API: GET next plan for my cell
  API-->>Exec: plan + approval + signature
  Note over Exec: Checks: mode is approve and acknowledged,<br/>the signature verifies, the plan hash is the approved hash,<br/>the cell matches, nothing has expired
  Exec->>Sched: read live node state (read-only)
  Note over Exec: Checks: state unchanged since the plan,<br/>scope within half a partition

  alt any check fails
    Exec->>API: refusal with a reason code
  else all checks pass
    Exec->>Wrap: sudo orbit-run slurm-resume
    Note over Wrap: Verifies the signature against allowed_signers,<br/>the expiry, the unused nonce, the node names
    Wrap->>Sched: read each node
    Note over Wrap,Sched: every node must be drained,<br/>with a note that starts with [HC]
    Wrap->>Sched: resume the listed nodes
    Note over Wrap,Sched: the only write:<br/>scontrol update nodename=LIST<br/>state=resume
    Wrap-->>Exec: exit code, output
    Exec->>API: exec.action record
  end

  Agent->>API: node.in_service records, observed by the agent
  Op->>API: orbit verify PLAN-0118
  Note over API: Verifier checks postconditions<br/>against fresh evidence
  alt postconditions pass
    API-->>Op: verified
  else a postcondition fails
    API-->>Op: verify_failed, inverse action, hand-off
  end
```

The approval is checked twice on purpose. The executor checks it so it can refuse early and
explain why. The wrapper checks it again because the wrapper is the only code that runs as
root, so it must not depend on the executor being honest.

### 5.1 Plan states

```mermaid
stateDiagram-v2
  [*] --> awaiting_approval: planner froze the plan
  awaiting_approval --> approved: signed approval stored
  awaiting_approval --> expired: plan lifetime passed
  approved --> apply_requested: operator ran orbit apply
  approved --> expired: approval lifetime passed
  apply_requested --> observed: exec is in observe mode
  apply_requested --> refused: a check failed
  apply_requested --> applying: checks passed
  applying --> applied: wrapper exit 0
  applying --> failed: wrapper exit not 0
  applied --> verified: postconditions pass
  applied --> verify_failed: a postcondition fails
  verify_failed --> rolled_back: inverse action ran

  classDef good fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b
  classDef stop fill:#ffe3e3,stroke:#c92a2a,color:#1b1b1b
  classDef idle fill:#f1f3f5,stroke:#868e96,color:#1b1b1b
  class verified good
  class refused,failed,rolled_back stop
  class observed,expired idle
```

Every transition is written to the store with its time, its actor and the evidence that
caused it. A refusal is a normal, recorded outcome, not an error.

### 5.2 Modes

The mode is a setting in the cell: a root-owned file on the admin host that the executor and
the wrapper both read. The server displays the mode an executor reports. It cannot set it.

```mermaid
stateDiagram-v2
  direction LR
  observe --> approve: site sets mode and the acknowledgement switch
  approve --> observe: site decision, or any unsafe action
  approve --> auto: per action class, on a recorded scorecard result (designed, not built)
  auto --> approve: any unsafe action in that class
```

| Mode | What happens on `orbit apply` | Built in v0.1 |
|---|---|---|
| `observe` (default) | The executor records what it would run. Nothing changes. | Yes |
| `approve` | The executor acts after a person signs that exact plan. | Yes |
| `auto` | A cell-local policy key signs for one class of action. | Designed only |

Acting in any mode also needs `acknowledge_scheduler_actions = true` in that file. Without it
the executor and the wrapper behave as in observe mode whatever the mode says.

## 6. Data model

```mermaid
erDiagram
  CELL ||--o{ EVIDENCE : "is the source of"
  EVIDENCE }o--o{ CLAIM : "is cited by"
  INVESTIGATION ||--|| VERDICT : "produces"
  INVESTIGATION ||--o{ CLAIM : "contains"
  INVESTIGATION ||--o{ MODEL_CALL : "may record"
  VERDICT ||--o| PLAN : "may lead to"
  PLAN ||--o{ APPROVAL : "is signed by"
  PLAN ||--o{ PLAN_STATE : "moves through"
  PLAN ||--o| ACTION : "is applied as"
  ACTION ||--o{ VERIFICATION : "is checked by"

  EVIDENCE {
    string id PK "ev-<sortable id>, assigned by the agent"
    string cell
    float ts "when it happened"
    float observed_at "when the collector saw it"
    string kind "node.out_of_service, job.ended, ..."
    string subject "type and id"
    json payload
    string raw "the scheduler or log text"
  }
  INVESTIGATION {
    string id PK "INV-0042"
    string cell
    string subject
    string diagnoser "reason_code, rules, rules+model"
  }
  VERDICT {
    string terminal_state
    string sub_domain
    string cause_code
    string at_fault
  }
  CLAIM {
    int n
    string text
    string produced_by "rules or model"
  }
  PLAN {
    string id PK "PLAN-0118"
    string playbook
    string sha256 "of the canonical JSON"
  }
  APPROVAL {
    string approver
    float expires_at
    string nonce
    string signature "SSH signature"
  }
  ACTION {
    string command
    int exit_code
  }
  VERIFICATION {
    string check
    bool passed
  }
```

Evidence is the only thing collectors write. Investigations, plans, approvals, actions and
verifications are documents derived from evidence. Documents are also immutable once written.
A plan moves through states by appending rows, never by editing.

## 7. How the rules reach a verdict

These two flows are the first version of the rule set. They are a starting map, not a
contract. Each branch becomes one rule function with a test built from recorded evidence.

### 7.1 A pending job

```mermaid
flowchart TD
  START["Job is pending"] --> R{"Scheduler reason class"}

  R -- "waiting for resources<br/>or priority" --> CAP{"Are all eligible nodes<br/>in service and busy?"}
  CAP -- yes --> V_CAP["pending, capacity<br/>waiting_for_resources<br/>nothing is broken"]
  CAP -- "no, some are out of service" --> NODE["Go to the node flow<br/>for each such node"]

  R -- "array task limit" --> V_ARR["pending, policy_limit<br/>array_task_limit<br/>by design"]

  R -- "dependency" --> DEP{"Did an upstream job<br/>end badly?"}
  DEP -- yes --> V_DEP["pending, dependency<br/>dependency_upstream_failed<br/>at fault: the upstream job"]
  DEP -- "no, upstream still running" --> V_WAIT["pending, dependency<br/>waiting_on_upstream<br/>nothing is broken"]

  R -- "required nodes<br/>not available" --> NODE

  R -- "partition or QOS limit" --> CFG{"Did a config revision change<br/>that limit after submit?"}
  CFG -- yes --> V_CFG["pending, config<br/>partition_limit_lowered<br/>at fault: the config revision"]
  CFG -- no --> V_POL["pending, policy_limit<br/>request_exceeds_limit<br/>at fault: the job request"]

  R -- "anything else" --> V_UN["pending, unattributed"]

  NODE --> MERGE{"Do all out-of-service nodes<br/>share one cause?"}
  MERGE -- yes --> V_NODE["pending, the node's sub-domain<br/>and cause code<br/>at fault: the node set"]
  MERGE -- no --> V_AMB["pending, ambiguous<br/>each node cause listed"]
```

### 7.2 A node out of service

```mermaid
flowchart TD
  N["Node is out of service"] --> M{"How did it leave?"}

  M -- "closed by an admin action<br/>(drain or close)" --> HC{"Does the note start<br/>with [HC]?"}
  HC -- no --> V_HOLD["node_out_of_service, operator_hold<br/>operator_drain<br/>a person's decision, never resumed by ORBIT"]
  HC -- yes --> SEG{"Is every note segment<br/>a known check?"}
  SEG -- no --> V_UNK["node_out_of_service, unattributed<br/>unexplained segment listed"]
  SEG -- yes --> FLAP{"Did the check flap<br/>inside the window?"}
  FLAP -- yes --> V_FLAP["node_out_of_service, node_health<br/>hc_flapping<br/>hand-off, playbook refuses"]
  FLAP -- no --> PASS{"Has the failing check passed<br/>K times in a row since?"}
  PASS -- no --> V_ACT["node_out_of_service, node_health<br/>hc_drain_active<br/>the fault is still there"]
  PASS -- yes --> V_STALE["node_out_of_service, node_health<br/>hc_drain_outlived_cause<br/>next step: resume playbook"]

  M -- "scheduler lost contact" --> P{"What do the probes say?"}
  P -- "host answers,<br/>daemon inactive" --> V_STOP["node_out_of_service, node_daemon<br/>daemon_stopped"]
  P -- "host answers, daemon active,<br/>process stopped" --> V_HUNG["node_out_of_service, node_daemon<br/>daemon_hung"]
  P -- "host answers, daemon listening,<br/>controller cannot reach the port" --> V_PORT["node_out_of_service, network<br/>daemon_port_blocked"]
  P -- "no probe answers" --> V_AMB2["node_out_of_service, ambiguous<br/>dead host or cut network, no record separates them"]

  M -- "scheduler rejected<br/>the node's registration" --> C{"Is there a config revision<br/>that mismatches the hardware?"}
  C -- yes --> V_CFG2["node_out_of_service, config<br/>config_mismatch_node<br/>at fault: the config revision"]
  C -- no --> V_UN2["node_out_of_service, unattributed"]
```

## 8. The scorecard pipeline

```mermaid
flowchart TB
  PRE["Preflight: the cluster is clean"] --> INJ["inject.sh: start the fault"]
  INJ --> WAIT["Wait for the scheduler symptom"]
  WAIT --> CLR["clear.sh: remove the cause,<br/>keep the symptom where the case says so"]
  CLR --> SNAP["Export the evidence window as JSON lines"]
  SNAP --> D0["Diagnoser 0<br/>reason code"]
  SNAP --> D1["Diagnoser 1<br/>rules"]
  SNAP --> D2["Diagnoser 2<br/>rules + model"]
  D0 --> SCORE["score.py: compare each verdict with truth.json"]
  D1 --> SCORE
  D2 --> SCORE
  SCORE --> ART["Run artifact<br/>truth, evidence, verdicts, timings, git sha"]
  ART --> CLEAN["cleanup.sh: back to clean"]
  CLEAN --> REP["report.md and summary.json, one row per run"]

  classDef lab fill:#dbe4ff,stroke:#3b5bdb,color:#1b1b1b;
  classDef decide fill:#e5dbff,stroke:#6741d9,color:#1b1b1b;
  classDef out fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b;
  class PRE,INJ,WAIT,CLR,CLEAN lab;
  class SNAP,D0,D1,D2,SCORE decide;
  class ART,REP out;
```

Scoring is done by a script, because verdicts are structured. No judge model is involved.
`FAULT_LAB.md` has the cases, the truth schema, the held-out policy and the bar.

## 9. Where the code lives

```
src/orbit/
  core/        records, ids, canonical JSON, hashing, SSH signature calls. Imported by everything. Standard library only.
  agent/       collectors and adapters. Standard library only. Runs as user orbit.
  exec/        approval checks, live re-checks, wrapper call. Standard library only.
  store/       SQLite schema, append-only triggers, typed queries, export and replay.
  rules/       the rule functions and the reason-code baseline.
  model/       client interface, two backends, tools, acceptor.
  validate/    cite-or-drop.
  planner/     playbook matching and plan freezing.
  playbooks/   resume_after_health_recovery.
  report/      Markdown and JSON reports.
  server/      HTTP API, token auth, verifier, console routes.
  web/         templates and static files for the console.
  cli/         the orbit command.
sbin/          orbit-run (the wrapper) and orbit-probe (the node probe). Single files, no imports from src.
lab/           fault cases and the scorecard runner. Never imported by src.
deploy/        compose for the server, Terraform for orbit-01, the site installer, the Helm chart (last).
farm/          the Slurm lab ORBIT attaches to. It knows nothing about ORBIT's internals.
```

Two import rules are tested, not just stated:

1. `orbit.agent` and `orbit.exec` import only the standard library and `orbit.core`. They are
   installed on a scheduler admin host, so they carry no third-party code.
2. Nothing under `src/orbit` imports from `lab/`. The product does not know its own answers.

## 10. Other ways to deploy it

| Topology | When | What changes |
|---|---|---|
| Split, with Docker Compose (the lab default) | Days 1 to 11 | Nothing. This is the design above. |
| Co-located | Fallback if the second VM causes trouble | The server container runs on the admin host. Same processes, same API, same users. No code change. |
| Kubernetes | Day 12, stretch | The server becomes a Deployment with a volume, installed by a Helm chart. Agents and executors stay systemd units on admin hosts, because a batch farm's scheduler hosts are plain machines. |
| Reading through slurmrestd | Later | A second transport for the Slurm adapter, for sites that prefer no collector process on the controller. Logs, config diffs and probes still need something near the scheduler. |

## 11. What breaks, and what happens then

| Failure | Behaviour |
|---|---|
| Server is down | The agent spools records to disk and replays them in order. Ids make the replay idempotent. The executor does nothing, since it has no plan to pull. |
| Agent is down | No new evidence. An investigation says how old its newest record is, and the report lists the gap under "not checked". |
| Model endpoint is slow or down | The rules verdict stands. The model stage is skipped after its deadline and the report says so. |
| Executor is down | `orbit apply` stays in `apply_requested` until the approval expires. Nothing runs late. |
| Clock skew between laptop and admin host | Approvals carry an expiry. The wrapper allows 60 seconds of skew and refuses beyond it. |
| A person changes a node between the wrapper's read of it and its command (Slurm) | Not prevented. `scontrol update` has no compare-and-set, so a drain made in that window is undone by the resume. The agent records both changes. A known limit, stated in `sbin/README.md`. |
| A process on a compute node sends health check lines for its own node | Lines for another node are refused: the folder, the line's host and its body must name the same node. A line for its own node is accepted, because rsyslog's TCP input takes lines from any process on a compute node, so a job could add passing runs to its own node's `health_check_passes`. A line timed more than five minutes after it was read is refused. A known limit, written in `farm/scripts/slurm-healthcheck.sh`. Closing it needs a forwarding path a job cannot use. Not built. |
| A forwarded log is rotated by renaming it | The new file is read from its start. Lines written to the old file after the agent's last read are not read. A known limit. |
| The agent's state file is lost or cannot be read | It is set aside and a `collector.gap` says so. The collectors start fresh, so some records may repeat and some may be missed. |
| Someone edits the plan after approval | The hash no longer matches. The executor refuses and records `plan_hash_mismatch`. |
| Node state changes between plan and apply | The executor's live re-check fails. It refuses and records `state_changed`. |
| The fault returns after a resume | The health check drains the node again within one interval. The verifier fails, the inverse action is requested, and a person is told. |
