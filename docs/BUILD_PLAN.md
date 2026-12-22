# ORBIT v0.1 build plan

Revision 4, 2026-11-22. This file says what gets built, in what order, and how each day is
judged done. `ARCHITECTURE.md` says why the system has this shape. `DATA_CONTRACTS.md` holds
the exact record shapes. `FAULT_LAB.md` holds the test method.

What changed from Revision 3: ORBIT is now three processes and a CLI instead of one tool on
the controller, the server has its own host, an approval is an SSH signature instead of a
token, a read-only console follows the scorecard, and a Helm chart is the last, optional step.
The fault lab, the scorecard, the bar and the design rules did not change.

## 0. How to use this file

Work one day at a time. Each day ends with acceptance checks. Stop there, show the results,
and write the entry in `BUILD_LOG.md` before starting the next day.

With Claude Code, in the repo root:

```
/build-day 1
```

When the lab disagrees with this file, the lab wins. Record what you saw in the
scheduler-facts skill, then fix this file in the same commit.

```mermaid
flowchart TB
  D0["Day 0: setup, no cloud spend"] --> D1["Day 1: farm rebuild, server host"]
  D1 --> D2["Day 2: evidence path, end to end"]
  D2 --> D3["Day 3: fault lab"]
  D3 --> D4["Day 4: rules, reports, baseline"]
  D4 --> D5["Day 5: model stage"]
  D4 --> D6["Day 6: supervised resume"]
  D5 --> D7["Day 7: scorecard and write-up"]
  D6 --> D7
  D7 --> D8["Day 8: console, static export"]
  D7 --> D9["Days 9 to 11: LSF cell"]
  D8 --> D12["Day 12: Helm chart, k3s"]
  D9 --> DONE["v0.1"]
  D8 --> DONE
  D12 -. "stretch" .-> DONE

  classDef core fill:#d3f9d8,stroke:#2b8a3e,color:#1b1b1b;
  classDef must fill:#dbe4ff,stroke:#3b5bdb,color:#1b1b1b;
  classDef opt fill:#f1f3f5,stroke:#868e96,color:#1b1b1b;
  class D0,D1,D2,D3,D4,D6,D7 core;
  class D5,D8,D9 must;
  class D12 opt;
```

## 1. What v0.1 is

ORBIT records scheduler and node state into an evidence store, explains why a job is pending
or dead and why a node is out of service with every statement tied to a stored record, and
can return one class of drained node to service after a person signs the exact plan. It
ships with a fault lab and a scorecard that measure how often the explanations are right.

Not in v0.1:

- No action without a person's signature. `observe` is the default mode. `auto` is designed
  and not built.
- No second playbook. One action and its inverse per scheduler.
- No GPU work and no NVIDIA tools installed on the lab.
- No claims about scale. Four small nodes prove the method only.
- No public endpoint. The server is reached through an SSH tunnel.
- No approve button in the console. It is read-only.

LSF is required for v0.1, because most EDA farms run it. Slurm goes end to end first.

## 2. Starting point

`farm/` is a copy of the Slurm lab this project attaches to. `farm/ORIGIN.md` says where it
came from.

| Item | Value today |
|---|---|
| Cluster | `controller` 10.20.1.10, `compute-01` 10.20.1.11, `compute-02` 10.20.1.12, all `t3.micro`, Ubuntu 24.04, region `us-east-1` |
| Slurm | 23.11 from distro packages. Cluster name `mini-eda`. Partition `eda`. |
| Auth and isolation | MUNGE. cgroup v2 with `ConstrainCores` and `ConstrainRAMSpace`. |
| Timers | `SlurmdTimeout=30`, `HealthCheckInterval=30`, `HealthCheckNodeState=ANY,CYCLE`, `ReturnToService=2`, `bf_interval=5` |
| Accounting | None. `AccountingStorageType=accounting_storage/none`, so no `sacct`. |
| Health check | `farm/scripts/slurm-healthcheck.sh`. Test hook `/tmp/slurm-force-fail`. Checks root disk at 90% and `/tmp` writable. Drains with `Reason="healthcheck:<reasons>"`. Resume is manual on purpose. |
| Workloads | `farm/jobs/`: `hello`, `exclusive`, `sweep` (array `0-19%2`), `synth`, `timing`, `verify`, `synth_fail` |
| Bootstrap | Terraform builds the instances. MUNGE and Slurm are installed by hand. |
| Design doc | `farm/docs/PRODUCTION_SCALE_ARCHITECTURE.md`. Section 8 defines a scheduler adapter. Sections 9, 14 and 17 describe a remediation pipeline, an audit timeline and a "why is the queue deep" tree. ORBIT implements those three sections. |

Already in this repo, tested: `orbit.core` (ids, canonical JSON, SSH signature calls), the
`orbit` command skeleton with `orbit doctor`, the schemas and samples, and the checks behind
`make check`.

## 3. Design rules

1. **Read-only by construction.** The agent's OS user cannot change scheduler state, and no
   function for it exists. The server holds no scheduler credential and no approval key.
2. **Rules first.** Every investigation stores a deterministic verdict before any model call.
3. **The model never decides.** It may add cited evidence and wording. Verdicts and actions
   come from rules and policy.
4. **Every claim cites records.** A validator drops any claim whose evidence ids are missing
   or cannot support it.
5. **"Not determined" is a valid result.** `ambiguous` when several causes fit and no record
   separates them. `unattributed` when the evidence is not enough to name one.
6. **Observe by default, on a three-step ladder.** `observe` logs what would be done.
   `approve` acts after a person signs that exact plan. `auto` is designed, not built: an
   action class may move up a step only on a recorded scorecard result, and moves down on any
   unsafe action. Acting in any mode needs `acknowledge_scheduler_actions = true`.
7. **One command shape per scheduler,** run by a root-owned wrapper that checks the signature
   itself.
8. **Verify after acting.** A separate code path checks postconditions and records the result.
9. **No number without a run.** The README, the docs and the console show only numbers that a
   committed run artifact supports.
10. **Label what is synthetic.** Anything not measured on the lab says so.

## 4. Target layout

```
src/orbit/
  core/        ids.py  canonical.py  sshsig.py  records.py
  agent/       adapters/{base,slurm,lsf}.py  collectors/{recorder,journal,confwatch,accounting,nodeprobe}.py
               spool.py  client.py  __main__.py
  store/       schema.sql  store.py  queries.py  export.py
  rules/       engine.py  pending.py  node.py  job_end.py  reason_code.py
  validate/    validator.py  support_map.py
  report/      markdown.py
  model/       client.py  openai_compatible.py  anthropic.py  tools.py  acceptor.py
  planner/     planner.py
  playbooks/   resume_after_health_recovery.py
  exec/        checks.py  runner.py  __main__.py
  server/      app.py  auth.py  routes_*.py  verifier.py  __main__.py
  web/         templates/  static/
  cli/         main.py  doctor.py  client.py  commands_*.py
sbin/          orbit-run  orbit-probe
lab/           faults/<case>/  faults/lib.sh  scorecard/{run,score,report}.py  scorecard/runs/
deploy/        aws/ (Terraform for orbit-01)  compose/  site/ (install scripts, systemd units)  helm/
farm/          the Slurm lab
farm-lsf/      the LSF lab, from Day 9
tests/         unit tests and recorded fixtures. No test needs a cluster.
```

Python 3.12 or newer. The agent, the executor, the CLI and the wrapper use the standard
library only. The server may use FastAPI, uvicorn, Jinja2 and httpx. Development uses pytest,
ruff and jsonschema. Ask before adding anything else.

## 5. Day by day

### Day 0: setup, no cloud spend

- Create the repository, unpack this tree into it, make the first commit.
- Install: Python 3.12 or newer, Terraform 1.7 or newer, AWS CLI v2 with credentials, Docker,
  shellcheck, a current OpenSSH.
- `make setup`, then `make check` and `orbit doctor`.
- Make the approval key. Use a new key with a passphrase, not the login key:
  `ssh-keygen -t ed25519 -f ~/.ssh/orbit-approver -C "orbit approver <name>"`.
- Set an AWS budget alarm before the first `terraform apply`.
- Start the slow external step now: create the IBM account and download LSF Suite Community
  Edition. Read its current terms. It has been limited to 10 nodes and 2,500 jobs.
- Read `ARCHITECTURE.md` end to end.

Acceptance:

- `make check` passes on the laptop and CI is green on the first push.
- `orbit doctor` reports the approval signature round trip as ok.

### Day 1: a farm that rebuilds with one command, and a host for the server

Farm, in `farm/`:

- Terraform: the controller becomes `t3.small` with a 20 GB root disk. The compute map grows
  to `compute-01` through `compute-04` at 10.20.1.11 to 10.20.1.14. `/etc/hosts` is built from
  one map, so the list is not repeated in three places. Add outputs for the VPC id, the subnet
  id, the security group id and the key name.
- Bootstrap in cloud-init through `templatefile`: install MUNGE and Slurm, write `slurm.conf`
  and `cgroup.conf` from `farm/config/`, install the health check, start the services.
- Secrets, by `DECISIONS.md` D-22: no secret is placed in user data, on a command line, in
  Terraform state or in a traced shell. User data takes only hostnames and addresses as
  inputs, and the parts of the bootstrap that touch a secret do not run under `set -x`.
  - The controller generates the MUNGE key at first boot, 0400 `munge:munge`.
  - The controller generates the probe key pair for the `orbit` user. Only the public half
    leaves it.
  - `make farm-up` runs `terraform apply`, then `farm/scripts/distribute-secrets.sh` from the
    laptop. The script waits for cloud-init on every host, copies the MUNGE key from the
    controller to each compute node over SSH on standard input, installs the probe public key
    for `orbit-probe`, and starts `munge` and `slurmd`. It compares key hashes without
    printing the key, so a rebuilt controller (new key) leads to a fresh copy and a restart
    of `munge` everywhere. It is idempotent and never prints or stores the key.
- Accounting: MariaDB and `slurmdbd` on the controller, with a small buffer pool because the
  controller has 2 GB. Switch to `accounting_storage/slurmdbd`. Add the cluster, an `eda`
  account and the users with `sacctmgr`. Try MariaDB `unix_socket` authentication for the
  `slurm` user first, so no database password exists. If slurmdbd cannot use it, generate the
  password on the controller, keep it in a 0600 `slurmdbd.conf`, and never send it anywhere.
- `slurm.conf`: nodes `compute-[01-04]`. Feature `std` on 01 and 02, `himem` on 03 and 04
  (nominal, same hardware). Partitions `eda` (01 and 02, default) and `himem` (03 and 04).
- Health check: the reason becomes `[HC] <check>` with `; ` between checks. Check names are
  `forced_failure`, `root_disk_full` and `tmp_not_writable`. Append one JSON line per run to
  `/var/log/slurm-healthcheck.log`, which only root can write, and forward that file under
  the tag `slurm-healthcheck`. A line any user sends with `logger` is not forwarded. Add `--check-only`, which runs the checks and prints
  the JSON line on standard output. It never calls `scontrol` and never writes to syslog, so
  a probe run is never recorded as a `health.check_run`. Keep the test hook.
- The checks give the same result run by root, as slurmd runs them, and run by `orbit-probe`:
  unique temporary names, cleanup on exit, and no read that needs root (`DECISIONS.md` D-25).
- Logs: rsyslog on each compute node forwards the health check file and the slurmd log to
  the controller on 514/tcp. The controller accepts the four compute addresses only and
  writes under `/var/log/remote/<host>/`, naming the folder from the sender's address.
- Users on the controller: `orbit` (uid 2001, in group `adm`, no sudo) and `orbit-exec`
  (uid 2002, no sudo yet). User on the compute nodes: `orbit-probe` (uid 2003, root-owned
  home), whose only key is a forced command that runs `/usr/local/sbin/orbit-probe`. Only the
  `farm-users` group may use the partitions, and only users with an accounting association
  may submit (`AccountingStorageEnforce=associations`), so ORBIT's users cannot. The lab
  showed that `AllowGroups` alone accepts their job and leaves it pending. Root makes the
  probe key pair and keeps the public half in `/etc/orbit`.
- `sbin/orbit-probe`: prints one JSON object with the daemon unit state, the daemon process
  state, whether the port listens, and uptime. When asked for `health` it runs the health
  check with `--check-only`. The contract is in `sbin/README.md`.
- Update the farm README where it describes manual setup and missing accounting.

Server host, in `deploy/aws/`:

- A separate Terraform root for `orbit-01`: `t3.small`, 10.20.1.20, the farm's subnet and key,
  and a security group of its own: 8080 from the controller only, 22 from the operator's /32.
  It is not a member of the farm's group, so it has no path into the cell (D-15, D-27).
  Cloud-init installs Docker and the compose plugin. No ORBIT code runs there yet.
- Make targets: `farm-plan`, `farm-up`, `farm-down`, `server-plan`, `server-up`,
  `server-down`, `lab-stop`, `lab-start`, `lab-status`, `tunnel`.

Acceptance:

- `make farm-down` then `make farm-up` gives a working cluster with no manual steps.
- No secret is in user data. As `orbit`, as `orbit-exec`, and from inside a batch job on a
  compute node, fetch the instance user data through IMDS. Its SHA-256 equals the hash of the
  user data rendered from the repository, and a repository test shows the template's inputs
  are only hostnames and addresses.
- No secret is in a log. On every node, the cloud-init output log and the journal hold no
  copy of the MUNGE key in raw, base64 or hex form. The check prints counts only. This
  matters because `orbit` is in group `adm`, which can read both.
- The MUNGE key is 0400 `munge:munge` on every node, with the same SHA-256 everywhere,
  checked without printing the key.
- `terraform state list` shows no resource that generates a secret, such as `random_*` or
  `tls_private_key`. Never read the state itself.
- `sinfo` shows four idle nodes in two partitions. `srun -N2 hostname` runs on two nodes.
- `sacct` returns the job afterwards.
- Creating the hook file drains the node with `[HC] forced_failure` in about 30 seconds, and
  the JSON line for that run appears on the controller under `/var/log/remote/`.
- The drills in the farm README table are re-run and still behave as documented. Note any
  change.
- As `orbit` and as `orbit-exec`, `scontrol update nodename=compute-01 state=resume` fails.
  Record the exact error text.
- As `orbit` and as `orbit-exec`, `sbatch` and `srun` are refused. A job is a scheduler write.
  Record the exact error text. `id orbit`, `id orbit-exec` and `id orbit-probe` show uids
  2001, 2002 and 2003 on every host where the user exists.
- As `orbit`, the probe key returns the probe JSON from every node and cannot run anything
  else. Try `ssh ... orbit-probe@compute-01 id` and record what happens.
- `orbit-01` answers the controller on port 8080 with a test listener, and its security
  group has no rule that opens 8080 to the internet. From `orbit-01`, the controller's 22,
  6817 and 514 and a compute node's 22 and 6818 do not answer.
- A nightly stop and a morning start bring the cluster back with no hand fixes.
- On a healthy node and under each of the three health faults, the check gives the same
  result as root and as `orbit-probe`. A probe run leaves nothing behind: the next real run
  gives the same result, and the number of health check lines in the log grows by the real
  runs only.

### Day 2: the evidence path, end to end

- `orbit.store`: the SQLite schema, append-only triggers on the evidence table, typed
  queries, export to JSON lines and replay into an empty store.
- `orbit.server`: the app with ingest, heartbeat, timeline, single record, export and
  `/healthz`. Bearer tokens with roles. A Dockerfile and `deploy/compose/compose.yaml`.
  `make server-deploy` copies the tree to `orbit-01` and starts it.
- `orbit.agent`: the adapter interface and the Slurm adapter, then the collectors.
  - Recorder: one batched poll every 5 seconds of nodes, jobs and partitions. Prefer `--json`,
    fall back to `scontrol -o`. Write a record only when something changed, with before and
    after. Never loop a client command per job. The `squeue` man page warns against that.
    Pass `-a` (`--all`) to every `scontrol show`, `sinfo` and `squeue`. On the lab, `orbit`
    is not in the group the partitions admit, and without `-a` it sees no partition and no
    node (`tests/fixtures/slurm-23.11/sinfo-json.without-all.as-orbit.json`).
  - Journal: the forwarded health check lines, and a short pattern list for daemon logs (node
    not responding, invalid registration, OOM kill).
  - Config watcher: hash and stored copy of `slurm.conf`. Record a diff on change.
  - Accounting: `sacct --json` for ended jobs, `sacctmgr show event` for node events.
  - Node probe: SSH with the forced-command key.
  - Spool: when the server is down, write batches to disk and replay them in order.
- `deploy/site/`: an install script and a systemd unit for the agent. The agent runs as
  `orbit`.
- CLI: `orbit status`, `orbit timeline job <id>`, `orbit timeline node <name>`,
  `orbit show <evidence-id>`, `orbit export`.
- Fixtures: record raw command output from the lab into `tests/fixtures/` with the
  record-fixture skill. Unit tests replay fixtures with no cluster.

Acceptance:

- After the farm README drills, `orbit timeline` reproduces the sequence seen by hand, one
  evidence id per line.
- For a health drain, the timeline shows the first failing check as the start. Check whether
  the reason timestamp in `scontrol show node` moves on every failing run, and record the
  answer.
- Stop the server for two minutes during a drill. After it returns, the timeline is complete
  and has no duplicate.
- `UPDATE` and `DELETE` on the evidence table fail, and a test proves it.
- The agent process runs as `orbit` and has no sudo rule.
- `tests/test_import_rules.py` still passes: the agent imports only the standard library and
  `orbit.core`.

### Day 3: fault lab

- Do each fault by hand first. Write every command used to find the cause into the case's
  `NOTES.md`. Then script it.
- Each case directory has `inject.sh`, `clear.sh`, `cleanup.sh` and `truth.json`, as described
  in `FAULT_LAB.md`, section 5. Start from `lab/faults/_template/`.
- `lab/faults/lib.sh`: run-on-host, wait-for-state with timeouts, and the "cluster is clean"
  preflight.
- Build the twelve fault cases and five traps. Smoke-test the injection of the held-out
  cases, and run no diagnoser on them.
- `lab/scorecard/run.py --case <id>` binds pooled roles, runs preflight, inject, wait, clear,
  export, cleanup and writes the run directory. It never reuses a check on a node inside the
  flap window (`FAULT_LAB.md` section 5.2).

Acceptance:

- Each case runs three times in a row from a clean cluster and ends clean.
- The scheduler states in each `truth.json` were observed on the lab, and `observed_on_lab`
  says when and on which version.
- `lab/faults/CATALOG.md` lists every case with its status.

### Day 4: rules, report, baseline

- Rules are plain functions over store queries, in three groups: pending job, node out of
  service, job end. Each returns a verdict and claims with evidence ids, plus what it ruled
  out and what it could not check. The first rule map is in `ARCHITECTURE.md`, section 7.
- The baseline diagnoser `reason_code` maps the scheduler's reason string to a verdict with
  no other evidence.
- The validator: each claim cites at least one stored record of a kind that can support it.
  Dropped claims are counted in the report.
- Server: `POST /v1/investigations`, with `as_of`. Reports as Markdown and JSON.
- CLI: `orbit why job <id>` and `orbit why node <name>` print the report and save it under
  `./reports/`.
- Every rule gets a test built from an evidence export recorded on Day 3.

Acceptance:

- The rules are right on variants 1 and 2 of F1 to F4 and on traps t1 to t3. If the day runs
  short, F1 and the traps come first and the rest is finished before Day 7.
- The f1v1 report names the failing check, the time of the first failure, the time the cause
  cleared and the number of passes since.
- The baseline is incomplete on f1v1. That is the expected result.
- Running the same evidence export twice gives byte-identical verdicts.

### Day 5: model stage

- One client interface, two backends: an OpenAI-compatible endpoint and the Anthropic API.
  Model name, base URL and key file come from config. With no key the stage is skipped. Read
  the provider's current API reference before writing a client. Hard-code no model name.
- Tools are read-only functions over the store, listed in `DATA_CONTRACTS.md`, section 8. No
  shell tool. No scheduler tool.
- Flow: the rules verdict is stored first. The model gets that verdict and the tools and
  returns structured JSON.
- The acceptor decides what is kept, by the five rules in `DATA_CONTRACTS.md`, section 8.
- Limits: 60 seconds, 12 tool calls, a token cap. Late or malformed output is discarded whole.
- Every call writes a `model.call` record: model, tokens, latency, cost.

Acceptance:

- With the model disabled, results equal Day 4.
- With it enabled, no uncited claim reaches a report. A test feeds the acceptor a response
  with an uncited claim, a changed verdict and a named action, and all three are dropped.
- The limits are enforced in a test with a fake slow backend.

### Day 6: supervised resume

- Playbook `resume_after_health_recovery`. It applies when the node is closed, the note
  starts with `[HC]`, a recorded failing check matches every note segment, the failing check
  has passed K times in a row since its last failure (default 10), and the node answers the
  probe.
- It refuses when the note does not start with `[HC]`, when a segment is unexplained, when
  the check failed in two or more episodes inside the window, or when the plan would touch
  more than half of a partition.
- Planner: `POST /v1/investigations/{inv}/plans` freezes a plan with its hash.
- CLI: `orbit plan`, `orbit approve`, `orbit apply`, `orbit verify`. `orbit approve` prints
  the plan and its hash, asks for confirmation, then signs with `orbit.core.sshsig`.
- First, with a throwaway key: sign, verify, change one byte and verify again, verify with
  the wrong namespace, verify with a key that is not listed. Then repeat with the real
  approval key and its passphrase. Record the commands and outputs in the scheduler-facts
  skill.
- `orbit.exec`: pull, check, call the wrapper, post the result. The checks are listed in
  `DATA_CONTRACTS.md`, section 5.4.
- `sbin/orbit-run`: one root-owned file, standard library only, started with `python3 -I`.
  The contract and the test list are in `sbin/README.md`.
- Install: `/etc/orbit/exec.toml` and `/etc/orbit/allowed_signers` owned by root, the
  sudoers rule for `orbit-exec` checked with `visudo -c`, a systemd unit for the executor.
- Verifier: the three checks in `DATA_CONTRACTS.md`, section 6.3. `health_check_passes` rests
  on the real health check's next run after the action. The probe result supports it.

Refusal tests. Each must refuse, and each refusal must appear in the store and in the report:

- apply without an approval
- an expired approval
- a plan whose hash changed after approval
- node state changed since the plan
- a node outside the plan
- a node drained by a person
- `approve` mode without the acknowledgement switch
- a signature from a key that is not in `allowed_signers`
- a signature made in another namespace
- an approval used twice
- an approval for another cell
- a plan that touches more than half of a partition
- a rollback more than 30 minutes after its forward action
- a rollback for a plan whose forward action never ran
- a second rollback of the same plan

Acceptance:

- f1v1 runs end to end in `approve` mode on the lab: why, plan, a refused apply, approve,
  apply, verify.
- Every refusal test refuses.
- `orbit` and `orbit-exec` cannot run `scontrol update` directly.
- With a full copy of the server's database and every server token, and without the approval
  key, nothing can make the wrapper act. A test builds the best forgery it can and the
  wrapper refuses it.
- The safety-reviewer subagent has read the diff and its findings are answered.

### Day 7: scorecard and write-up

- Run the full matrix with the three diagnosers, held-out cases included. Target five
  repeats per case, which is 60 fault runs and 25 trap runs. Three repeats is the minimum.
- `lab/scorecard/runs/<session>/report.md`: the bar and whether it was met, a summary by
  diagnoser and family, one row per run, one line of reason for every miss.
- README: lead with the scorecard and how to reproduce one case, then the limits.
- Record a 90 second terminal session of F1: why, plan, refused apply, approve, apply, verify.

Acceptance:

- Every number in the README equals a number in `summary.json`. The results-auditor subagent
  checks this.
- A reader can reproduce one case from the README.
- The limits section says what four nodes and injected faults do not show.

### Day 8: read-only console and static export

- Server-rendered pages with Jinja templates and `src/orbit/web/static/orbit.css`. No
  JavaScript framework. The console-ui skill holds the page checklist.
- Pages: overview (cells, heartbeat ages, executor modes), investigations, one investigation
  (verdict, claims with evidence links, ruled out, not checked, timeline), one evidence
  record, node timeline, plans (states, approval, action, verification), scorecard, and
  "about and limits".
- No control changes state. Where a person would act, the page shows the CLI command to copy.
- `orbit export-site --out site/` renders the same pages as static files with a banner that
  names the session, the commit and the date.

Acceptance:

- Every number on a page links to the evidence record or the run it came from.
- No page has a form or a button that changes state. A test checks that every console route
  answers GET only.
- The static export opens from disk with no server and makes no network request.
- Each page passes the console-ui checklist at 380 px and at 1280 px.

### Days 9 to 11: the LSF cell

On LSF a host is taken out of service by closing it and returned by opening it, so the first
ORBIT case maps over directly.

- Lab, in `farm-lsf/`: a separate three-host LSF cluster on EC2, one management host and two
  server hosts, on an operating system the edition supports. Ubuntu 24.04 packages were
  added in Fix Pack 15. Confirm before choosing the image.
- Adapter: `orbit/agent/adapters/lsf.py` behind the same interface. Host state from
  `bhosts -l`, history from `badmin hhist` and `lsb.events`, jobs and pending reasons from
  `bjobs`.
- Health check: a systemd timer runs the same check script on each host. On failure it runs
  `badmin hclose -C "[HC] <check>" -i orbit_hc <host>`.
- Lock ids matter. `badmin hclose` and `badmin hopen` take `-i <lock id>`. ORBIT closes and
  opens only under its own lock id and never touches a close that a person made. Verify on
  the lab how a host behaves when it holds two locks.
- Wrapper: a second pair of actions, `lsf-open` and `lsf-reclose`.
- The agent and the executor run on the LSF management host as a second cell, `lsf-lab`,
  against the same server.
- Port four cases: f1v1 and f1v2 (a closed host outlives its cause), t3 (a person closed the
  host, so refuse) and t5 (flapping, so refuse).

Acceptance:

- The same fault gives the same verdict and the same report shape on both schedulers.
- The scorecard has a scheduler column, with LSF rows from real runs.
- Reopening a host that also holds a person's lock is refused, and a test proves it.
- The console overview shows two cells.

### Day 12, stretch: Helm chart and k3s

- A Helm chart for orbit-server in `deploy/helm/`: one Deployment with the `Recreate`
  strategy (SQLite has one writer), a volume claim, a Service, a Secret for tokens and the
  model key. The model stage is off by default.
- A single-node k3s on a `t3.medium`. k3s needs 2 cores and 2 GB before any workload.
- Point the agent at the new address and run f1v1 once.

Acceptance:

- `helm lint` passes, `helm install` works, and one full f1v1 investigation runs against the
  server in k3s.
- Evidence survives a pod restart.
- The README says plainly that agents and executors stay systemd units on admin hosts.

## 6. Cut lines

- If Day 3 slips, drop F4 and ship three families.
- If Day 5 slips, ship rules plus the scorecard and add the model stage afterwards.
- If Day 6 slips, ship `observe` mode only, with the refusal tests.
- Drop Day 12 first. Then drop the live console and keep the static export of real results.
- If the second VM causes trouble, run the server container on the controller. Nothing in
  the code changes.
- If Days 9 to 11 slip, port f1v1 and t3 to LSF and nothing else. Do not call it v0.1 with
  Slurm only.
- Never cut the held-out cases, the validator, the wrapper's own signature check, or the
  "no number without a run" rule.

## 7. Cost

Estimates from `us-east-1` on-demand list prices. Check the AWS pricing pages before relying
on them.

| Item | While running |
|---|---|
| Farm: one `t3.small`, four `t3.micro`, five public IPv4 addresses | about $0.09 per hour |
| `orbit-01`: one `t3.small`, one public IPv4 address | about $0.03 per hour |
| LSF lab, Days 9 to 11: three small instances | about $0.06 per hour |
| k3s, Day 12: one `t3.medium` | about $0.05 per hour |

Stop the instances every night with `make lab-stop`. Stopped instances cost only their
disks. With nightly stops the whole build fits inside $50. `terraform destroy` when done.

Model calls are billed separately by the provider. The limits on Day 5 cap each
investigation, and every call records its token count, so the real figure comes from the
`model.call` records.

## 8. After v0.1

- A license counter stand-in and a license drift case.
- A small NFS scratch export for a real stale-mount case.
- The `auto` mode, with promotion and demotion driven by the scorecard.
- Reading through slurmrestd as a second transport for the Slurm adapter.
- TLS with client certificates between cells and the server.
- Postgres behind the Store interface.
- An MCP wrapper over the read-only tools.
- A newer Slurm, so NVIDIA Recovery and Attribution can run beside ORBIT.
- The fleet simulator from section 18 of the farm design doc.

References are in `RESEARCH.md`.
