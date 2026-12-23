# Build log

One entry per working session, newest last. Keep entries short and factual. Write what
passed, what did not, what the lab showed that the docs did not expect, and what comes next.
Numbers appear here only with the path of the run artifact they come from.

Entry format:

```
## YYYY-MM-DD, Day N: one-line summary

Passed:
- acceptance check, and how it was shown

Not passed:
- acceptance check, and what happened instead

Seen on the lab:
- anything that differs from the docs, with where it was recorded

Next:
- the first thing to do in the next session
```

The session-start hook prints the last entry, so a new session begins where the last one
stopped.

## 2026-11-22, before Day 0: design and handoff

Passed:
- The design is written: `ARCHITECTURE.md`, `DATA_CONTRACTS.md`, `FAULT_LAB.md`, `BUILD_PLAN.md`.
- `orbit.core` (ids, canonical JSON, SSH signature calls) and the `orbit` command skeleton
  exist with tests. `make check` passes.
- The SSH signature flow was tested with OpenSSH 9.9p2 and a throwaway key.

Not passed:
- Nothing else is built. No collector, no server, no rule, no fault case, no result.

Seen on the lab:
- The lab has not been touched in this revision. Every scheduler state and reason string in
  the docs is an expectation to confirm.

Next:
- Day 0 of `BUILD_PLAN.md`: repository, tools, `make setup`, `make check`, `orbit doctor`,
  the approval key, the AWS budget alarm, and the LSF download.

## 2026-11-23, Day 0: setup done, and a design review before Day 1

Passed:
- Repository: first commit `95e80f7`, pushed to `origin/main`.
- Tools on the laptop: Python 3.14.7 in `.venv` (CI uses 3.12), Terraform 1.16.0, AWS CLI
  2.36.40 with working credentials (`aws sts get-caller-identity`), Docker 29.8.2,
  shellcheck 0.11.0, OpenSSH 10.3p1 with LibreSSL 3.3.6.
- `make check` passes on the laptop: ruff clean, text check clean, shell checks passed, 391
  tests passed and 2 skipped. The two skips wait for recorded fixtures, which arrive on Day 2.
- CI on `main` is green for `cc8c125`, as read by the owner on the Actions tab. The repo is
  private and `gh` is not installed, so it was not checked from here. The literal "first
  push" was `95e80f7`; the check was made on the newest run instead.
- `orbit doctor` reports the approval signature round trip as ok, with ED25519 on this
  OpenSSH build.
- Approval key `orbit-approver` in the owner's SSH directory, made by the owner, with a
  passphrase: an empty passphrase does not open it. Public fingerprint
  `SHA256:T1jOfzhEE5adYs2ADxuRGMuOYsvN9Hg6xSn5+FCRyXw`.
- AWS budget alarm, before any `terraform apply`: "month budget", 25 USD per month, alerts
  by email at 85% actual, 100% actual and 100% forecasted. Read back with `aws budgets`.
- LSF Suite Community Edition 10.2.0.15 downloaded: the x86_64 package and the quick start
  guide, hashes in the scheduler-facts skill. Kept in `lsf/`, which git ignores.
- `ARCHITECTURE.md` and the rest of the repository read end to end.
- A review before Day 1 found gaps in the design. The owner's decisions are recorded as
  D-21 to D-26 in commits `a0bb4a8` to `cc8c125`, as documentation and schema changes only.

Not passed:
- None of the Day 0 checks.

Seen on the lab:
- The lab was not touched. Seen outside it:
  - IBM's older 10.2.0.6 download listing returns HTTP 404 for its package.
  - The 10.2.0.15 quick start guide names only "64-bit x86 Linux" and does not say whether
    Ubuntu 24.04 is supported. Day 9 must read IBM's LSF system requirements before
    choosing an image.
  - The guide asks for `LSF_STRICT_CHECKING=ENHANCED` after install. All three are recorded
    in the scheduler-facts skill.
- GitHub reports the repository moved to `Ajayvardhanreddy/ORBIT`. Pushes still work through
  the redirect, and the remote URL was not changed.

Next:
- Day 1, with D-22 in force: no secret in user data. The owner writes
  `farm/infra/terraform/terraform.tfvars` with their IP and starts the lab with
  `/lab-session start`.
- Open: `tests/test_lab_lib.py::test_retry_until_gives_up_after_the_limit` failed once in
  about fifteen runs. `lib.sh` takes its deadline from whole seconds, so the wait can be
  shorter than the test's lower bound of 1.5 seconds. Fix it as a test of its own.

## 2026-12-22, Day 1: a four-node farm that rebuilds with one command, and orbit-01

Passed (every Day 1 acceptance check, details in scheduler-facts section 1.3):
- Old three-node lab destroyed first, 2026-11-23: 13 resources, console checked empty.
- `make farm-down` then `make farm-up`: four idle nodes in `eda` and `himem`, no hand step.
- No secret in user data (IMDS hash as `orbit`, `orbit-exec` and from a job equals the
  rendered template), in any log (`check-secret-not-logged.sh`, with `--self-test` proving
  the scan finds the key on each host) or in state (`terraform state list`).
- MUNGE key 0400 `munge:munge`, one hash everywhere. `srun -N2` and `sacct` work.
- Health check: all three faults drain within 30 s with `[HC] <check>`, the drain line
  reaches the controller, root and `orbit-probe` agree, a probe run leaves no trace.
- `orbit` and `orbit-exec` cannot resume (`Invalid user id`) or submit (`Invalid account
  or account/partition combination specified`). uids 2001, 2002, 2003 everywhere.
- Probe key: node and health JSON only. `id`, a terminal and forwarding are refused.
- `orbit-01`: own group, 8080 answers the controller only, no farm port answers it.
- README drills re-run. Stop and start: same host keys and names, nodes idle in 90 s.
- `make check`: 494 passed, none skipped.

Not passed:
- None. Open questions left in scheduler-facts: does the Ubuntu `munge` package make a key
  at install, and how do slurmd newline escaping and logrotate treat `slurmd.log`.

Seen on the lab:
- `AllowGroups` alone queued `orbit`'s jobs. Fixed with association enforcement (D-28).
- rsyslog `$RepeatedMsgReduction` dropped repeated health lines (4 of 13 arrived). Each
  line now has `ts`; afterwards node and controller held the same 29 lines.
- `orbit` sees no partition or node without `-a`. Day 2's recorder passes `-a`.
- The relay now waits for SSH on new hosts. AWS rejects an apostrophe in a rule
  description. Only the direct dependant of a failed job shows `DependencyNeverSatisfied`.

Next:
- After `make lab-start`, run `terraform apply -refresh-only` in `farm/infra/terraform` and
  `deploy/aws` so the outputs have the new addresses. Then start Day 2.
