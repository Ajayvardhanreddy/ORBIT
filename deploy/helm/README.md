# deploy/helm: a chart for the server

Not built. Day 12, and the first thing to drop if time runs short.

The chart installs `orbit-server` only:

- one Deployment with the `Recreate` strategy, because the database has one writer,
- a volume claim for `/var/lib/orbit`,
- a Service,
- a Secret for the token file and the model key,
- the model stage off by default.

Agents and executors are not in the chart. They stay systemd units on scheduler admin hosts,
because a batch farm's scheduler hosts are ordinary machines, and because the mode that lets
ORBIT act must be set where the scheduler lives, not in a cluster the server runs in.

The reason for a chart at all is in [`docs/DECISIONS.md`](../../docs/DECISIONS.md), D-07.
