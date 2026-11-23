# Research notes

What exists already, what ORBIT borrows, and what it leaves alone. Checked against public
pages on 2026-11-21 and 2026-11-22. Products change. Read the linked page again before
quoting any line from here.

## 1. Position in one sentence

ORBIT applies a pattern NVIDIA already publishes for GPU training jobs (rules first, an
evidence trail, observe by default, verify after acting) to a part of a batch farm those
public tools do not describe: jobs that never start, and drained nodes that are healthy again.

## 2. Published tools ORBIT learns from

| Tool | What it does | What ORBIT borrows | What it leaves open |
|---|---|---|---|
| NVIDIA Attribution | A rules engine that turns a failed GPU workload into one verdict with an evidence trail. The verdict is a terminal state plus a sub-domain, and includes `ambiguous` and `unattributed`. | The verdict shape. Rules first. The evidence trail. The willingness to abstain. | Jobs that never start. CPU batch farms. Licenses. |
| NVIDIA Recovery | Detect, decide, recover and verify for crashed or hung training jobs on Slurm. Observe mode is the default, and acting needs an explicit acknowledgement. Keeps an audit trail. | Observe by default. An explicit switch to act. Record the decision before acting. | Pending jobs. Node repair and drain, which its docs leave to the operator. Returning a node to service. |
| NVSentinel Slurm Drain Monitor | Maps Slurm drain reasons that start with `[HC]` to health events. Has a shadow mode. | The `[HC]` reason prefix and the `; ` delimiter between checks. | It does not undrain and does not look for a root cause. Its docs describe slurmd pods on Kubernetes. |
| NVRx Restart Agent and its fault-injection loop | A model extracts structured evidence from a log. A deterministic policy makes the decision. A closed loop injects known faults and scores the result against ground truth. | The model never decides. A deterministic result first. A deadline on the model stage. One report row per experiment. | Its faults are injected into training jobs. Scheduler and node faults for batch jobs are not covered. |

Outside NVIDIA:

- AIOpsLab (Microsoft) and ITBench (IBM) evaluate operations agents with fault injection on
  cloud services. ORBIT uses the same split of tasks: detect, localize, find the root cause,
  mitigate.
- CoreWeave's SUNK returns a drained Slurm node to service once it passes a verification
  test, when the drain reason carries a verify tag. The pattern exists in production. ORBIT
  makes it inspectable and adds a signed approval.
- Read-only Slurm MCP servers already exist. ORBIT does not build a general one. Its tools
  are functions over its own evidence store.

## 3. How an outside service talks to a scheduler

**Slurm.** `slurmrestd` is the REST daemon. It authenticates with JWT: `slurm.conf` sets
`AuthAltTypes=auth/jwt` and a key path, and `scontrol token` issues a token. The client
commands share the same data parser, which is what `--json` prints. ORBIT v0.1 uses the
client commands (see `DECISIONS.md`, D-02) and keeps slurmrestd as a later transport.

**LSF.** The older REST interface belongs to LSF Application Center. IBM has also published
a newer LSF Web Service with an OpenAPI description, first as a technical preview. ORBIT does
not assume either is present in the Community Edition and uses `bhosts`, `bjobs` and `badmin`.

**Who may change a node.** The `scontrol` manual says most of its commands need elevated
permission. On the lab, `scontrol update` must be shown to fail for the `orbit` and
`orbit-exec` users. That observation, with the error text, goes into the scheduler-facts
skill on Day 1.

## 4. Deployment shapes seen in public docs

- NVIDIA's write-up of Recovery describes its Slurm integration as a reference controller
  that can be installed with a Helm chart and reach Slurm in-cluster or over SSH, which keeps
  the recovery service independent of scheduler internals.
- The Recovery docs describe three modes, ignore, observe and act, with observe as the
  default and the acknowledgement switched off. They also say the Slurm controller does not
  repair or globally drain nodes.
- Slinky is SchedMD's operator for running Slurm itself on Kubernetes. NVIDIA has written
  about using it for large GPU training clusters. ORBIT does not go there: an EDA batch
  farm's scheduler hosts are ordinary machines, and v0.1 keeps them that way.
- k3s asks for 2 cores and 2 GB of memory for a server before any workload, so the optional
  Kubernetes step needs a larger instance than the rest of the lab.

What ORBIT takes from this: a service that sits beside the scheduler, reaches it through a
thin integration that lives near it, starts in observe mode, and can be installed with a
chart. What it adds: the action secret is a person's signature that the service never holds.

## 5. SSH signatures

`ssh-keygen -Y sign` and `-Y verify` sign and check arbitrary files with an SSH key. A
signature belongs to a namespace, and an `allowed_signers` file can limit a key to named
namespaces. ORBIT uses the namespace `orbit-approval`.

Tested on 2026-11-22 with OpenSSH 9.9p2: a good signature verifies, and a changed byte, a key
that is not listed, a wrong signer name and a wrong namespace all fail with exit code 255.
The exact commands and outputs are in the scheduler-facts skill. One trap: when the `.sig`
file already exists, signing asks whether to overwrite and exits 0 even when it writes
nothing.

## 6. References

Related tools:

- NVIDIA Attribution: https://docs.nvidia.com/attribution
- NVIDIA Recovery: https://docs.nvidia.com/recovery
- NVIDIA Recovery, write-up of the Slurm integration: https://developer.nvidia.com/blog/?p=124491
- NVSentinel Slurm Drain Monitor: https://docs.nvidia.com/nvsentinel/components/slurm-drain-monitor/
- NVRx Restart Agent: https://nvidia.github.io/nvidia-resiliency-ext/_sources/attribution/features/restart-agent.rst.txt
- NVRx fault-injection loop: https://mcpservers.org/agent-skills/nvidia/fault-injection-loop
- AIOpsLab: https://www.microsoft.com/en-us/research/publication/aiopslab-a-holistic-framework-for-evaluating-ai-agents-for-enabling-autonomous-cloud
- ITBench: https://arxiv.org/pdf/2502.05352
- CoreWeave, drain and undrain nodes: https://docs.coreweave.com/products/sunk/manage_sunk/drain-and-undrain-nodes
- Slinky: https://www.nvidia.com/en-us/software/slinky
- Slurm on Kubernetes at NVIDIA: https://developer.nvidia.com/blog/running-large-scale-gpu-workloads-on-kubernetes-with-slurm/

Schedulers:

- Slurm REST API: https://slurm.schedmd.com/rest.html
- Slurm JWT: https://slurm.schedmd.com/jwt.html
- `scontrol`: https://slurm.schedmd.com/scontrol.html
- LSF host control (open, close, comments): https://www.ibm.com/support/knowledgecenter/SSWRJV_10.1.0/lsf_admin/host_control_lsf.html
- LSF `badmin` reference (lock ids): https://www.ibm.com/docs/en/SSWRJV_10.1.0/lsf_command_ref/badmin.8.html
- LSF Community Edition: https://community.ibm.com/community/user/discussion/lsf-community-edition
- LSF Web Service preview: https://www.ibm.com/support/pages/node/7150644

Tools:

- `ssh-keygen`, including signatures and the allowed signers file: https://man.openbsd.org/ssh-keygen
- k3s requirements: https://docs.k3s.io/installation/requirements
