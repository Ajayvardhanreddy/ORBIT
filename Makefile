# ORBIT make targets. Run `make help` for the list.
#
# The first group runs on a laptop with no cloud access.
# The lab group creates, starts, stops or destroys AWS resources. Those cost money or lose
# state, so each one is confirmed by a person: terraform asks before it applies, and nothing
# here passes -auto-approve.

SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV        ?= .venv
PYTHON      ?= python3
BIN         := $(VENV)/bin
FARM_TF     := farm/infra/terraform
SERVER_TF   := deploy/aws
PROJECT_TAG ?= slurm-eda-lab
SSH_KEY     ?= $(HOME)/.ssh/slurm-lab
LOCAL_PORT  ?= 8080
KNOWN_HOSTS ?= $(HOME)/.local/state/orbit/farm_known_hosts
# $(call lab_ssh,NAME) checks a lab host's key under its name, not its address. Addresses change
# on every lab-start, so a key kept by address would be trusted afresh after each restart.
# The first contact records the key under the name. After a host is rebuilt, forget its old
# key once: ssh-keygen -R NAME -f $(KNOWN_HOSTS)
lab_ssh      = ssh -i $(SSH_KEY) -o UserKnownHostsFile=$(KNOWN_HOSTS) -o HostKeyAlias=$(1) -o StrictHostKeyChecking=accept-new
COMMIT      ?= $(shell git rev-parse --short=12 HEAD)
# deploy/aws joins the farm's subnet with its own security group. Its inputs are read from
# the farm's outputs each time.
SERVER_VARS  = -var vpc_id=$$(terraform -chdir=$(FARM_TF) output -raw vpc_id) \
               -var subnet_id=$$(terraform -chdir=$(FARM_TF) output -raw subnet_id) \
               -var key_name=$$(terraform -chdir=$(FARM_TF) output -raw key_name) \
               -var allowed_ssh_cidr=$$(terraform -chdir=$(FARM_TF) output -raw allowed_ssh_cidr)

.PHONY: help setup check lint fmt test text shell diagrams doctor examples \
        farm-plan farm-up farm-secrets farm-down server-plan server-up server-down \
        lab-status lab-start lab-stop lab-refresh tunnel server-deploy server-token agent-deploy

help: ## List the targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ---------------------------------------------------------------- laptop only

setup: ## Create .venv and install the package with the dev and server extras
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -e ".[dev,server]"
	@echo "Done. Next: make check, then $(BIN)/orbit doctor"

check: lint text shell test ## Everything CI runs. Run it before every commit.

lint: ## ruff check and format check
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

fmt: ## Format the code and apply safe lint fixes
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

test: ## Unit tests. No cluster, no network. Extra pytest options: make test ARGS="-k hooks"
	$(BIN)/pytest $(ARGS)

text: ## House style and secret check on every text file
	$(BIN)/python scripts/check_text.py
	$(BIN)/python scripts/refresh_examples.py --check

shell: ## shellcheck on the lab scripts, and on the copied farm scripts at error level
	@if command -v shellcheck >/dev/null 2>&1; then \
	  shellcheck --external-sources lab/faults/lib.sh lab/faults/*/*.sh && \
	  shellcheck --severity=error farm/scripts/*.sh && \
	  for f in farm/jobs/*.sbatch; do bash -n "$$f" || exit 1; done && \
	  echo "shell checks passed"; \
	else \
	  echo "shellcheck is not installed, skipping the shell checks (CI runs them)"; \
	fi

diagrams: ## Render docs/diagrams from the Mermaid blocks. Needs mmdc. Check only: make diagrams ARGS=--check
	$(BIN)/python scripts/render_diagrams.py $(ARGS)

doctor: ## Check this machine: Python, ssh-keygen, an approval signature round trip, lab tools
	$(BIN)/orbit doctor

examples: ## Rewrite examples/approval.f1v1.json after changing examples/plan.f1v1.json
	$(BIN)/python scripts/refresh_examples.py

# ---------------------------------------------------------------- the lab (costs money)

farm-plan: ## Show what Terraform would change on the farm
	terraform -chdir=$(FARM_TF) plan

farm-up: ## Build or update the farm, then relay its secrets. Terraform shows the plan and asks.
	terraform -chdir=$(FARM_TF) apply
	SSH_KEY=$(SSH_KEY) farm/scripts/distribute-secrets.sh

farm-secrets: ## Copy the MUNGE key and probe key to the compute nodes again. Changes no cloud resource.
	SSH_KEY=$(SSH_KEY) farm/scripts/distribute-secrets.sh

farm-down: ## Destroy the farm. Terraform asks.
	terraform -chdir=$(FARM_TF) destroy

server-plan: ## Show what Terraform would change on the server host. Needs the farm up.
	terraform -chdir=$(SERVER_TF) plan $(SERVER_VARS)

server-up: ## Build or update the server host. Needs the farm up. Terraform asks.
	terraform -chdir=$(SERVER_TF) apply $(SERVER_VARS)

server-down: ## Destroy the server host and its evidence database. Terraform asks.
	terraform -chdir=$(SERVER_TF) destroy $(SERVER_VARS)

lab-status: ## List every lab instance with its state and addresses
	aws ec2 describe-instances \
	  --filters "Name=tag:Project,Values=$(PROJECT_TAG)" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
	  --query "Reservations[].Instances[].[Tags[?Key=='Name']|[0].Value,State.Name,InstanceType,PrivateIpAddress,PublicIpAddress]" \
	  --output table

lab-stop: ## Stop every running lab instance. Disks stay, compute and address charges stop.
	@ids=$$(aws ec2 describe-instances \
	  --filters "Name=tag:Project,Values=$(PROJECT_TAG)" "Name=instance-state-name,Values=running" \
	  --query "Reservations[].Instances[].InstanceId" --output text); \
	if [ -n "$$ids" ]; then aws ec2 stop-instances --instance-ids $$ids --output table; \
	else echo "No lab instance is running."; fi

lab-start: ## Start every stopped lab instance. Public addresses change, so run make lab-refresh afterwards.
	@ids=$$(aws ec2 describe-instances \
	  --filters "Name=tag:Project,Values=$(PROJECT_TAG)" "Name=instance-state-name,Values=stopped" \
	  --query "Reservations[].Instances[].InstanceId" --output text); \
	if [ -n "$$ids" ]; then aws ec2 start-instances --instance-ids $$ids --output table; \
	else echo "No lab instance is stopped."; fi

lab-refresh: ## After lab-start: read the new public addresses into both Terraform states. Terraform asks twice.
	terraform -chdir=$(FARM_TF) apply -refresh-only
	terraform -chdir=$(SERVER_TF) apply -refresh-only $(SERVER_VARS)

tunnel: ## Forward localhost:8080 to orbit-server over SSH. Leave it running in its own terminal.
	$(call lab_ssh,orbit-01) -N -L $(LOCAL_PORT):127.0.0.1:8080 ubuntu@"$$(terraform -chdir=$(SERVER_TF) output -raw public_ip)"

# The two deploys ship `git archive HEAD`: committed files only, so nothing untracked (state,
# tokens, env files) can travel with them. Each unpacks into a new temporary folder on the
# host, and the script there takes it from that folder.
server-deploy: ## Copy HEAD to orbit-01 and (re)start orbit-server in Docker.
	@git diff --quiet HEAD || echo "server-deploy: uncommitted changes are not shipped, only HEAD"
	git archive --format=tar HEAD | $(call lab_ssh,orbit-01) ubuntu@"$$(terraform -chdir=$(SERVER_TF) output -raw public_ip)" \
	  'd=$$(sudo mktemp -d /opt/orbit-src.XXXXXX) && sudo tar -x -C "$$d" && sudo bash "$$d/deploy/compose/deploy-on-host.sh" "$$d"'

server-token: ## Add one token hash entry, read on standard input, to orbit-01 and restart the server.
	$(call lab_ssh,orbit-01) ubuntu@"$$(terraform -chdir=$(SERVER_TF) output -raw public_ip)" 'sudo bash /opt/orbit-src/deploy/compose/add-token.sh'

agent-deploy: ## Copy HEAD to the controller and (re)install orbit-agent as the user orbit.
	@git diff --quiet HEAD || echo "agent-deploy: uncommitted changes are not shipped, only HEAD"
	@[[ "$(COMMIT)" =~ ^[0-9a-f]{4,40}$$ ]] || { echo "agent-deploy: COMMIT must be a git hash, got '$(COMMIT)'"; exit 1; }
	git archive --format=tar HEAD | $(call lab_ssh,slurm-controller) ubuntu@"$$(terraform -chdir=$(FARM_TF) output -raw controller_public_ip)" \
	  "d=\$$(sudo mktemp -d /opt/orbit-src.XXXXXX) && sudo tar -x -C \"\$$d\" && sudo bash \"\$$d/deploy/site/install-agent.sh\" '$(COMMIT)'"
