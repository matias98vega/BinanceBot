#!/usr/bin/env bash
# Operator install of the always-on Claude Code agent (run with sudo):
#   sudo bash ops/install_claude_agent.sh              user, workspace and unit
#   sudo bash ops/install_claude_agent.sh --enable     after logging in to Claude
#   sudo bash ops/install_claude_agent.sh --uninstall  stop and remove the unit
# See docs/CLAUDE_AGENT.md. It never reads or prints credentials.
set -Eeuo pipefail

if (( EUID != 0 )); then
  printf 'Run with sudo: sudo bash ops/install_claude_agent.sh\n' >&2
  exit 1
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AGENT_USER=binancebot-agent
AGENT_HOME="/home/${AGENT_USER}"
UNIT=binancebot-agent.service
UNIT_PATH="/etc/systemd/system/${UNIT}"

die() { printf '[AGENT] %s\n' "$*" >&2; exit 1; }

# The agent must be unable to reach the exchange keys or root.
check_isolation() {
  local path
  for path in /etc/binancebot/runtime.env /home/binancebot/BinanceBot/.env; do
    if runuser -u "$AGENT_USER" -- test -r "$path"; then
      die "BLOCKED ${AGENT_USER} can read ${path}; fix its permissions first"
    fi
  done
  if id -nG "$AGENT_USER" | tr ' ' '\n' | grep -Eqx 'sudo|admin|root|binancebot|docker|lxd|adm'; then
    die "BLOCKED ${AGENT_USER} belongs to a privileged group"
  fi
  if runuser -u "$AGENT_USER" -- sudo -n true 2>/dev/null; then
    die "BLOCKED ${AGENT_USER} can use sudo"
  fi
}

case "${1:-}" in
  --uninstall)
    systemctl disable --now "$UNIT" 2>/dev/null || true
    rm -f -- "$UNIT_PATH" /var/lib/binancebot-auto-deploy/agent-paused
    systemctl daemon-reload
    printf '[AGENT] removed; user %s and its home were kept\n' "$AGENT_USER"
    exit 0 ;;
  --enable)
    id "$AGENT_USER" >/dev/null 2>&1 || die "run the install step first"
    [[ -x "${AGENT_HOME}/.local/bin/claude" ]] || die "Claude Code is not installed for ${AGENT_USER}"
    [[ -f "$UNIT_PATH" ]] || die "run the install step first"
    check_isolation
    systemctl reset-failed "$UNIT" 2>/dev/null || true
    systemctl enable --now "$UNIT"
    sleep 10
    systemctl --no-pager --lines=5 status "$UNIT" || true
    exit 0 ;;
  '') ;;
  *) die "unknown option $1" ;;
esac

id "$AGENT_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$AGENT_USER"
chmod 0750 "$AGENT_HOME"
check_isolation

install -d -m 0750 -o "$AGENT_USER" -g "$AGENT_USER" "${AGENT_HOME}/workspace"
# Written as the agent user: its home may hold links that root must not follow.
runuser -u "$AGENT_USER" -- tee "${AGENT_HOME}/workspace/CLAUDE.md" >/dev/null <<'NOTES'
# Agente de diagnóstico de BinanceBot

Sos un agente de solo lectura en el VPS de producción. Respondé en español.

- Código desplegado: `/opt/binancebot/current` (leé primero su `AGENTS.md`).
- Históricos: `/home/binancebot/BinanceBot/data/history` (solo lectura).
- Logs: `journalctl -u binancebot.service`, `-u binancebot-guardian.service`,
  `-u binancebot-auto-deploy.service`.
- No tenés acceso a credenciales, `state.json`, `sudo` ni a los servicios, y no
  debés buscar cómo obtenerlo.
- El VPS tiene ~1 GB de RAM compartido con el bot: leé los históricos por
  partes, sin cargarlos enteros ni correr la suite de tests.
- El servicio se detiene durante cada deploy y vuelve al terminar.
- Los cambios de código van por PR, desde otra sesión.
NOTES

install -m 0644 -o root -g root "${ROOT_DIR}/deploy/systemd/${UNIT}" "$UNIT_PATH"
systemctl daemon-reload
if systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then
  systemctl restart "$UNIT"
fi
printf '[AGENT] installed; next steps in docs/CLAUDE_AGENT.md\n'
