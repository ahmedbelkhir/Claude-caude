# breach-watch

Vérifie le flux RSS de [frenchbreaches.com](https://frenchbreaches.com/feed.xml)
trois fois par jour et envoie un email quand une **nouvelle** fuite concerne une
banque, un établissement bancaire, une néobanque, un organisme de crédit, un
assureur ou une mutuelle.

- Lit uniquement `/feed.xml`, autorisé par le `robots.txt` du site (`/api/` et `/data/` sont interdits et ne sont pas utilisés).
- Mémorise les alertes déjà vues dans `seen.json` : pas de doublon.
- Au premier lancement, les entrées existantes sont mémorisées sans envoyer d'alerte.
- Python 3.8+ uniquement, aucune dépendance.

## Installation sur un serveur (Linux)

```sh
git clone https://github.com/ahmedbelkhir/Claude-caude.git ~/claude-caude
cd ~/claude-caude/breach-watch
cp config.env.example config.env && chmod 600 config.env
nano config.env                       # identifiants SMTP + adresse de destination
set -a; . ./config.env; set +a
python3 breach_watch.py --test-email  # vérifie l'envoi
python3 breach_watch.py --dry-run     # montre ce qui serait détecté aujourd'hui
./run.sh                              # premier lancement : mémorise l'existant
```

Puis `crontab -e` et ajouter (8h, 13h, 19h heure de Paris) :

```cron
CRON_TZ=Europe/Paris
0 8,13,19 * * * $HOME/claude-caude/breach-watch/run.sh
```

Si votre cron ne gère pas `CRON_TZ`, mettez le serveur en `Europe/Paris`
(`sudo timedatectl set-timezone Europe/Paris`) et gardez la même ligne sans `CRON_TZ`.

Le journal est dans `breach_watch.log`.

## Envoi des emails

Outlook.com n'accepte plus l'authentification SMTP simple par mot de passe, donc
le plus simple est un relais SMTP gratuit (Brevo, 300 emails/jour) ou un compte
Gmail avec mot de passe d'application. L'alerte arrive quand même dans votre boîte Outlook.

## Détection

`classify()` cherche dans le titre, le résumé et le début de l'article :
des noms d'établissements connus (liste `NAMES`) et des termes du secteur
(liste `GENERIC` : banque, néobanque, assureur, mutuelle, courtier en assurances,
crédit, gestion de patrimoine…). Les mentions qui ne visent pas la victime
(« coordonnées bancaires », « assurance maladie », « votre banque »…) sont ignorées
(liste `EXCLUDE`). Ajoutez des noms dans `NAMES` si besoin.

Test hors ligne : `python3 breach_watch.py --feed tests/sample_feed.xml --dry-run`
