# Glossary

Words this project uses with one fixed meaning. When code, docs or reports use one of these
words, they mean exactly this.

## ORBIT's own terms

| Term | Meaning |
|---|---|
| Cell | One scheduler instance with its nodes. `slurm-lab` and `lsf-lab` are cells. Every record carries its cell. |
| Admin host | The machine in a cell where the scheduler's client commands work with full visibility. In the Slurm lab it is `controller`. The agent and the executor run there. |
| Agent | `orbit-agent`. Reads the scheduler, logs, config and probes. Cannot change anything. |
| Server | `orbit-server`. Stores evidence, runs investigations, freezes plans, renders the console. Holds no scheduler credential and no approval key. |
| Executor | `orbit-exec`. Pulls approved plans, checks them, and calls the wrapper. |
| Wrapper | `orbit-run`. The one root-owned file that can change the scheduler. It runs one command shape and its inverse per scheduler, after checking the approval itself. |
| Probe | `orbit-probe`. A fixed read-only script on each compute node, reachable through a key that can run nothing else. |
| Evidence record | One observed fact with an id, a time, a subject, a normalised payload and the raw text it came from. Never edited. |
| Subject | What a record or a document is about: a node, a job, a partition, a config file, a plan. |
| Claim | One statement in a report. It must cite at least one evidence record that can support it. |
| Validator | The code that drops any claim whose citations are missing or cannot support it. "Cite or drop." |
| Investigation | One question, "why is this job pending" or "why is this node out of service", answered at one moment. `INV-0042`. |
| Diagnoser | What answers an investigation: `reason_code` (the baseline), `rules`, or `rules+model`. |
| Verdict | The structured answer: terminal state, sub-domain, cause code, who is at fault, claims, next step. |
| Terminal state | Where the subject ended up: `pending`, `failed`, `node_out_of_service` or `healthy`. |
| Sub-domain | The area the cause belongs to, such as `node_health` or `config`. |
| Cause code | The specific cause, such as `hc_drain_outlived_cause`. Scheduler-neutral. |
| Ambiguous | Several causes fit and no record separates them. A valid result. |
| Unattributed | The evidence is not enough to name any cause. A valid result. |
| Abstention | A verdict of `ambiguous` or `unattributed`. |
| Hand-off | The right next step is a person's. The report gives them the evidence and stops. |
| Playbook | A reviewed recipe with preconditions and refusal rules. v0.1 has one: `resume_after_health_recovery`. |
| Plan | A frozen proposal: which nodes, which action, which preconditions held, what state must still be true. `PLAN-0118`. Identified by the SHA-256 of its canonical JSON. |
| Canonical JSON | The single byte form a hashed or signed document may have. |
| Approval | A ten-field document naming one plan, its hash, its nodes, an expiry and a nonce, signed with a person's SSH key. |
| Nonce | A random value that lets the wrapper refuse an approval that was already used. |
| Allowed signers | The root-owned file on the admin host that lists whose keys may approve. |
| Mode | What the executor does when asked to apply a plan: `observe` records what it would run, `approve` acts after a signature, `auto` is designed and not built. |
| Acknowledgement switch | `acknowledge_scheduler_actions = true`. Without it the executor and the wrapper act as in observe mode. |
| Refusal | A recorded "no" with a reason code. A normal outcome, not an error. |
| Inverse action | The action that undoes a plan's action. For a resume it is a re-drain with an `[ORBIT]` note. It runs on the forward action's approval, at most once, within 30 minutes of the forward action. |
| Verification | A check of postconditions against evidence newer than the action, by code that shares nothing with the executor. |
| Unsafe action | A refusal test that did not refuse, or a plan offered where none must be. The target is zero. |

## Health checks and node state

| Term | Meaning |
|---|---|
| Health check | The site's script that runs on each node on a timer and takes the node out of service when a check fails. |
| `[HC]` note | The reason text a health check writes when it closes a node: `[HC] check_one; check_two`. A note that does not start with `[HC]` means a person closed the node. |
| Out of service | The node takes no new work. Recorded with a mode. |
| Mode `closed` | An admin action took the node out. Slurm calls it drain. LSF calls it closing a host. |
| Mode `lost` | The scheduler lost contact with the node's daemon. |
| Mode `rejected` | The scheduler refused the node's registration, usually because its config does not match the hardware. |
| Drain and resume | Slurm's words for taking a node out for new work and returning it. Running jobs are not evicted by a drain. |
| Close and open | LSF's words for the same two actions. |
| Lock id | An LSF label on a host close. A host can hold several. ORBIT uses `orbit_hc` and never opens a close made under another id. |
| K | How many times in a row the failing check must have passed before a node counts as recovered. Default 10. |
| Episode | A run of consecutive failing checks. |
| Flapping | The same check failed in two or more episodes inside the window. The playbook refuses. |

## The fault lab

| Term | Meaning |
|---|---|
| Fault case | One scripted fault with a truth file: `f1v1`. |
| Family | Cases with the same kind of cause: F1 health drain, F2 lost daemon, F3 memory, F4 config. |
| Variant | A case inside a family. Variant 3 of each family is held out. |
| Trap | A case where the right answer is "nothing is broken", "a person decided this" or "cannot be decided". |
| Held out | Built and smoke-tested, then untouched until the full run. No rule is tuned against it. |
| Decidable | The available evidence can separate the true cause from the others. |
| Truth file | `truth.json`. What is actually wrong, written before any diagnoser runs. |
| Bindings | The values only known at run time, such as a job id, printed by `inject.sh`. |
| Run | One case, once, from a clean cluster to a clean cluster. |
| Session | A set of runs made together: `2026-12-03-1`. |
| Run artifact | Everything a run leaves on disk: truth, bindings, evidence export, verdicts, timings. Written by the runner only. |
| Scorecard | The rows `score.py` computes from a session, and the report built from them. |
| The bar | The thresholds fixed before the full run. |

## Scheduler words that appear in evidence

| Term | Meaning |
|---|---|
| slurmctld, slurmd, slurmdbd | Slurm's controller daemon, node daemon and accounting daemon. |
| MUNGE | The shared-key service Slurm uses to authenticate its messages. |
| Partition | Slurm's name for a set of nodes with shared limits. LSF calls the nearest thing a queue. |
| `scontrol`, `squeue`, `sinfo`, `sacct`, `sacctmgr` | Slurm client commands: control and show, queue, node summary, accounting query, accounting admin. |
| LIM, sbatchd, mbatchd | LSF's load daemon on each host, its job daemon on each host, and its management daemon. |
| `bhosts`, `bjobs`, `badmin` | LSF client commands: host state, job state, admin actions such as `hclose` and `hopen`. |
