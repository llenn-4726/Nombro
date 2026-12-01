#!/usr/bin/env python3
"""Vérifie prudemment les prix des concurrents déjà liés dans Nombro.

Une fiche n'est mise à jour que si la page publique est une fiche produit,
qu'un code fabricant attendu est confirmé dans ses données structurées, que
l'offre fournit un prix unique et que la page indique HT ou TTC explicitement.
Les cas ambigus sont consignés sans modifier le prix en base.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from app import app, create_price_snapshot, get_db, init_db


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "instance" / "plusvalue.sqlite3"
BACKUP_DIR = ROOT / "instance" / "backups"
LOG_DIR = ROOT / "instance" / "price-checks"
ALLOWED_HOSTS = {
    "Solumag": "solumag.com",
    "Gentag": "gentag.fr",
    "Clemsys": "clemsys.com",
}
USER_AGENT = "NombroPriceCheck/1.0 (+weekly public price verification)"
REQUEST_TIMEOUT = 25
MAX_HTML_BYTES = 5_000_000
PRICE_RE = re.compile(
    r"(?<![\d])(?P<num>(?:\d{1,3}(?:[ \u00a0\u202f.]\d{3})+|\d+)(?:[,.]\d{1,2})?)\s*(?:€|EUR)?",
    re.IGNORECASE,
)
CODE_RE = re.compile(r"(?<![A-Z0-9])[A-Z0-9][A-Z0-9-]{4,}[A-Z0-9](?![A-Z0-9])", re.I)


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.visible_parts: list[str] = []
        self.jsonld: list[str] = []
        self.metas: list[dict[str, str]] = []
        self._hidden_depth = 0
        self._script_type = ""
        self._script_chunks: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag.lower() == "meta":
            self.metas.append(values)
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self._hidden_depth += 1
        if tag.lower() == "script":
            self._in_script = True
            self._script_type = values.get("type", "").lower()
            self._script_chunks = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script":
            if self._in_script and "ld+json" in self._script_type:
                self.jsonld.append("".join(self._script_chunks))
            self._in_script = False
            self._script_type = ""
            self._script_chunks = []
        if tag in {"script", "style", "noscript", "svg"} and self._hidden_depth:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_chunks.append(data)
        if not self._hidden_depth:
            self.visible_parts.append(data)


def normalize_code(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def walk_json(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_json(child)


def expected_codes(product: sqlite3.Row, competitor: dict[str, Any]) -> set[str]:
    candidates = [product["product_code"], product["supplier_ref"]]
    candidates.extend(CODE_RE.findall(str(competitor.get("notes", "")).upper()))
    normalized = {normalize_code(code) for code in candidates if normalize_code(code)}
    # The two imported Zebra catalogue codes are abbreviated; their competitor
    # notes contain the corresponding complete Zebra SKU as an additional code.
    return {code for code in normalized if len(code) >= 7 and any(char.isdigit() for char in code)}


def product_objects(payloads: list[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for raw in payloads:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for obj in walk_json(parsed):
            types = obj.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if any(str(item).lower() == "product" for item in types):
                found.append(obj)
    return found


def object_codes(obj: dict[str, Any]) -> set[str]:
    keys = ("sku", "mpn", "productID", "gtin", "gtin8", "gtin12", "gtin13", "gtin14")
    result = set()
    for key in keys:
        value = obj.get(key)
        if isinstance(value, (str, int)):
            normalized = normalize_code(value)
            if normalized:
                result.add(normalized)
    return result


def code_matches(expected: set[str], actual: set[str]) -> bool:
    for need in expected:
        for got in actual:
            if need == got:
                return True
            # Allow short codes that are a substantial exact substring of a
            # manufacturer's longer SKU, never a loose product-name match.
            if len(need) >= 9 and need in got:
                return True
    return False


def offers_for(obj: dict[str, Any]) -> list[dict[str, Any]]:
    offers = obj.get("offers", [])
    offers = [offers] if isinstance(offers, dict) else offers
    result = []
    for offer in offers if isinstance(offers, list) else []:
        if not isinstance(offer, dict):
            continue
        currency = str(offer.get("priceCurrency", "EUR")).upper()
        value = offer.get("price")
        if value is None and isinstance(offer.get("priceSpecification"), dict):
            spec = offer["priceSpecification"]
            value = spec.get("price")
            currency = str(spec.get("priceCurrency", currency)).upper()
        try:
            price = float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if currency == "EUR" and 0 < price < 10_000_000:
            result.append({"price": round(price, 4), "currency": currency, "offer": offer})
    return result


def parse_localized_number(value: str) -> float | None:
    cleaned = value.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def tax_basis_for(price: float, visible_text: str) -> str | None:
    bases = set()
    text = html.unescape(visible_text).replace("\u00a0", " ").replace("\u202f", " ")
    for match in PRICE_RE.finditer(text):
        parsed = parse_localized_number(match.group("num"))
        if parsed is None or abs(parsed - price) > 0.005:
            continue
        context = text[max(0, match.start() - 18): min(len(text), match.end() + 28)].upper()
        found = re.findall(r"\b(TTC|HT)\b", context)
        if found:
            # If both labels appear nearby, this amount is not unambiguous.
            bases.update(found)
    return next(iter(bases)) if len(bases) == 1 else None


def parse_product_price(page: PageParser, expected: set[str]) -> tuple[float | None, str | None, str]:
    products = product_objects(page.jsonld)
    if len(products) != 1:
        return None, None, f"page non directe ou données produit non uniques ({len(products)} fiches structurées)"
    visible = html.unescape(" ".join(page.visible_parts))
    visible_codes = {normalize_code(x) for x in CODE_RE.findall(visible.upper())}
    matched = []
    for obj in products:
        codes = object_codes(obj)
        if not code_matches(expected, codes):
            continue
        # A matching machine-readable SKU must also be visible on the page.
        # This helps reject category pages and hidden unrelated schema blocks.
        if not any(code_matches(expected, {code}) for code in visible_codes):
            continue
        matched.append(obj)
    if len(matched) != 1:
        return None, None, f"page produit/code non unique (produits structurés correspondants : {len(matched)})"
    offers = offers_for(matched[0])
    prices = sorted({item["price"] for item in offers})
    if len(prices) != 1:
        return None, None, f"offre structurée ambiguë ou absente ({len(prices)} prix distincts)"
    price = prices[0]
    basis = tax_basis_for(price, visible)
    if basis is None:
        return None, None, f"prix {price:.2f} trouvé mais HT/TTC non indiqué clairement"
    return price, basis, "prix structuré, code fabricant vérifié"


def allowed_product_url(brand: str, url: str) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False, "URL invalide"
    if parsed.scheme != "https" or not parsed.hostname:
        return False, "URL HTTPS absente"
    expected_host = ALLOWED_HOSTS.get(brand)
    host = parsed.hostname.lower()
    if not expected_host or not (host == expected_host or host.endswith("." + expected_host)):
        return False, "domaine non autorisé pour cette enseigne"
    path = parsed.path.strip("/").lower()
    if not path or path in {"brand", "marque", "category", "categories", "recherche", "search"}:
        return False, "lien de catalogue/catégorie, pas une fiche produit"
    return True, ""


def download_page(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
        final = urllib.parse.urlparse(response.geturl())
        original = urllib.parse.urlparse(url)
        if final.hostname != original.hostname:
            raise ValueError("redirection vers un autre domaine refusée")
        content_type = response.headers.get_content_charset() or "utf-8"
        data = response.read(MAX_HTML_BYTES + 1)
        if len(data) > MAX_HTML_BYTES:
            raise ValueError("page trop volumineuse")
        return data, content_type


def check_one(product: sqlite3.Row, competitor: dict[str, Any]) -> dict[str, Any]:
    brand = str(competitor.get("brand", "")).strip()
    old_price = competitor.get("price")
    url = str(competitor.get("url", "")).strip()
    result = {"product_id": product["id"], "user_id": product["user_id"],
              "name": product["name"], "code": product["product_code"], "brand": brand,
              "old_ttc": old_price, "new_ttc": "", "url": url, "status": "skipped", "detail": ""}
    if not url:
        result["detail"] = "aucune URL directe enregistrée"
        return result
    okay, why = allowed_product_url(brand, url)
    if not okay:
        result["detail"] = why
        return result
    expected = expected_codes(product, competitor)
    if not expected:
        result["detail"] = "aucun code produit exploitable"
        return result
    try:
        payload, charset = download_page(url)
        page = PageParser()
        page.feed(payload.decode(charset, errors="replace"))
        amount, basis, detail = parse_product_price(page, expected)
        if amount is None or basis is None:
            result["detail"] = detail
            return result
        vat = float(product["vat_rate"] or 20)
        ttc = amount * (1 + vat / 100) if basis == "HT" else amount
        result["new_ttc"] = round(ttc, 2)
        result["basis"] = basis
        result["source_amount"] = round(amount, 2)
        result["status"] = "checked"
        result["detail"] = detail
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result["detail"] = f"lecture impossible : {str(exc)[:180]}"
    return result


def read_offers(db: sqlite3.Connection) -> list[tuple[sqlite3.Row, list[dict[str, Any]]]]:
    db.row_factory = sqlite3.Row
    rows = db.execute("SELECT id, user_id, name, product_code, supplier_ref, vat_rate, competitors_json FROM products ORDER BY user_id, id").fetchall()
    output = []
    for row in rows:
        try:
            offers = json.loads(row["competitors_json"] or "[]")
        except json.JSONDecodeError:
            offers = []
        if not isinstance(offers, list):
            offers = []
        output.append((row, [offer for offer in offers if isinstance(offer, dict)]))
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Vérifie les prix publics des liens concurrents déjà présents dans Nombro.")
    parser.add_argument("--dry-run", action="store_true", help="vérifie et journalise sans écrire dans la base")
    parser.add_argument("--pause", type=float, default=2.0, help="pause entre les pages en secondes (défaut : 2)")
    args = parser.parse_args()
    if not DB_PATH.is_file():
        print(f"Base Nombro introuvable : {DB_PATH}")
        return 2

    db = sqlite3.connect(DB_PATH, timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    records = read_offers(db)
    tasks = []
    for row, offers in records:
        for brand in ALLOWED_HOSTS:
            offer = next((item for item in offers if str(item.get("brand", "")).strip().lower() == brand.lower()), None)
            if offer is None:
                offer = {"brand": brand, "url": "", "price": ""}
            tasks.append((row, offer))
    outcomes = []
    for index, (product, offer) in enumerate(tasks):
        outcomes.append(check_one(product, offer))
        if index + 1 < len(tasks) and args.pause > 0:
            time.sleep(min(args.pause, 10.0))

    applicable = [result for result in outcomes if result["status"] == "checked"]
    changed = [result for result in applicable if round(float(result["old_ttc"] or 0), 2) != result["new_ttc"]]
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"verification-prix-{stamp}.csv"
    with log_path.open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["user_id", "product_id", "name", "code", "brand", "old_ttc", "source_amount", "basis", "new_ttc", "status", "detail", "url"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for outcome in outcomes:
            writer.writerow({key: outcome.get(key, "") for key in fields})

    if changed and not args.dry_run:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup_path = BACKUP_DIR / f"avant-verification-prix-{stamp}.sqlite3"
        with app.app_context():
            init_db()
            snapshot_db = get_db()
            create_price_snapshot(snapshot_db, "avant-verification", "Avant vérification hebdomadaire des offres concurrentes.")
            snapshot_db.commit()
        backup_db = sqlite3.connect(backup_path)
        db.backup(backup_db)
        backup_db.close()
        now = datetime.now().astimezone().isoformat()
        try:
            db.execute("BEGIN IMMEDIATE")
            for result in changed:
                # Re-read current JSON under the write lock so a concurrent edit
                # to a different comparison cannot be overwritten.
                match = db.execute(
                    "SELECT id, competitors_json FROM products WHERE id=? AND user_id=?",
                    (result["product_id"], result["user_id"]),
                ).fetchone()
                if not match:
                    continue
                try:
                    current = json.loads(match["competitors_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                target = next((item for item in current if isinstance(item, dict)
                               and str(item.get("brand", "")).strip().lower() == result["brand"].lower()
                               and str(item.get("url", "")).strip() == result["url"]), None)
                if target is None:
                    continue
                target["price"] = result["new_ttc"]
                target["checked_at"] = now
                db.execute("UPDATE products SET competitors_json=? WHERE id=?",
                           (json.dumps(current, ensure_ascii=False), match["id"]))
            db.commit()
        except Exception:
            db.rollback()
            db.close()
            raise
        with app.app_context():
            snapshot_db = get_db()
            create_price_snapshot(snapshot_db, "apres-verification", "Après vérification hebdomadaire des offres concurrentes.")
            snapshot_db.commit()
        print(f"Sauvegarde préalable : {backup_path}")
    db.close()
    missing_urls = sum(1 for result in outcomes if result["status"] == "skipped" and not result["url"])
    print(f"Lignes produit/enseigne examinées : {len(outcomes)}; prix confirmés par code exact : {len(applicable)}; changements : {len(changed)}; sans URL : {missing_urls}.")
    print(f"Journal complet : {log_path}")
    if args.dry_run:
        print("Mode simulation : la base n'a pas été modifiée.")
    elif len(applicable) < len(outcomes):
        print("Les liens ambigus, catégories, références non reconnues ou pages inaccessibles restent inchangés; consulter le CSV.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
