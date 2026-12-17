#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server for FareWatch. Run it ON THE SERVER as the default
# user (ubuntu on Oracle Cloud, root on most VPS):   sudo bash deploy/bootstrap-server.sh
#
# It installs Docker Engine + the compose plugin from Docker's own apt repository, opens ONLY the
# ports 22, 80 and 443, adds a swap file on small servers, and turns on automatic security updates.
# Safe to re-run.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo: sudo bash $0"; exit 1; fi
. /etc/os-release
if [ "${ID:-}" != "ubuntu" ]; then echo "This script expects Ubuntu (found ${ID:-unknown})."; exit 1; fi
TARGET_USER="${SUDO_USER:-$(id -un)}"

echo "==> Packages and automatic security updates"
apt-get update -y
apt-get install -y ca-certificates curl git make gnupg unattended-upgrades
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "==> Docker Engine (official apt repository, docs.docker.com/engine/install/ubuntu)"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
if [ "$TARGET_USER" != "root" ]; then usermod -aG docker "$TARGET_USER"; fi

echo "==> Firewall: allow SSH, HTTP, HTTPS only"
if [ -f /etc/iptables/rules.v4 ] && command -v netfilter-persistent >/dev/null 2>&1; then
  # Oracle Cloud Ubuntu images ship their own iptables rules that REJECT everything but SSH,
  # and they recommend against ufw. Insert 80/443 before the REJECT rule and persist.
  for p in 80 443; do
    iptables -C INPUT -p tcp --dport "$p" -m state --state NEW -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 6 -p tcp --dport "$p" -m state --state NEW -j ACCEPT
  done
  iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT 6 -p udp --dport 443 -j ACCEPT
  netfilter-persistent save
else
  apt-get install -y ufw
  ufw allow OpenSSH
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw allow 443/udp
  ufw --force enable
fi
# Docker publishes ports past ufw/iptables INPUT rules. That is fine here because docker-compose.yml binds
# every port except Caddy's 80/443 to 127.0.0.1. Keep it that way.

echo "==> Swap (only on servers with less than 6 GB of RAM)"
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if [ "$mem_kb" -lt 6000000 ] && ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo
echo "Done. Log out and back in (so '$TARGET_USER' can run docker without sudo), then continue with"
echo "step 5 of docs/DEPLOY.md."
