#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PORT="${FLASK_PORT:-5000}"
PYTHON="$APP_DIR/.venv/bin/python"
UNIT_DIR="$HOME/.config/systemd/user"

for file in app.py requirements.txt nombro_admin.py nombro_backup.py \
  nombro_price_archive.py verification_prix_hebdomadaire.py catalogue.json; do
  [[ -f "$APP_DIR/$file" ]] || { echo "Fichier manquant : $APP_DIR/$file" >&2; exit 1; }
done
command -v systemctl >/dev/null 2>&1 || { echo "systemd --user est requis sur cette version du serveur." >&2; exit 1; }

systemctl --user stop nombro-server.service 2>/dev/null || true
restart_server_on_exit() { systemctl --user start nombro-server.service 2>/dev/null || true; }
trap restart_server_on_exit EXIT

mkdir -p "$APP_DIR/instance" "$UNIT_DIR"
if [[ ! -x "$PYTHON" ]]; then
  echo "Création de l’environnement Python…"
  if ! python3 -m venv "$APP_DIR/.venv"; then
    echo "Installe d’abord Python venv : sudo apt install python3-venv" >&2
    exit 1
  fi
fi

echo "Installation des dépendances…"
"$PYTHON" -m pip install -r "$APP_DIR/requirements.txt"

DB="$APP_DIR/instance/plusvalue.sqlite3"
FRESH_INSTALL=0
if [[ -f "$DB" ]]; then
  echo "Sauvegarde complète avant migration de la base existante…"
  "$PYTHON" "$APP_DIR/nombro_backup.py" backup
else
  FRESH_INSTALL=1
  echo "Nouvelle base : les anciennes données ne sont pas présentes dans cette installation."
fi

echo "Initialisation et migration de la base…"
(cd "$APP_DIR" && "$PYTHON" -c 'import app')
echo "Vérification du compte administrateur…"
(cd "$APP_DIR" && "$PYTHON" nombro_admin.py ensure-admin)
mkdir -p "$APP_DIR/instance/backups"

unit_escape() {
  printf '%s' "$1" | sed -e 's/%/%%/g' -e 's/\\/\\\\/g' -e 's/ /\\x20/g' -e 's/\t/\\x09/g'
}

APP_ESC="$(unit_escape "$APP_DIR")"
PYTHON_ESC="$(unit_escape "$PYTHON")"
APP_PY_ESC="$(unit_escape "$APP_DIR/app.py")"
BACKUP_ESC="$(unit_escape "$APP_DIR/nombro_backup.py")"
ARCHIVE_ESC="$(unit_escape "$APP_DIR/nombro_price_archive.py")"
CHECK_ESC="$(unit_escape "$APP_DIR/verification_prix_hebdomadaire.py")"
PORT_ESC="$(unit_escape "$PORT")"

cat > "$UNIT_DIR/nombro-server.service" <<UNIT
[Unit]
Description=Nombro server on the local network
After=network.target

[Service]
Type=simple
WorkingDirectory=$APP_ESC
Environment=FLASK_HOST=0.0.0.0
Environment=FLASK_PORT=$PORT_ESC
ExecStart=$PYTHON_ESC $APP_PY_ESC
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT

cat > "$UNIT_DIR/nombro-backup.service" <<UNIT
[Unit]
Description=Create and verify a complete Nombro backup

[Service]
Type=oneshot
WorkingDirectory=$APP_ESC
ExecStart=$PYTHON_ESC $BACKUP_ESC backup
UNIT
cat > "$UNIT_DIR/nombro-backup.timer" <<'UNIT'
[Unit]
Description=Daily complete Nombro backup at 13:00

[Timer]
OnCalendar=*-*-* 13:00:00
Persistent=true
Unit=nombro-backup.service

[Install]
WantedBy=timers.target
UNIT

cat > "$UNIT_DIR/nombro-price-archive.service" <<UNIT
[Unit]
Description=Capture Nombro prices before and after daily processing

[Service]
Type=oneshot
WorkingDirectory=$APP_ESC
ExecStart=$PYTHON_ESC $ARCHIVE_ESC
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

cat > "$UNIT_DIR/nombro-price-check.service" <<UNIT
[Unit]
Description=Verify linked competitor prices for Nombro
After=network.target

[Service]
Type=oneshot
WorkingDirectory=$APP_ESC
ExecStart=$PYTHON_ESC $CHECK_ESC
TimeoutStartSec=30min
UNIT
cat > "$UNIT_DIR/nombro-price-check.timer" <<'UNIT'
[Unit]
Description=Weekly Nombro competitor price verification

[Timer]
OnCalendar=Mon *-*-* 13:30:00
Persistent=true
Unit=nombro-price-check.service

[Install]
WantedBy=timers.target
UNIT

if [[ "$FRESH_INSTALL" == 1 ]]; then
  echo "Création de la première sauvegarde complète…"
  "$PYTHON" "$APP_DIR/nombro_backup.py" backup
fi
systemctl --user daemon-reload
systemctl --user enable --now nombro-backup.timer nombro-price-archive.timer nombro-price-check.timer
systemctl --user enable --now nombro-server.service

if ! systemctl --user is-active --quiet nombro-server.service; then
  systemctl --user status nombro-server.service --no-pager -l || true
  exit 1
fi

LINGER_STATE="$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)"
if [[ "$LINGER_STATE" != yes ]] && command -v loginctl >/dev/null 2>&1; then
  if command -v sudo >/dev/null 2>&1; then
    if ! sudo loginctl enable-linger "$USER"; then
      echo "Attention : le service démarrera à la prochaine connexion, mais pas après une déconnexion complète." >&2
      echo "Pour l’activer au démarrage sans session ouverte : sudo loginctl enable-linger $USER" >&2
    fi
  else
    echo "Pour maintenir le service après déconnexion : sudo loginctl enable-linger $USER" >&2
  fi
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
trap - EXIT
echo
echo "Nombro est installé et démarré."
echo "Sur ce PC : http://localhost:$PORT"
[[ -z "$IP" ]] || echo "Sur un autre PC du même réseau : http://$IP:$PORT"
echo "Sauvegarde complète : chaque jour à 13 h (30 jours de rétention)."
echo "Snapshots de prix : chaque jour à 2 h (365 jours de rétention)."
echo "Vérification des prix concurrents liés : chaque lundi à 13 h 30."
echo "Comptes : inscription publique fermée; crée-les dans Administration."
echo "Pour l’e-mail, configure instance/mail.env à partir de instance/mail.env.example."
echo "Vérifier les tâches : systemctl --user list-timers --all"
