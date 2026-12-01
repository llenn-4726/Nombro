#!/usr/bin/env python3
"""Create daily before/after snapshots of every product's price state."""

from app import app, create_price_snapshot, get_db, init_db


def main():
    with app.app_context():
        init_db()
        db = get_db()
        try:
            before = create_price_snapshot(
                db, "avant", "Capture avant traitement quotidien; aucun tarif fournisseur n’est importé.")
            # The price import/refresh task will be placed between these two snapshots later.
            after = create_price_snapshot(
                db, "apres", "Capture après traitement quotidien; tarifs inchangés tant que la collecte n’est pas activée.")
            db.commit()
        except Exception:
            db.rollback()
            raise
        count = db.execute("SELECT COUNT(*) FROM price_snapshot_items WHERE snapshot_id=?", (after,)).fetchone()[0]
        print(f"Snapshots quotidiens créés : avant #{before}, après #{after}; {count} fiche(s) archivées.")


if __name__ == "__main__":
    main()
