#!/usr/bin/env python3
"""Local bootstrap tools for Nombro administrators."""

import argparse
import getpass
import re
import sys
from datetime import datetime

from app import app, get_db, init_db, seed_amopi_catalogue


def valid_email(value):
    value = value.strip().lower()
    return value if len(value) <= 254 and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) else ""


def read_password():
    password = getpass.getpass("Mot de passe administrateur (8 caractères minimum) : ")
    confirmation = getpass.getpass("Confirmez le mot de passe : ")
    if len(password) < 8 or password != confirmation:
        raise ValueError("Mot de passe trop court ou confirmation différente.")
    return password


def create_first_admin(db, email, name):
    from werkzeug.security import generate_password_hash

    email = valid_email(email or input("Adresse e-mail administrateur : "))
    name = (name or input("Nom de l’administrateur : ")).strip()
    if not email or not name or len(name) > 100:
        raise ValueError("Nom ou adresse e-mail invalide.")
    password = read_password()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    cursor = db.execute(
        """INSERT INTO users (email, name, password_hash, role, is_active,
           must_change_password, created_at)
           VALUES (?, ?, ?, 'admin', 1, 0, ?)""",
        (email, name, generate_password_hash(password), now),
    )
    user_id = cursor.lastrowid
    if email.endswith("@amopi.net"):
        count = seed_amopi_catalogue(db, user_id)
        print(f"Catalogue AMOPI installé : {count} produits et leurs photos.")
    db.commit()
    print(f"Administrateur créé et activé : {email}")


def promote_existing(db, email):
    from werkzeug.security import generate_password_hash

    email = valid_email(email or input("Adresse e-mail du compte à promouvoir : "))
    if not email:
        raise ValueError("Adresse e-mail invalide.")
    row = db.execute(
        "SELECT id, email, must_change_password FROM users WHERE lower(email)=?", (email,)
    ).fetchone()
    if not row:
        raise ValueError(f"Compte introuvable : {email}")
    replacement = None
    if row["must_change_password"]:
        print("Ce compte doit encore définir son mot de passe. Définissez-en un maintenant.")
        replacement = generate_password_hash(read_password())
    if replacement:
        db.execute(
            """UPDATE users SET role='admin', is_active=1, must_change_password=0,
               setup_token_hash=NULL, setup_token_expires_at=NULL,
               password_hash=?, session_version=session_version+1 WHERE id=?""",
            (replacement, row["id"]),
        )
    else:
        db.execute(
            "UPDATE users SET role='admin', is_active=1, session_version=session_version+1 WHERE id=?",
            (row["id"],),
        )
    db.commit()
    print(f"{email} est maintenant administrateur actif.")


def main():
    parser = argparse.ArgumentParser(description="Initialiser ou gérer le compte administrateur Nombro.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    promote = subparsers.add_parser("promote", help="Promouvoir un compte existant.")
    promote.add_argument("--email")
    listing = subparsers.add_parser("list-users", help="Afficher les comptes et leur rôle.")
    bootstrap = subparsers.add_parser("create-first-admin", help="Créer le premier administrateur sur une base vide.")
    bootstrap.add_argument("--email")
    bootstrap.add_argument("--name")
    ensure = subparsers.add_parser("ensure-admin", help="S’assurer qu’un administrateur actif existe.")
    ensure.add_argument("--email", help="Adresse du compte à promouvoir si la base contient déjà des comptes.")
    ensure.add_argument("--name", help="Nom pour le premier compte administrateur.")
    args = parser.parse_args()

    with app.app_context():
        init_db()
        db = get_db()
        if args.command == "list-users":
            rows = db.execute("SELECT email, role, is_active FROM users ORDER BY email").fetchall()
            if not rows:
                print("Aucun compte.")
            for row in rows:
                role = "admin" if row["role"] == "admin" else "utilisateur"
                state = "actif" if row["is_active"] else "suspendu"
                print(f"{row['email']} — {role} — {state}")
            return 0

        try:
            if args.command == "create-first-admin":
                if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
                    raise ValueError("La base contient déjà des comptes. Utilisez ensure-admin ou promote.")
                create_first_admin(db, args.email, args.name)
                return 0

            if args.command == "promote":
                promote_existing(db, args.email)
                return 0

            active_admin = db.execute(
                "SELECT email FROM users WHERE role='admin' AND is_active=1 ORDER BY id LIMIT 1"
            ).fetchone()
            if active_admin:
                print(f"Administrateur actif déjà présent : {active_admin['email']}")
                return 0
            count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count == 0:
                create_first_admin(db, args.email, args.name)
            else:
                promote_existing(db, args.email)
            return 0
        except (ValueError, EOFError) as error:
            db.rollback()
            print(str(error), file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
