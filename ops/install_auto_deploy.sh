#!/usr/bin/env bash
# One-time operator install (run with sudo from the worktree):
#   sudo bash ops/install_auto_deploy.sh            install or refresh
#   sudo bash ops/install_auto_deploy.sh --uninstall
# Installs a root-owned copy of ops/auto_deploy.sh and enables its timer.
set -Eeuo pipefail

if (( EUID != 0 )); then
  printf 'Run with sudo: sudo bash ops/install_auto_deploy.sh\n' >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BIN=/usr/local/sbin/binancebot-auto-deploy
UNIT_DIR=/etc/systemd/system

if [[ "${1:-}" == "--uninstall" ]]; then
  systemctl disable --now binancebot-auto-deploy.timer 2>/dev/null || true
  rm -f "${UNIT_DIR}/binancebot-auto-deploy.timer" "${UNIT_DIR}/binancebot-auto-deploy.service" "$BIN"
  systemctl daemon-reload
  printf 'binancebot-auto-deploy removed\n'
  exit 0
fi

bash -n "${SCRIPT_DIR}/auto_deploy.sh"
install -m 0755 -o root -g root "${SCRIPT_DIR}/auto_deploy.sh" "$BIN"
install -m 0644 -o root -g root "${ROOT_DIR}/deploy/systemd/binancebot-auto-deploy.service" "${UNIT_DIR}/binancebot-auto-deploy.service"
install -m 0644 -o root -g root "${ROOT_DIR}/deploy/systemd/binancebot-auto-deploy.timer" "${UNIT_DIR}/binancebot-auto-deploy.timer"
systemctl daemon-reload
systemctl enable --now binancebot-auto-deploy.timer
printf 'binancebot-auto-deploy installed\n'
systemctl list-timers binancebot-auto-deploy.timer --no-pager
