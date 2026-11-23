# Diagrams

Two kinds of file live here.

**`orbit-architecture.svg`** is drawn by hand and is the figure the README shows. The `.png`
beside it is a copy for places that do not show SVG. Edit the SVG, then export the PNG again.

**Everything else** is a PNG copy of a Mermaid block in one of the docs. The Markdown is the
source of truth, and GitHub draws those blocks by itself. The copies exist for reading the
docs offline. Do not edit them. Change the block in the doc, then run:

```
make diagrams
```

That needs the Mermaid CLI (`npm install -g @mermaid-js/mermaid-cli`). `make diagrams
ARGS=--check` renders to a temporary folder and only reports whether every block still
parses.

| File | Source | Shows |
|---|---|---|
| `orbit-architecture.svg` | this folder | The three processes, who connects to whom, and the one path that can change a scheduler |
| `architecture-01-deployment-in-the-lab.png` | `ARCHITECTURE.md`, 2.1 | Hosts, processes and connections in the lab |
| `architecture-02-inside-the-server.png` | `ARCHITECTURE.md`, 3 | The stages evidence passes through inside the server |
| `architecture-03-one-investigation.png` | `ARCHITECTURE.md`, 4 | One investigation, step by step |
| `architecture-04-one-supervised-recovery.png` | `ARCHITECTURE.md`, 5 | Plan, signed approval, the checks, the one command, verification |
| `architecture-05-plan-states.png` | `ARCHITECTURE.md`, 5.1 | The states a plan moves through |
| `architecture-06-modes.png` | `ARCHITECTURE.md`, 5.2 | Observe, approve and auto |
| `architecture-07-data-model.png` | `ARCHITECTURE.md`, 6 | Evidence and the documents derived from it |
| `architecture-08-a-pending-job.png` | `ARCHITECTURE.md`, 7.1 | How the rules reach a verdict for a pending job |
| `architecture-09-a-node-out-of-service.png` | `ARCHITECTURE.md`, 7.2 | How the rules reach a verdict for a node |
| `architecture-10-the-scorecard-pipeline.png` | `ARCHITECTURE.md`, 8 | One scorecard run |
| `build_plan-01-how-to-use-this-file.png` | `BUILD_PLAN.md`, 0 | The order of the build days |
| `fault_lab-01-family-f1-the-drain-that-outlives-its-cause.png` | `FAULT_LAB.md`, 3.1 | The gap family F1 is about |
| `fault_lab-02-family-f2-three-faults-that-look-the-same.png` | `FAULT_LAB.md`, 3.2 | What separates three faults the scheduler cannot tell apart |
