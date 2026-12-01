# Contrat d'interface — robot ↔ serveur

Référence commune aux trois lots : Maxence (robot), Yessir (base), Florian (serveur).
Un changement ici se valide en réunion **avant** d'être codé.

Transport : HTTP, réseau local `192.168.13.0/24`, serveur `e-mc127-11`, port `5001`.
Le même port que le serveur Whisper du POC : le robot n'a rien à reconfigurer.

---

## 1. Transcription — `POST /whisper`

Implémenté (POC + API actuelle). Multipart `form-data`, un seul fichier.

| Champ | Type | Obligatoire |
|---|---|---|
| `file` | `.ogg` (Opus) ou `.wav` | oui |

> La boîte *Record* de Choregraphe écrit `.ogg` si le paramètre de micros est
> « Front head microphone only (.ogg) », sinon `.wav`. Les deux sont acceptés ;
> Whisper décode l'Opus nativement, aucune conversion à prévoir.

Réponse `200` :

```json
{ "results": [ { "transcript": "j'ai mal au dos depuis trois jours" } ], "lang": "fr" }
```

Pourquoi cette forme : la boîte du POC lit `result['results'][0]['transcript']`.
On la garde telle quelle pour que Maxence n'ait pas à modifier son comportement.

Erreurs :
- `415` : extension non prise en charge ;
- `200` avec `"transcript": ""` et `"erreur": "..."` si Whisper échoue → le robot
  demande de répéter, il ne se fige pas.

Règle : le fichier est transcrit puis **supprimé** côté serveur. Le texte seul est conservé.

---

## 2. Évènements de session — `POST /api/evenement`

À implémenter. Un évènement par appel, JSON :

```json
{ "session_id": 12, "type": "pause", "valeur": null, "horodatage": "2026-12-01T10:22:03Z" }
```

Types : `demarrage`, `pause`, `reprise`, `consentement`, `identite_ok`,
`exercice_termine`, `arret_demande`, `fin_session`.
Alimente le journal d'accès (UC04) et le tableau de bord (UC32).

---

## 3. Ce que Pepper doit dire — `POST /api/say` *(ou poll)*

Cible. Aujourd'hui c'est le robot qui interroge Ollama ; demain c'est le serveur
qui interroge Hermes et pousse la phrase.

```json
{ "say": "Je vais te montrer trois mots, tu me les répéteras après.",
  "lang": "fr", "gesture": "explain", "attendre_fin": true }
```

Deux transports possibles, **à trancher avec Maxence** :
- *poll* : le robot appelle `GET /api/robot/commandes?session_id=…` quand il est
  prêt à parler. Plus simple à débugger dans Choregraphe, un peu plus lent.
- *push* : le serveur appelle le robot (QiMessaging). Plus rapide, plus fragile.

Le TTS reste sur le robot (`ALAnimatedSpeech`) : il parle même si le réseau tombe.

---

## 4. Pages tablette — `GET /tablette/{page}`

```
GET /tablette/dossier?session_id=12   →  HTML (Jinja2 + JS ES5)
```

Pages : `accueil`, `consentement`, `dossier`, `exercice`, `resultats`, `compte_rendu`.
Navigateur de la tablette ancien → **ES5 uniquement**, pas de modules.
Les données sensibles s'affichent ici, elles ne sont **jamais énoncées** (UC03).

---

## 5. Réponses du patient — `POST /api/reponse`

```json
{ "session_id": 12, "exercice_code": "MEM-3",
  "reponses": [ { "cible": "couleur", "valeur": "rouge", "temps_ms": 840 } ] }
```

`temps_ms` est mesuré côté tablette et sert aux scores (UC22).

---

## Ce que le serveur ne fait jamais

- écrire au dossier sans validation explicite du médecin (statut `brouillon` avant) ;
- produire une interprétation diagnostique : les scores sont restitués bruts ;
- conserver l'audio, même pour déboguer.
