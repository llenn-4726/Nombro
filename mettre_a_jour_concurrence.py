#!/usr/bin/env python3
"""Met à jour les prix concurrents de Nombro en sauvegardant la base."""
import argparse, json, sqlite3
from datetime import datetime
from pathlib import Path

from app import app, create_price_snapshot, get_db, init_db

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "instance" / "plusvalue.sqlite3"
DATA_PATH = ROOT / "catalogue.json"
BACKUP_DIR = ROOT / "instance" / "backups"

def main():
    parser = argparse.ArgumentParser(description="Met à jour les prix HT Solumag, Gentag et Clemsys des 18 produits.")
    parser.add_argument("--email", required=True, help="adresse e-mail du compte Nombro cible")
    args = parser.parse_args()
    if not DB_PATH.is_file():
        raise SystemExit(f"Base Nombro introuvable : {DB_PATH}")
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    products = payload.get("products", [])
    if len(products) != 18:
        raise SystemExit("Le catalogue de mise à jour ne contient pas exactement 18 produits.")
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    user = db.execute("SELECT id, email FROM users WHERE lower(email)=lower(?)", (args.email.strip(),)).fetchone()
    if not user:
        db.close()
        raise SystemExit("Compte introuvable; aucune modification effectuée.")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = BACKUP_DIR / f"avant-prix-concurrents-{stamp}.sqlite3"
    backup = sqlite3.connect(backup_path)
    db.backup(backup)
    backup.close()
    now = datetime.now().astimezone().isoformat()
    staged = []
    missing = []
    for item in products:
        code = (item.get("product_code") or "").strip()
        ref = (item.get("supplier_ref") or "").strip()
        name = item["name"].strip()
        row = None
        if code:
            row = db.execute("SELECT id, vat_rate FROM products WHERE user_id=? AND lower(product_code)=lower(?) LIMIT 1", (user["id"], code)).fetchone()
        if row is None and ref:
            row = db.execute("SELECT id, vat_rate FROM products WHERE user_id=? AND lower(supplier_ref)=lower(?) LIMIT 1", (user["id"], ref)).fetchone()
        if row is None:
            row = db.execute("SELECT id, vat_rate FROM products WHERE user_id=? AND lower(name)=lower(?) LIMIT 1", (user["id"], name)).fetchone()
        if row is None:
            missing.append(name)
            continue
        vat = float(row["vat_rate"] or payload.get("vat_rate", 20))
        factor = 1 + vat / 100
        competitors = []
        for comp in item.get("competitors", []):
            competitors.append({
                "brand": comp["brand"],
                "price": round(float(comp["ht"]) * factor, 2),
                "url": comp["url"],
                "notes": (comp.get("source", "") or "")[:300],
            })
        staged.append((row["id"], competitors))
    if missing:
        db.close()
        backup_path.unlink(missing_ok=True)
        raise SystemExit("Fiches introuvables; aucune donnée modifiée : " + ", ".join(missing))
    try:
        with app.app_context():
            init_db()
            snapshot_db = get_db()
            create_price_snapshot(snapshot_db, "avant-import", "Avant import des prix concurrents du catalogue.")
            snapshot_db.commit()
        db.execute("BEGIN IMMEDIATE")
        for product_id, competitors in staged:
            db.execute("UPDATE products SET competitors_json=? WHERE id=?", (json.dumps(competitors, ensure_ascii=False), product_id))
            for comp in competitors:
                db.execute("INSERT OR IGNORE INTO competitor_brands (user_id, name, created_at) VALUES (?, ?, ?)", (user["id"], comp["brand"], now))
        db.commit()
    except Exception:
        db.rollback()
        db.close()
        raise
    with app.app_context():
        snapshot_db = get_db()
        create_price_snapshot(snapshot_db, "apres-import", "Après import des prix concurrents du catalogue.")
        snapshot_db.commit()
    db.close()
    entries = sum(len(item.get("competitors", [])) for item in products)
    print(f"Prix concurrence mis à jour pour {len(staged)} fiches ({entries} tarifs).")
    print(f"Sauvegarde préalable : {backup_path}")

if __name__ == "__main__":
    main()
