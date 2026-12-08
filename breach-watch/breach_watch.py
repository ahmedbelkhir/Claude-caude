#!/usr/bin/env python3
"""Veille frenchbreaches.com : alerte email quand une nouvelle fuite touche
une banque, un établissement bancaire, un assureur ou une mutuelle.

Lit le flux RSS public (https://frenchbreaches.com/feed.xml, autorisé par
robots.txt), garde en mémoire les alertes déjà vues et envoie un email
uniquement pour les nouvelles entrées du secteur financier.

Python 3.8+ uniquement, aucune dépendance externe.

Configuration par variables d'environnement (voir config.env.example) :
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_STARTTLS (1/0),
  MAIL_FROM, MAIL_TO, STATE_FILE (optionnel), FEED_URL (optionnel)

Options :
  --dry-run      n'envoie rien, affiche ce qui serait envoyé
  --feed FILE    lit un fichier RSS local au lieu du site (tests)
  --test-email   envoie un email de test pour vérifier la configuration SMTP
"""

import argparse
import html
import json
import os
import re
import smtplib
import ssl
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path

FEED_URL = os.environ.get("FEED_URL", "https://frenchbreaches.com/feed.xml")
USER_AGENT = "breach-watch/1.0 (veille personnelle, 3 requetes/jour)"
HERE = Path(__file__).resolve().parent
STATE_FILE = Path(os.environ.get("STATE_FILE", HERE / "seen.json"))
NS = {"content": "http://purl.org/rss/1.0/modules/content/"}

# Mots génériques du secteur (cherchés dans le titre et le résumé).
GENERIC = [
    r"banques?", r"n[ée]obanques?",
    r"(?:groupes?|r[ée]seaux?|secteur|acteurs?|filiales?|institutions?|organismes?) bancaires?", r"banque priv[ée]e",
    r"[ée]tablissements? (?:bancaires?|financiers?|de cr[ée]dit|de paiement)",
    r"assurances?", r"assureurs?", r"r[ée]assur\w*", r"mutuelles?",
    r"courtiers? en (?:assurances?|cr[ée]dit|pr[êe]ts?)", r"courtage",
    r"cr[ée]dit(?:s)?(?! d'imp[ôo]t)", r"organismes? de (?:cr[ée]dit|pr[êe]t)",
    r"soci[ée]t[ée]s? de (?:financement|gestion)", r"gestion de patrimoine",
    r"gestionnaires? de patrimoine", r"fintech", r"pr[ée]voyance",
    r"caisses? d'[ée]pargne", r"[ée]pargne salariale",
    r"(?:fonds|soci[ée]t[ée]s?) d'investissement",
]

# Noms d'établissements connus (cherchés dans le titre et le résumé).
NAMES = [
    "BNP", "BNP Paribas", "Société Générale", "Societe Generale", "Crédit Agricole",
    "Credit Agricole", "LCL", "Caisse d'Epargne", "Caisse d'Épargne",
    "Banque Populaire", "BPCE", "Banque Postale", "La Banque Postale",
    "Boursorama", "BoursoBank", "Crédit Mutuel", "Credit Mutuel", "CIC", "HSBC",
    "Hello bank", "Fortuneo", "Monabanq", "Orange Bank", "Ma French Bank",
    "Shine", "Qonto", "Revolut", "N26", "Nickel", "Lydia", "Sumeria", "Wise",
    "Cetelem", "Cofidis", "Sofinco", "Oney", "Floa", "Younited", "Franfinance",
    "Natixis", "Amundi", "Crédit Coopératif", "Crédit du Nord", "Milleis",
    "Rothschild", "Lazard", "Banque Palatine", "Banque de France", "Arkéa",
    "Arkea", "Crédit Lyonnais", "AXA", "Allianz", "Generali", "MAIF", "MACIF",
    "MAAF", "MMA", "GMF", "Groupama", "Matmut", "Covéa", "Covea", "AG2R",
    "Malakoff", "Harmonie Mutuelle", "MGEN", "Swiss Life", "SwissLife",
    "Cardif", "April", "Alan", "Luko", "CNP", "Aviva", "Abeille", "Predica",
    "Pacifica", "Mutuelle Générale", "Klesia", "Humanis", "Apicil", "Entoria",
    "Visa", "Mastercard", "PayPal", "Stripe", "Lemonway", "Lemon Way",
]

# Expressions qui contiennent un mot-clé mais ne visent pas le secteur.
EXCLUDE = [
    r"assurance[- ]maladie", r"caisses? d'assurance maladie",
    r"coordonn[ée]es? bancaires?", r"donn[ée]es? bancaires?", r"informations? bancaires?",
    r"cartes? de cr[ée]dit", r"organismes? d'assurance maladie", r"assurance vie de vos proches",
    r"cartes? bancaires?", r"virements? bancaires?", r"comptes? bancaires?",
    r"relev[ée]s? bancaires?", r"rib", r"iban", r"votre banque", r"sa banque",
    r"leur banque", r"aupr[èe]s de (?:votre|leur|sa) banque",
    r"num[ée]ros? de s[ée]curit[ée] sociale", r"cr[ée]dit d'imp[ôo]t",
    r"cr[ée]dits? de formation",
]

GENERIC_RE = re.compile(r"\b(?:" + "|".join(GENERIC) + r")\b", re.I)
NAMES_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(n) for n in sorted(NAMES, key=len, reverse=True)) + r")(?![\w-])"
)
EXCLUDE_RE = re.compile(r"\b(?:" + "|".join(EXCLUDE) + r")\b", re.I)


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def classify(item):
    """Renvoie la liste des indices trouvés (vide si hors secteur financier)."""
    # Le titre et le résumé décrivent la victime. Le début de l'article est
    # ajouté car la nature de l'entreprise y est en général précisée.
    intro = strip_html(item["content"])[:600]
    text = " ".join([item["title"], item["description"], intro])
    cleaned = EXCLUDE_RE.sub(" ", text)
    hits = {m.group(0) for m in NAMES_RE.finditer(item["title"])}
    hits |= {m.group(0).lower() for m in GENERIC_RE.finditer(cleaned)}
    return sorted(hits)


def fetch_feed(path=None):
    if path:
        return Path(path).read_bytes()
    req = urllib.request.Request(FEED_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def parse_feed(raw):
    root = ET.fromstring(raw)
    items = []
    for it in root.iter("item"):
        def get(tag):
            el = it.find(tag, NS)
            return (el.text or "").strip() if el is not None else ""
        link = get("link")
        items.append({
            "id": get("guid") or link,
            "title": html.unescape(get("title")),
            "link": link,
            "pubDate": get("pubDate"),
            "status": get("category"),
            "description": strip_html(get("description")),
            "content": get("content:encoded"),
        })
    return items


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return None


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)


STATUS_FR = {"confirmed": "Confirmée", "credible": "Revendiquée (crédible)"}


def fmt_date(s):
    try:
        return parsedate_to_datetime(s).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return s


def build_email(matches):
    msg = EmailMessage()
    if len(matches) == 1:
        subject = f"[Alerte fuite] {matches[0]['title']} (secteur financier)"
    else:
        subject = f"[Alerte fuite] {len(matches)} nouvelles fuites dans le secteur financier"
    msg["Subject"] = subject
    msg["From"] = os.environ["MAIL_FROM"]
    msg["To"] = os.environ["MAIL_TO"]

    lines = ["Nouvelle(s) fuite(s) publiée(s) sur frenchbreaches.com concernant",
             "une banque, un assureur ou un établissement financier :", ""]
    for m in matches:
        lines += [
            f"* {m['title']}",
            f"  Date : {fmt_date(m['pubDate'])}",
            f"  Statut : {STATUS_FR.get(m['status'], m['status'] or 'n/c')}",
            f"  Résumé : {m['description']}",
            f"  Mots repérés : {', '.join(m['hits'])}",
            f"  Lien : {m['link']}",
            "",
        ]
    lines.append("-- breach-watch")
    msg.set_content("\n".join(lines))
    return msg


def send_email(msg):
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    ctx = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
        if os.environ.get("SMTP_STARTTLS", "1") == "1":
            server.starttls(context=ctx)
    with server:
        if user:
            server.login(user, password)
        server.send_message(msg)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--feed")
    ap.add_argument("--test-email", action="store_true")
    args = ap.parse_args()

    if args.test_email:
        send_email(build_email([{
            "title": "Test de configuration", "pubDate": "", "status": "",
            "description": "Si vous lisez ceci, l'envoi fonctionne.",
            "hits": ["test"], "link": FEED_URL}]))
        print("Email de test envoyé.")
        return 0

    items = parse_feed(fetch_feed(args.feed))
    state = load_state()
    first_run = state is None
    if first_run:
        state = {"seen": []}
    seen = set(state["seen"])

    new = [it for it in items if it["id"] not in seen]
    matches = []
    for it in new:
        hits = classify(it)
        if hits:
            matches.append({**it, "hits": hits})

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"{now} : {len(items)} entrées, {len(new)} nouvelles, {len(matches)} secteur financier")
    for m in matches:
        print(f"  -> {m['title']} [{', '.join(m['hits'])}] {m['link']}")

    if first_run and not args.dry_run:
        print("Premier lancement : entrées existantes mémorisées, aucune alerte envoyée.")
    elif matches:
        msg = build_email(matches) if not args.dry_run else None
        if args.dry_run:
            print("(dry-run : aucun email envoyé)")
        else:
            send_email(msg)
            print(f"Email envoyé à {os.environ['MAIL_TO']}.")

    if not args.dry_run:
        # On garde les 2000 derniers identifiants pour limiter la taille du fichier.
        state["seen"] = (state["seen"] + [it["id"] for it in new])[-2000:]
        state["last_run"] = now
        save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
