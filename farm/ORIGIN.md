# Where this folder came from

`farm/` is a copy of the Slurm lab that ORBIT attaches to.

| | |
|---|---|
| Source | `github.com/Ajayvardhanreddy/distributed-workload-platform-slurm` |
| Commit | `aff321b` |
| Copied on | 2026-11-22 |
| Changes since the copy | Day 1 of `docs/BUILD_PLAN.md`, from 2026-11-24: four compute nodes, cloud-init bootstrap, accounting, the health check rewrite, log forwarding, ORBIT's users, the secrets relay. The old `.github/workflows/ci.yml` was removed. |

The original repository is not changed by this project. See `docs/DECISIONS.md`, D-05.

## What changes on Day 1

`docs/BUILD_PLAN.md`, Day 1, rebuilds the farm: a larger controller, four compute nodes, two
partitions, accounting, a one-command bootstrap, a health check that writes `[HC]` reasons
and a JSON log line, log forwarding, and the three users ORBIT needs. When that work starts,
update the last row of the table above to say so.

## Notes for whoever edits these files

- The farm's own README still describes the three-node lab with manual setup. Day 1 updates
  the sections that stop being true.
- `farm/.github/workflows/ci.yml` did not run from a subfolder. Its jobs live in the
  repository's `.github/workflows/ci.yml`, and the old file was removed on Day 1.
- `farm/.gitignore` still applies inside this folder. It keeps Terraform state, tfvars and
  keys out of version control.
- The copied files contain em dashes. They are listed in `scripts/text_allowlist.tsv` with
  the count each had when copied, so the text check accepts them and rejects any new one.
  Do not rewrite old text for style. Text you add follows the house style.
- The design doc `farm/docs/PRODUCTION_SCALE_ARCHITECTURE.md` is the background for ORBIT:
  its sections 8, 9, 14 and 17 describe the scheduler adapter, the remediation pipeline, the
  audit timeline and the "why is the queue deep" tree that ORBIT implements.
