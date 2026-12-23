# Decisions

Each entry says what was decided, why, what else was considered, and what would reopen it.
Add an entry when a design choice changes. Do not rewrite an old one: mark it superseded and
add a new one.

## D-01. Three processes, split by what each may do

**Decision.** ORBIT is `orbit-agent` (reads, in the cell), `orbit-server` (decides, on its own
host) and `orbit-exec` with a root-owned wrapper (acts, in the cell), plus a CLI.

**Why.** A single tool on the controller would hold read access, model access and the power
to change the scheduler in one process. Splitting along trust means a fault or a compromise
in the largest and most exposed part, the server, cannot change the farm.

**Considered.** One CLI on the controller (Revision 3). Simpler, and wrong for anything that
runs as a service beside a scheduler.

**Reopen if.** Never for the split itself. The process count inside one trust level may change.

## D-02. The agent reads through the scheduler's own client commands

**Decision.** Collectors run `scontrol`, `squeue`, `sacct` and their LSF counterparts with
JSON output, as an unprivileged user on the admin host.

**Why.** It works on any site that has the scheduler, needs no extra daemon, and uses exactly
the permissions a normal user has. Logs, config diffs and node probes need a process near the
scheduler anyway.

**Considered.** slurmrestd with JWT. A good second transport, and listed for later. It needs
its own daemon and token setup, and it does not cover logs or probes.

**Reopen if.** A site forbids any process on the admin host.

## D-03. SQLite, append-only, one writer

**Decision.** One SQLite file on the server. The evidence table rejects updates and deletes
through triggers. A window can be exported as JSON lines and replayed.

**Why.** The lab writes a few records per second. One file is easy to back up, copy into a
test and inspect. Append-only is enforced by the database, not by convention.

**Considered.** Postgres from the start. More moving parts for no gain at this size.

**Reopen if.** More than one server process must write, or a cell produces more than the
file handles. The Store interface is kept small so Postgres can replace it.

## D-04. An approval is an SSH signature, not a token

**Decision.** The operator signs an approval document with their own SSH key in the
namespace `orbit-approval`. The wrapper verifies it against a root-owned list of public keys.

**Why.** A token issued by the server would make the server able to approve. With a
signature, the secret that authorises a change never leaves the operator's machine, and the
code that checks it runs as root on the admin host. Operators already have SSH keys, and
`ssh-keygen -Y` needs no new dependency.

**Considered.** Server-issued approval tokens bound to the plan hash (Revision 3). An
approval service with its own key. Hardware-backed keys, which work with the same design
through `sk-` key types.

**Reopen if.** A site already has a signing service it must use.

## D-05. One repository, with the Slurm lab copied in as `farm/`

**Decision.** ORBIT lives in a new repository. The existing lab is copied into `farm/` and
changed there. The original repository stays as it is.

**Why.** The lab and the tool change together on Day 1, and one clone must rebuild
everything. Keeping the original untouched preserves a working reference.

**Considered.** Building inside the lab repository. A git submodule, which makes the Day 1
rebuild awkward.

## D-06. Plain HTTP with bearer tokens inside the lab network

**Decision.** In the lab, agents and executors talk to the server over HTTP inside the VPC.
The farm's security group allows traffic only between its own members. The server host has
a group of its own that admits 8080 from the controller only (D-27), and the server port is
never public.

**Why.** It is a lab shortcut that keeps Day 2 about evidence. It is stated wherever the
transport is described.

**What a real site needs.** TLS with client certificates between each cell and the server,
and tokens from the site's secret store.

**Why the shortcut is tolerable.** Reading evidence is the worst a network attacker gains.
Changing the farm still needs a signature the network never carries in a reusable form: an
approval names one plan, one node list, one nonce and expires in 15 minutes.

**Amended 2026-11-23 by D-24.** Someone who can tamper with the executor's connection can
also make it ask for the one rollback a signed resume allows: a redrain of the nodes ORBIT
resumed in the last 30 minutes.

## D-07. Docker Compose first, a Helm chart last, scheduler nodes stay machines

**Decision.** The server runs under Docker Compose on one VM. A Helm chart and a k3s smoke
test are the final, optional step. Slurm nodes stay VMs.

**Why.** NVIDIA's public write-up of Recovery describes its Slurm integration as a controller
installed with a Helm chart that reaches Slurm in-cluster or over SSH, so a chart shows a
familiar deployment shape. It adds nothing to the evidence or the scorecard, so it comes
after both. Running Slurm itself on Kubernetes (Slinky) is a different project.

## D-08. A read-only, server-rendered console

**Decision.** The console is Jinja templates and one stylesheet. It shows evidence, reports,
plans and scorecard runs. It has no approve button. A static export gives a shareable copy.

**Why.** The value of a UI here is letting someone follow a claim to its record. An approve
button in a browser would move the approval secret into the least trustworthy place.

**Considered.** A single-page app. More code and a build step, for a tool with eight pages.

## D-09. Rules first, and the model never decides

**Decision.** A deterministic verdict is stored before any model call. The model may add
cited evidence, hypotheses and wording. Plain code decides what is kept.

**Why.** A verdict that can lead to an action must be reproducible from recorded evidence.
The published NVIDIA tools take the same position: rules produce the result, and where a
model is used it extracts evidence under a deadline.

**Reopen if.** The scorecard shows a class of case where rules cannot be written and the
model is reliably right. Even then the acceptor stays.

## D-10. Scoring is a script

**Decision.** `score.py` compares structured verdicts with `truth.json`. No model judges.

**Why.** A judged score is an opinion. A compared score can be recomputed by anyone from the
committed run.

## D-11. Few dependencies, and none where privilege is

**Decision.** The agent, the executor, the CLI and the wrapper use the standard library
only. The server uses FastAPI, uvicorn, Jinja2 and httpx.

**Why.** Code that runs on a scheduler admin host should be readable in one sitting and
should not pull packages from the internet. A test enforces the import rule.

## D-12. Held-out cases

**Decision.** Variant 3 of each family and traps t4 and t5 are not used while rules are
written. They are scored once, in the full run.

**Why.** The same person writes the faults and the rules. Held-out cases are the only check
that a rule generalises past the example it was written for.

## D-13. Observe by default, and the mode lives in the cell

**Decision.** The executor starts in `observe`. Acting needs `mode = "approve"` and
`acknowledge_scheduler_actions = true` in a root-owned file on the admin host. The server
shows the mode. It cannot set it.

**Why.** The site that owns the scheduler decides whether a tool may act on it, and the
setting must be out of reach of the component most likely to be compromised.

## D-14. One vocabulary across schedulers

**Decision.** Node state is recorded as a `mode` of `closed`, `lost` or `rejected`, with the
scheduler's own string kept beside it. Cause codes carry no scheduler name.

**Why.** "The same fault gives the same verdict on both schedulers" is only testable if the
verdict has no scheduler words in it.

## D-15. Agents and executors connect outward

**Decision.** The server never opens a connection into a cell. Agents push. Executors pull.

**Why.** A farm's admin hosts usually sit behind a firewall that allows outbound connections
to a known service and nothing inbound. It also means a server compromise gives no network
foothold in the farm.

## D-16. The wrapper checks everything again

**Decision.** The wrapper verifies the signature, the cell, the time window, the nonce, the
node names and the live `[HC]` state itself, although the executor has already done so.

**Why.** The wrapper is the only code that runs as root. Root code must not rely on an
unprivileged caller having been honest.

## D-17. No canary job in v0.1

**Decision.** Verification checks node state, an on-demand health check and, if one was
waiting, the waiting job. It does not submit a job of its own.

**Why.** Submitting a job is a write to the scheduler by ORBIT. It needs its own account,
its own cleanup and its own entry in the command table. Not worth it for the first playbook.

## D-18. Fault injection stays outside ORBIT

**Decision.** The lab harness runs on the laptop, injects over SSH as an admin user, and
talks to ORBIT only through the public API. ORBIT never reads a truth file.

**Why.** A tool that can see its own answer key proves nothing.

## D-19. The health check closes. ORBIT only reopens.

**Decision.** Taking a node out of service stays with the site's health check. ORBIT's one
forward action returns a node. Its only closing action is the inverse of its own resume.

**Why.** Closing is already automated everywhere and is the safe direction. The unsolved
part is the return, so that is where the first playbook goes.

## D-20. Python, FastAPI and Jinja for the server

**Decision.** One language across the agent, the server and the lab.

**Why.** The scheduler's JSON, the rules and the scoring are all data handling, and one
language keeps the rule tests and the product in the same process.

## D-21. Schema version 1 is pre-release until the first real document

**Decision.** Until ORBIT's own code writes the first document of a schema, or the first run
artifact is committed, a change to that schema keeps the number `/1` and gets a line in this
file. From then on the rule in `DATA_CONTRACTS.md` section 1.5 applies in full.

**Why.** On 2026-11-23 the only documents that exist are hand-written samples. Bumping to `/2`
before anything reads `/1` adds a version nobody uses. The rule exists to protect readers of
stored documents, and there are none yet.

**Considered.** Bumping every schema the review on 2026-11-23 touched (evidence, truth, run).

**Reopen if.** Never. It expires by itself on the first real document.

Changes made under this entry, one line each, newest last:

- 2026-11-23: `orbit.truth/1` gains the optional `role_pools` and `target_check`, and
  `orbit.run/1` gains the required `order` and `bindings` (D-23).
- 2026-11-23: `orbit.evidence/1` gains the refusal codes `rollback_too_late` and
  `no_forward_action` (D-24).
- 2026-11-23: `orbit.run/1` gains the required `applied` and `verified`, so the verified
  recovery metric in `FAULT_LAB.md` section 7 can come from `summary.json` like every other.
- 2026-12-23: `orbit.evidence/1` gains the source `orbit.agent`, for facts about the agent
  itself, such as records its spool had no room for. No other source fitted.
- 2026-12-23: `orbit.evidence/1` gains the source `journald`, for lines read from a unit's
  journal rather than from a forwarded log file (D-30).

## D-22. No secret at boot travels through user data, a command line or Terraform state

**Decision.** No secret is placed in EC2 user data, on a command line, in Terraform state or
in a traced shell. The rule covers the farm, `deploy/aws` and ORBIT's tokens.

- The controller generates the MUNGE key at first boot.
- The controller also generates the probe key pair for `orbit`. Only the public half leaves it.
- The slurmdbd database password, if one is needed at all, is generated on the controller
  and never leaves it.
- `make farm-up` runs `terraform apply`, then a laptop script copies the MUNGE key to each
  compute node over SSH on standard input, installs the probe public key, and starts the
  daemons. The script is idempotent and never prints or stores the key.

**Why.** Any local process on an instance can read that instance's user data through IMDS,
because IMDSv2 does not check which user asks. Whoever holds the MUNGE key can forge a
credential for any uid, including root, and Slurm trusts it. The Revision 4 plan put the key
in user data. That would have let `orbit`, or any job on a compute node, change the scheduler,
while the check "`scontrol update` fails as orbit" still passed.

**Considered.**

- Blocking IMDS for non-root users with an iptables owner rule. This fences one exit only.
  The key would still sit in Terraform state, in `describe-instance-attribute` output for
  anyone with read access to the AWS account, and in the cloud-init log under `set -x`.
- SSM Parameter Store with an instance role. This is worse. The role's credentials are
  served by IMDS, so any local user could fetch the key again.
- Having the controller push the key to the compute nodes. That needs a controller-to-compute
  root SSH path, a new trust edge. The laptop relay avoids it.

**Cost.** The build is no longer a single `terraform apply`. It needs SSH from the laptop,
so `update-ssh-ip.sh` matters on rebuild days.

**Reopen if.** An instance role is ever added. IMDS then serves credentials, and blocking it
for non-root users becomes necessary as well.

## D-23. The runner keeps repeats out of one flap window, and the rules stay as they are

**Decision.** The flap window stays at 60 minutes, and no diagnoser has any history hidden
from it. A truth file may bind a node at run time from a declared pool. F1 cases rotate over
the four compute nodes. The runner never reuses the same check on the same node inside the
window: it picks a clear node, or waits. Preflight fails a run whose bound node has a failing
episode of the target check inside the window. Each run records its bindings, its position
in the session and the window.

**Why.** Five back-to-back repeats of f1v1 on `compute-01` would put earlier episodes inside
the window of later runs. The rules would then answer `hc_flapping` and the playbook would
refuse. That answer is right: a node that failed, came back and failed again within an hour
is flapping. So the lab was wrong, not the rule.

**Considered.**

- Scoping the window to the time since the node last returned to service. That hides real
  history, and a real farm would not do it.
- Spacing repeats on one node by more than an hour. That gives the same protection and leaves
  the lab idle between repeats.
- Letting preflight fail and stop the session. The runner choosing a clear node gives the
  same safety, and a full session can still finish.

**Reopen if.** The lab gets fewer than two compute nodes in a partition, or a case has to
run on one fixed node.

## D-24. A rollback runs on the forward approval, within 30 minutes of the forward action

**Decision.** The approval's expiry applies to the forward action only. The inverse runs when
four things hold: the signature verifies, the nonce record shows the forward action ran, the
inverse has not run, and at most 30 minutes have passed since the forward action as the
wrapper recorded it. The mode and the acknowledgement switch apply to both. A late rollback
is refused with `rollback_too_late`, and one with no forward action with `no_forward_action`.

**Why.** Revision 4 allowed a redrain within 30 minutes of the resume, but the wrapper
checked the approval's expiry (15 minutes at most) first. So a rollback 16 minutes after
approval was refused as `approval_expired`. Measuring from the wrapper's own record also
keeps the time limit out of the reach of the server's clock.

**What it costs.** A signed resume also authorises one redrain of the same nodes, within 30 minutes of the
resume as the wrapper recorded it. The server decides when to ask for it. So the server, the
`orbit-exec` user, or anyone who can tamper with the executor's plain-HTTP connection in the
lab can drain again, once, the nodes ORBIT resumed in the last 30 minutes, and nothing else.
The mode and the acknowledgement switch still apply.

**Considered.**

- A second signature for every rollback. It is safer, but a rollback is usually needed when
  nobody is watching, and the redrain only returns the nodes to the state they were in
  before the resume, with an `[ORBIT]` note that ORBIT never resumes by itself.
- Extending the approval's lifetime to 30 minutes. That widens the forward window too.

**Reopen if.** The inverse of any action can do more than return its nodes to their earlier
out-of-service state.

## D-25. The probe and the real health check give the same answer, and the real one decides

**Decision.** The health check gives the same result run by root, as slurmd runs it, and run
by `orbit-probe` through the probe. It uses unique temporary names, cleans up, and makes no
read that needs root. `--check-only` never calls `scontrol` and never writes to syslog. After
an action, `health_check_passes` needs a passing real `health.check_run`. The probe's result
is kept as supporting evidence.

**Why.** The two runs are made by different users. A fault that only one of them sees, such
as a mode change on `/tmp` that root ignores, would make the probe and the real check
disagree. Verification would then rest on the weaker signal. A probe run that logged under
the health check's tag would also be counted as a pass towards K, so asking would change the
answer.

**Considered.**

- Running the probe's check as root through a narrow sudo rule. That adds a privilege to
  every compute node to fix a difference that careful checks avoid.
- Letting the probe decide verification on its own. It is the user's view, not the
  scheduler's.

**Reopen if.** A check is added that needs root to read what it checks.

## D-26. The wrapper reads the approval on standard input and echoes none of it

**Decision.** `orbit-run` takes one argument, the action. The approval bytes, one newline
byte and the armored signature arrive on standard input, with size limits. A refusal's
detail is fixed text and never contains input bytes. The race between the wrapper's read of
live state and its scheduler command is documented as a known limit on Slurm.

**Why.** Revision 4 had the wrapper open two paths named by `orbit-exec`, as root. A caller
could name any file root can read. Even with link and size checks, a refusal that quoted the
bytes it failed to parse would leak that file. With standard input the wrapper never opens a
path its caller chose, and fixed details mean a refusal says only which check failed.
Canonical JSON never contains a raw newline byte, so splitting at the first one cannot be
fooled.

**Considered.**

- Paths, with a check that each file is owned by `orbit-exec`. That needs a user lookup and
  still opens caller-chosen paths as root.
- A JSON envelope around both parts. The signed bytes would then sit inside a second layer
  of JSON, parsed by root before the signature is checked.

**Reopen if.** A scheduler needs input larger than the limits allow.

## D-27. The server host has its own security group

**Decision.** `orbit-01` sits in the farm's subnet with a security group of its own. It
admits 8080 from the controller and 22 from the operator's /32. It is not a member of the
farm's group, which admits only its members. The controller's rsyslog accepts the four
compute addresses only.

**Why.** Revision 4's Day 1 put `orbit-01` in the farm's group, whose rule allows every port
between members. That gave the server a network path to sshd, slurmctld, slurmd and the
log receiver on every farm host, and gave every batch job a path to the server. D-15 says a
server compromise gives no network foothold in the farm, and the safety rules say the
server never holds a network path into a cell. The Day 1 safety review found the conflict.

**Considered.** Keeping the shared group and writing an exception into D-06 and D-15. It
costs nothing to build, and it would have weakened the one promise D-15 makes.

**Reopen if.** The server needs to reach a cell for a reason no outbound connection from
the cell can serve.

## D-28. ORBIT's users are refused at submit by association enforcement

**Decision.** The farm sets `AccountingStorageEnforce=associations`. Only users with an
accounting association may submit jobs. The bootstrap gives one to `ubuntu`, and root has
one by default. `orbit` and `orbit-exec` get none. `AllowGroups=farm-users` stays on both
partitions as a second line.

**Why.** A job is a scheduler write, and ORBIT's users must not make one. On the Day 1 lab,
`AllowGroups` alone did not refuse them: `sbatch` as `orbit` exited 0 and the job sat
pending with a "not in group" reason, so it was in the queue. With association enforcement
the same `sbatch` fails at once with `Invalid account or account/partition combination
specified` and nothing is queued.

**Considered.** `EnforcePartLimits=ALL`. Its manual entry says it rejects at submit and
counts `AllowGroups`, but it also rejects every job over a partition limit at submit time.
The fault lab needs such a job to sit pending, so it would remove a fault family.

**Cost.** `AllowGroups` hides both partitions from `orbit`, so its `sinfo`, `squeue` and
`scontrol show` see nothing without `-a`. The Day 2 recorder passes `-a` everywhere.

**Reopen if.** A site needs ORBIT's users to hold an association for another reason, such as
reading accounting with `PrivateData` set.

## D-29. A token is made where it is used, and only its hash travels

**Decision.** Each bearer token is generated on the machine that uses it: the agent's token
on the admin host by the installer, kept 0600 by `orbit`; the operator's token on the
operator's laptop. The server's token file holds only the SHA-256 of each token, with its
role and, for an agent or an executor, its cell. The owner chose this on 2026-12-22.

**Why.** D-22 keeps secrets off command lines, out of user data and out of Terraform state.
A token made on the server would have to be copied by hand to where it is used, through a
terminal. A token made where it is used never leaves that machine. A copy of the server's
disk holds hashes, which do not authenticate.

**Considered.** Making every token on the server and copying it out. Simpler to explain,
and every token would cross at least two machines and a screen.

**Reopen if.** Tokens give way to TLS client certificates, as D-06 says a real site needs.

## D-30. The agent reads slurmctld through its journal, not its log file

**Decision.** The journal collector reads slurmctld with `journalctl -u slurmctld -o json`,
after the cursor it saved last time, and counts only entries whose `_SYSTEMD_UNIT` is
`slurmctld.service`. It does not read `/var/log/slurm/slurmctld.log`. Records from it carry
the source `journald`.

**Why.** On the lab the log file is `0600 slurm:slurm`, so `orbit` cannot open it, while
`orbit` reads the journal through group `adm`. The journal held the same lines as the file
(30 and 30 since the start, 2 and 2 `not responding` lines; scheduler-facts 1.4). A cursor
resumes exactly where the agent stopped, with no rotation or truncation to track. journald
fills `_SYSTEMD_UNIT` itself, so no other process can write a line that passes as
slurmctld's.

**Considered.** Making the file readable by group `adm` in the farm's bootstrap. It changes
the farm for ORBIT's sake, needs a logrotate rule to keep the mode, and still leaves offsets
and rotation to handle.

**Reopen if.** A site runs slurmctld outside systemd, or with its journal off. The file path
then comes back as an option, with the file made readable by the agent's group.

