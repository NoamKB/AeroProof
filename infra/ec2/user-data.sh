#!/bin/bash
# First-boot setup of the AeroProof app host (Amazon Linux 2023, x86_64).
# EC2 runs this once, as root, at the first boot (cloud-init). Log: /var/log/cloud-init-output.log
# It installs Docker and Docker Compose only. The app itself is deployed later by CD over SSM.
# The SSM agent and the AWS CLI come preinstalled on Amazon Linux 2023.
set -euxo pipefail

COMPOSE_VERSION=v5.8.1
APP_DIR=/opt/aeroproof

# Docker engine from the Amazon Linux repository
dnf install -y docker

# Rotate container logs (the default json-file log grows without limit and can fill the disk)
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF

# Start Docker now and on every boot: the budget keeper stops the instance several times a day,
# and containers with "restart: unless-stopped" come back when Docker starts
systemctl enable --now docker

# Docker Compose plugin (not in the Amazon Linux repository), checked against its published SHA-256
PLUGIN_DIR=/usr/local/lib/docker/cli-plugins
BASE_URL="https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}"
mkdir -p "$PLUGIN_DIR"
cd "$PLUGIN_DIR"
curl -fsSLO "${BASE_URL}/docker-compose-linux-x86_64"
curl -fsSLO "${BASE_URL}/docker-compose-linux-x86_64.sha256"
sha256sum -c docker-compose-linux-x86_64.sha256
mv docker-compose-linux-x86_64 docker-compose
rm docker-compose-linux-x86_64.sha256
chmod +x docker-compose

# Where CD puts docker-compose.yml and .env
mkdir -p "$APP_DIR"

docker --version
docker compose version
