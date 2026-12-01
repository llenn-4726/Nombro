#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$APP_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then PYTHON="$(command -v python3)"; fi
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"

unit_escape() {
  printf '%s' "$1" | sed -e 's/%/%%/g' -e 's/\\/\\\\/g' -e 's/ /\\x20/g' -e 's/\t/\\x09/g'
}

APP_ESC="$(unit_escape "$APP_DIR")"
PYTHON_ESC="$(unit_escape "$PYTHON")"
SCRIPT_ESC="$(unit_escape "$APP_DIR/nombro_price_archive.py")"

cat > "$UNIT_DIR/nombro-price-archive.service" <<UNIT
[Unit]
Description=Archive Nombro prices before and after the daily processing

[Service]
Type=oneshot
WorkingDirectory=$APP_ESC
ExecStart=$PYTHON_ESC $SCRIPT_ESC
UNIT

cat > "$UNIT_DIR/nombro-price-archive.timer" <<'UNIT'
[Unit]
Description=Daily Nombro price snapshots at 02:00

[Timer]
OnCalendar=*-*-* 02:00:00
Persistent=true
Unit=nombro-price-archive.service

[Install]
WantedBy=timers.target
UNIT

systemctl --user daemon-reload
systemctl --user enable --now nombro-price-archive.timer
echo "Snapshots de prix programmés tous les jours à 02:00 (heure locale)."
echo "Vérifier : systemctl --user list-timers --all nombro-price-archive.timer"
echo "Test manuel : systemctl --user start nombro-price-archive.service"
