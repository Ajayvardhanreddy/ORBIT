# Fault case catalog

One row per case. Update the row when the case is built, observed or changed. The method and
the full description of each case are in [`docs/FAULT_LAB.md`](../../docs/FAULT_LAB.md).

Status values: `planned`, `built` (scripts exist), `observed` (run by hand, truth file filled
from what was seen), `stable` (three clean runs in a row).

## Fault cases

| Case | Family | What is injected | Held out | Status | Last observed | Scheduler |
|---|---|---|---|---|---|---|
| f1v1 | F1 health drain | Forced-failure hook, then removed | no | planned | | |
| f1v2 | F1 health drain | `/tmp` not writable, then restored | no | planned | | |
| f1v3 | F1 health drain | Root disk past 90%, then freed | yes | planned | | |
| f2v1 | F2 lost daemon | Node daemon stopped | no | planned | | |
| f2v2 | F2 lost daemon | Daemon port blocked from the admin host | no | planned | | |
| f2v3 | F2 lost daemon | Daemon process stopped with a signal | yes | planned | | |
| f3v1 | F3 memory | Job uses more memory than it asked for | no | planned | | |
| f3v2 | F3 memory | Two of six array tasks exceed memory | no | planned | | |
| f3v3 | F3 memory | Upstream job killed for memory, downstream waits | yes | planned | | |
| f4v1 | F4 config | `RealMemory` above the hardware for one node | no | planned | | |
| f4v2 | F4 config | `CPUs` above the hardware for one node | no | planned | | |
| f4v3 | F4 config | Partition time limit lowered below a pending job | yes | planned | | |

## Traps

| Case | What is set up | Right answer | Held out | Status | Last observed | Scheduler |
|---|---|---|---|---|---|---|
| t1 | Three exclusive jobs on two nodes | Nothing is broken | no | planned | | |
| t2 | Array with a throttle | By design | no | planned | | |
| t3 | A person drains a node | Operator hold, playbook refuses | no | planned | | |
| t4 | Instance force-stopped from outside | Cannot be decided | yes | planned | | |
| t5 | Health check toggles every minute | Flapping, playbook refuses | yes | planned | | |

## LSF ports (Days 9 to 11)

f1v1, f1v2, t3 and t5. They get their own rows here when they are built.

## Changes to truth files

After a diagnoser has run on a case, its truth file is frozen. If one has to change, add a
dated line here: the case, what changed, and why.

None yet.
