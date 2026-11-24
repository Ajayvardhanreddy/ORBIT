#!/bin/bash
# orbit-01 bootstrap, sent as EC2 user data. It holds no secret (docs/DECISIONS.md D-22).
# It installs Docker and the compose plugin and makes the folder for ORBIT's data.
# No ORBIT code runs here yet.
set -euo pipefail

log() { echo "server-bootstrap: $*"; }

log "setting hostname orbit-01"
hostnamectl set-hostname orbit-01
# Without this, cloud-init sets the hostname back from instance metadata on the next boot.
cat > /etc/cloud/cloud.cfg.d/90-farm-hostname.cfg <<'CFG_EOF'
preserve_hostname: true
CFG_EOF

log "installing Docker and the compose plugin"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q docker.io docker-compose-v2
systemctl enable --now docker

install -d -o root -g root -m 0750 /var/lib/orbit

log "done"
