# CASE_ID, done by hand

Fill this in before writing any script. It is the record of how a person finds this fault,
which decides what a collector must gather and what a rule must read.

- Date:
- Scheduler and version:
- Who ran it:

## 1. Injection

The exact commands, on which host, as which user. How long until the scheduler showed
something.

## 2. What the scheduler showed

Paste the exact state and reason strings: `sinfo -R`, `scontrol show node`, `squeue`.

## 3. Finding the cause

Every command it took, in order, and what each one showed. Include the ones that ruled
something out.

## 4. Removing the cause

The commands, and what stayed behind afterwards.

## 5. Back to clean

The commands, and how you checked the cluster was clean.

## 6. Surprises

Anything that differs from `docs/FAULT_LAB.md` or from the scheduler-facts skill. Record it
there too.
