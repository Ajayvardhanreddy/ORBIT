# Distributed Workload Platform with Slurm

A multi-node **batch scheduling and cluster reliability platform** on AWS, with EDA-style
workloads for resource contention, parameter sweeps, dependency pipelines, and node
failure/recovery. Provisioned with Terraform, authenticated with MUNGE, isolated with cgroups.

A five-host lab: one controller and four compute nodes. It was built to operate,
deliberately break, and recover a real scheduler the way an HPC/EDA infrastructure team runs a
compute farm. Where a design choice differs from production, this README says so explicitly.

Since 2026-11-24 this folder lives inside ORBIT and is rebuilt by its Day 1 plan. One command,
`make farm-up` from the repository root, builds the cluster with no manual steps. The three-node
results further down were seen on the earlier lab and are marked as such.

**Stack:** AWS (VPC/EC2) · Terraform · Ubuntu 24.04 · SLURM 23.11 · MUNGE · cgroups v2 · Bash

> **Scaling this to a 100,000-machine fleet →** the production evolution of this design — zero-touch
> provisioning, fleet lifecycle management, federated scheduler cells, health/remediation, safe
> rollouts, multi-site/DR, and a strategy for validating control-plane behavior against a simulated 100k-node fleet —
> is written up in **[`docs/PRODUCTION_SCALE_ARCHITECTURE.md`](docs/PRODUCTION_SCALE_ARCHITECTURE.md)**.

---

## Table of contents
- [What it does](#what-it-does)
- [Architecture](#architecture)
- [How a job is scheduled](#how-a-job-is-scheduled)
- [Reliability: health-check drain & recovery](#reliability-health-check-drain--recovery)
- [What I built & tested](#what-i-built--tested)
- [Notable engineering: debugging "PENDING (InvalidAccount)"](#notable-engineering-debugging-pending-invalidaccount)
- [Repository layout](#repository-layout)
- [Quickstart](#quickstart)
- [Operations](#operations)
- [Security & cost model](#security--cost-model)
- [Lab vs production](#lab-vs-production)

---

## What it does

- **Infrastructure as code**: one `terraform apply` builds the VPC, subnet, internet gateway,
  route table, a least-open security group, an SSH key pair, and five EC2 instances. Cloud-init
  then installs and configures MUNGE, Slurm, accounting and log forwarding on each host.
- **No secret at boot**: user data carries only hostnames, addresses and repository files. The
  controller makes the MUNGE key itself, and `scripts/distribute-secrets.sh` copies it to the
  compute nodes over SSH. See ORBIT's `docs/DECISIONS.md`, D-22.
- **Cluster authentication** — MUNGE gives every node a shared secret so SLURM RPCs are mutually
  trusted without a central auth server.
- **Batch scheduling**: CPU and memory aware placement via `select/cons_tres`, with an `eda`
  partition (compute-01 and 02, the default) and a `himem` partition (compute-03 and 04).
- **Accounting**: slurmdbd with MariaDB on the controller, so `sacct` works. The database user
  is authenticated by `unix_socket`, so no database password exists.
- **Resource isolation** — cgroups enforce each job's CPU/memory allocation at the kernel level.
- **EDA-style workloads** — parameter sweeps (job arrays), multi-stage pipelines (job dependencies),
  and resource-contention scenarios that mirror simulation regressions and synth→timing→verify flows.
- **Node lifecycle & reliability** — manual drain/resume, daemon-failure detection and recovery, and
  an automated health check that drains a bad node so the scheduler routes around it.

---

## Architecture

The **Slurm control plane** is `slurmctld` on the controller. The laptop is only the
operator/provisioning plane (Terraform + CLI + SSH) — it is not part of the running cluster.

```mermaid
flowchart TB
    subgraph LAP["Laptop · operator / provisioning plane"]
      TF["Terraform"]
      CLI["AWS CLI · SSH"]
    end

    subgraph AWS["AWS · us-east-1"]
      subgraph VPC["VPC 10.20.0.0/16"]
        IGW["Internet Gateway"]
        subgraph SUB["Public subnet 10.20.1.0/24"]
          CTL["controller · 10.20.1.10<br/>slurmctld + slurmdbd + MariaDB + MUNGE<br/>CONTROL PLANE: scheduler & cluster state"]
          N1["compute-01 to 04 · 10.20.1.11 to .14<br/>slurmd + MUNGE + cgroups + health check"]
        end
      end
    end

    TF -->|"provision"| VPC
    CLI -->|"SSH :22, my IP /32 only"| CTL
    CTL <-->|"MUNGE-auth RPC + heartbeat"| N1
    N1 -->|"rsyslog :514"| CTL
    SUB --- IGW
```

| Component | Role |
|---|---|
| **controller** (`slurmctld`) | The control plane. Owns all cluster state — node states, the job queue, allocations. Makes every scheduling decision. Runs as unprivileged `slurm`. |
| **compute nodes** (`slurmd`) | The workers. Register resources, launch job steps (via a per-step `slurmstepd`), enforce cgroup limits, heartbeat state back. Run as `root`. |
| **MUNGE** | Shared-key credential service. A credential minted on one node is verifiable on any other — this authenticates every SLURM RPC. |
| **cgroups v2** | Kernel-level enforcement of each job's CPU/memory allocation (the difference between *scheduling* and *isolation*). |
| **Terraform** | Declarative provisioning of all AWS infrastructure; reproducible and destroyable. |

---

## How a job is scheduled

```mermaid
sequenceDiagram
    actor U as Engineer
    participant CTL as slurmctld (controller)
    participant D as slurmd (compute)
    participant SD as slurmstepd (per step)
    U->>CTL: sbatch job.sh  (+ MUNGE credential)
    Note over CTL: check requested vs available resources<br/>run now — or queue as PENDING
    CTL->>D: launch step (MUNGE-authenticated RPC)
    D->>SD: fork slurmstepd
    Note over SD: join cgroup (enforce CPU/mem)<br/>setuid root → submitting user
    SD->>SD: execute task
    SD-->>U: stdout → output file
    D-->>CTL: node state / heartbeat
```

`slurmd` is a lightweight, always-up daemon; it forks a **separate `slurmstepd` per job step** that
owns the cgroup, drops privileges, wires I/O, and reaps the task — giving per-step isolation,
accounting, and signal handling and reducing cross-job interference (jobs still share the node's
kernel, disk, network, and hardware).

---

## Reliability: health-check drain & recovery

Each node runs the check **locally** on a timer and drains itself when unhealthy — the controller
doesn't synchronously poll every machine, which keeps this pattern viable as the fleet grows (though
`slurmctld` itself remains the control-plane component you'd scale most carefully).

```mermaid
flowchart LR
    A["slurmd runs HealthCheckProgram<br/>every 30s — on the node itself"] -->|exit 0| B["healthy · stays idle"]
    A -->|"fault detected"| C["scontrol update State=DRAIN<br/>reason = [HC] check name"]
    C --> D["scheduler places<br/>NO new work here<br/>(running jobs not evicted)"]
    D --> E["operator repairs & verifies"]
    E --> F["manual RESUME<br/>(deliberately NOT automatic)"]
    F --> B
```

**DRAIN ≠ repair.** Draining stops *new* placement; it does **not** evict already-running jobs.
Whether those jobs survive depends on *why* you drained: planned maintenance → they usually finish;
a real fault (dead DIMM, GPU fell off the bus, bad scratch disk) → they may still fail, because the
scheduler state doesn't heal the hardware. Draining buys control over *scheduling*, not a guarantee
about running work.

**Why recovery is manual:** auto-resuming on the first healthy check invites *flapping* — an
intermittently-bad node would drain → pass one check → resume → fail again. Draining is cheap to
automate; **returning a node to service is a trust decision** gated (in production) behind N
consecutive healthy checks, remediation, and sometimes human approval.

---

## What I built & tested

Every scenario below was first run on the earlier three-node cluster. On 2026-12-22 they were
re-run on the four-node lab (Slurm 23.11.4) and the table now says what that lab showed.

| Capability | Trigger | Observed result |
|---|---|---|
| Multi-node execution | `srun -N2 -n2 hostname` | task ran on **both** compute nodes |
| **Scheduling vs enforcement** | `srun --cpus-per-task=1 … nproc` | task sees **1** CPU (its *allocation*), not 2 (the *hardware*) — cgroup/affinity enforced |
| Resource contention | 3× `--exclusive` on 2 nodes | 2 `RUNNING`, 1 `PENDING (Resources)`; queued job **auto-starts** when a node frees |
| Job arrays (throughput control) | `--array=0-19%2` | 20 tasks throttled to 2 concurrent (`JobArrayTaskLimit`) — **bounded concurrency, analogous to** (not the same mechanism as) a real license scheduler |
| Dependency pipeline | `--dependency=afterok:` chain | synth → timing → verify run **strictly in order** even with idle nodes |
| Failure propagation | synth `exit 1` | the job that depends on it shows `DependencyNeverSatisfied`; the one after that shows only `Dependency`. Both stay pending until someone cancels them; the pipeline halts (don't verify a failed synth) |
| Planned maintenance | `scontrol … State=DRAIN / RESUME` | node shows `draining` (`MIXED+DRAIN`) while its job runs, then `drained`; new work avoids the node; running jobs are **not evicted** by the drain (a real fault could still fail them) |
| Node failure | `systemctl stop slurmd` | `idle*` after 18 s, then `DOWN+NOT_RESPONDING` with reason `Not responding` at 29 s (`SlurmdTimeout=30`); **auto-recovers** about 1 s after restart (`ReturnToService=2`) |
| Automated remediation | health check + injected fault | node **self-drains in ~30s**; controlled manual recovery |

---

## Notable engineering: debugging "PENDING (InvalidAccount)"

Batch jobs sat `PENDING` with reason `InvalidAccount` while nodes were `idle` — with account
enforcement *off* and no accounting database. Instead of guessing, I diagnosed by evidence:

1. `scontrol show config` → `AccountingStorageEnforce=none`, so enforcement wasn't the cause.
2. `journalctl -u slurmctld` → `_refresh_assoc_mgr_qos_list: no new list …` + `sched: JobId=N has invalid account`.
3. Reading the logs across submissions revealed the real behavior: on this distro build (no
   `slurmdbd`) the **main scheduler skips** jobs whose account can't be validated, but the
   **backfill scheduler places them ~10–30s later** — jobs were never stuck; my checks were just
   faster than the backfill cycle. Interactive `srun`/`salloc` were unaffected.
4. Fix for the lab: lean on backfill and tighten it (`SchedulerParameters=bf_interval=5`); the
   "proper" fix is `slurmdbd` with real accounts. (Also learned that `AccountingStorageEnforce=none`
   is an **invalid value** — the parser rejects the literal `none` and refuses to start `slurmctld`;
   the correct form is to simply omit the line, since no-enforcement is the default.)

Takeaway: *"pending jobs with idle nodes"* is a classic ops ticket — root-caused here to the
main-vs-backfill scheduler split and an empty association manager, using logs rather than trial-and-error.

---

## Repository layout

```
.
├── .github/workflows/ci.yml   # fmt -check, validate, shellcheck, bash -n (no AWS needed)
├── infra/terraform/           # IaC: VPC, subnet, IGW, route table, SG, key pair, 3× EC2
│   ├── versions.tf            #   providers + pinning
│   ├── variables.tf           #   inputs; allowed_ssh_cidr enforced to a /32 via validation{}
│   ├── main.tf                #   all AWS resources + cloud-init (hostname + /etc/hosts)
│   ├── outputs.tf             #   public IPs + ready-to-paste SSH commands
│   └── terraform.tfvars.example
├── config/
│   ├── slurm.conf             # cluster identity, cons_tres, cgroups, partition, health check
│   └── cgroup.conf            # ConstrainCores / ConstrainRAMSpace
├── jobs/                      # EDA-style workloads
│   ├── hello.sbatch  exclusive.sbatch  sweep.sbatch   (basics, contention, array sweep)
│   └── synth.sbatch  timing.sbatch  verify.sbatch  synth_fail.sbatch   (dependency pipeline)
├── scripts/
│   ├── slurm-healthcheck.sh   # per-node self-check → auto-drain
│   └── update-ssh-ip.sh       # re-point the SSH security-group rule at your current IP (plan → confirm)
├── docs/
│   └── PRODUCTION_SCALE_ARCHITECTURE.md   # scaling design: 3 nodes → 100k-machine platform
└── README.md
```

---

## Quickstart

**Prerequisites:** an AWS account + CLI credentials, Terraform ≥ 1.7, and an SSH key
(`ssh-keygen -t ed25519 -f ~/.ssh/slurm-lab`).

From the ORBIT repository root, after writing `infra/terraform/terraform.tfvars`:

```bash
make farm-plan   # review what Terraform would build
make farm-up     # terraform apply (it asks), then scripts/distribute-secrets.sh
```

The steps below are how the earlier lab was built by hand. They are kept as a record.

```bash
# 1. provision the infrastructure
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set allowed_ssh_cidr = "<your-ip>/32"
terraform init && terraform apply               # ~2 min; prints public IPs + SSH commands

# 2. on each node: install MUNGE, share one key, install SLURM, drop in config/*, start daemons
#    (controller: slurmctld+slurm-client · compute: slurmd+slurm-client)
#    then, from the controller:
sinfo                    # → two idle nodes in the 'eda' partition
srun -N2 -n2 hostname    # → runs on both compute nodes
```

> Cluster software (MUNGE/SLURM) is configured manually — a deliberate learning choice so every
> component is understood. The natural V2 is to automate that bootstrap (Ansible / baked image).

---

## Operations

```bash
# SSH hangs / times out (your public IP changed — moved networks / ISP re-assigned):
./scripts/update-ssh-ip.sh          # detects current IP, shows a Terraform plan, applies on confirmation

# Stop for the night (halts compute + public-IPv4 charges; keeps disks + all config):
aws ec2 stop-instances --instance-ids $(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=slurm-eda-lab" "Name=instance-state-name,Values=running" \
  --query "Reservations[].Instances[].InstanceId" --output text)

# Resume after a stop (private IPs are static, so the cluster still works; public IPs change):
aws ec2 start-instances --instance-ids $(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=slurm-eda-lab" "Name=instance-state-name,Values=stopped" \
  --query "Reservations[].Instances[].InstanceId" --output text)
cd infra/terraform && terraform apply -refresh-only && terraform output && cd ..   # refresh state → new public IPs
./scripts/update-ssh-ip.sh

# Tear it all down ($0 after):
cd infra/terraform && terraform destroy
```

---

## Security & cost model

**Security**
- SSH is restricted to a **single `/32`** (your IP) — never `0.0.0.0/0`, and that invariant is
  **enforced in code** by a Terraform `validation{}` block on `allowed_ssh_cidr`, not just a comment.
  Intra-cluster traffic is allowed only *between members of the security group*, not from any CIDR.
- IMDSv2 required (`http_tokens = "required"`); encrypted EBS.
- **Nothing sensitive is committed:** Terraform state, `terraform.tfvars` (your IP), SSH private
  keys, and `munge.key` are all git-ignored. The SSH *public* key is read from `~/.ssh` at apply
  time, never stored in the repo.
- `update-ssh-ip.sh` shows a plan and waits for confirmation — it never `-auto-approve`s an infra change.

**Cost (us-east-1, estimate from list prices)**: one `t3.small` controller, four `t3.micro`
compute nodes and five public IPv4 addresses come to about $0.09 per hour while running. Stopped,
only the disks are billed. ORBIT's `docs/BUILD_PLAN.md` section 7 has the full table. No NAT
gateway, EFS/FSx, GPU, or multi-AZ. `make farm-down` when done.

---

## Lab vs production

This cluster is deliberately minimal. A production EDA/HPC farm would add:

| Area | This lab | Production |
|---|---|---|
| Name resolution | `/etc/hosts` (3 lines) | DNS + IPAM + config management |
| Controller | single `slurmctld` | primary + backup `slurmctld`, durable state |
| Access | public IPs, SSH from my IP | private compute, bastion / SSM Session Manager |
| Accounting | `slurmdbd` + MariaDB on the controller, no enforcement | HA `slurmdbd` + database (`sacct`, fair-share, chargeback) |
| Storage | node-local disk | shared FS (NFS/Lustre/GPFS/FSx) for tools + design data |
| Nodes | 4× identical `t3.micro` in two partitions | heterogeneous CPU/high-mem/GPU partitions, at scale |
| Provisioning | Terraform + cloud-init, secrets relayed over SSH | Terraform + Ansible/baked images, autoscaling, node lifecycle automation |
| Terraform state | local file, git-ignored | remote encrypted backend (e.g. S3 + DynamoDB lock, or TF Cloud) with locking + access control |
| Observability | `sinfo`/`squeue`/logs | Prometheus/Grafana, centralized logging, health dashboards |

Being able to draw that lab→production line — and explain *why each piece exists* — is the point of
the project. See **[`docs/PRODUCTION_SCALE_ARCHITECTURE.md`](docs/PRODUCTION_SCALE_ARCHITECTURE.md)**
for the full production-scale evolution.
