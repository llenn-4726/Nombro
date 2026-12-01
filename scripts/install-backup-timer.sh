#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$APP_DIR/.venv/bin/python"
UNIT_DIR="$HOME/.config/systemd/user"
[[ -x "$PYTHON" ]] || { echo "Python Nombro introuvable : $PYTHON" >&2; exit 1; }
mkdir -p "$APP_DIR/instance" "$UNIT_DIR"

CONFIG="$APP_DIR/backup.env"
if [[ ! -f "$CONFIG" ]]; then
  read -r -p "Dossier de sauvegarde (vide = instance/backups) : " BACKUP_DIR
  REQUIRE_MOUNT=0
  if [[ -z "$BACKUP_DIR" ]]; then
    BACKUP_DIR="$APP_DIR/instance/backups"
  else
    read -r -p "Ce dossier dépend-il d'un disque/partage monté ? [o/N] : " ANSWER
    [[ "$ANSWER" =~ ^[oOyY]$ ]] && REQUIRE_MOUNT=1 || true
  fi
  mkdir -p "$BACKUP_DIR"
  printf 'NOMBRO_BACKUP_DIR="%s"\nNOMBRO_BACKUP_REQUIRE_MOUNT=%s\n' "$BACKUP_DIR" "$REQUIRE_MOUNT" > "$CONFIG"
  chmod 600 "$CONFIG"
fi

unit_escape() { printf '%s' "$1" | sed -e 's/%/%%/g' -e 's/\\/\\\\/g' -e 's/ /\\x20/g' -e 's/\t/\\x09/g'; }
APP_ESC="$(unit_escape "$APP_DIR")"
PYTHON_ESC="$(unit_escape "$PYTHON")"
SCRIPT_ESC="$(unit_escape "$APP_DIR/nombro_backup.py")"
CONFIG_ESC="$(unit_escape "$CONFIG")"

cat > "$UNIT_DIR/nombro-backup.service" <<UNIT
[Unit]
Description=Create and verify a complete Nombro backup

[Service]
Type=oneshot
WorkingDirectory=$APP_ESC
EnvironmentFile=-$CONFIG_ESC
ExecStart=$PYTHON_ESC $SCRIPT_ESC backup
UNIT

cat > "$UNIT_DIR/nombro-backup.timer" <<'UNIT'
[Unit]
Description=Daily Nombro backup at 13:00

[Timer]
OnCalendar=*-*-* 13:00:00
Persistent=true
Unit=nombro-backup.service

[Install]
WantedBy=timers.target
UNIT

systemctl --user daemon-reload
systemctl --user enable --now nombro-backup.timer
echo "Sauvegarde quotidienne à 13 h configurée."
