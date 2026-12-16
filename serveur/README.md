# Lot serveur — API FastAPI, Whisper, Hermes

**Florian** — responsable du serveur et du dialogue. Suppléant : Yessir.

L'API est le **seul** service qui parle au robot. Elle reçoit l'audio, le fait
transcrire par Whisper en local, lit la base pour répondre juste, et renvoie au
robot ce qu'il doit dire. Le robot ne décide de rien.

## Structure

```
serveur/
├── app/
│   ├── main.py          # FastAPI : /whisper, /api/hermes, /api/pepper, /health
│   ├── transcribe.py    # faster-whisper, préchargé, décodage ffmpeg en mémoire
│   ├── hermes_client.py # dialogue : gateway, ou appel direct en secours
│   └── hermes_gateway.py # pont WebSocket vers le gateway Hermes (profil pepper)
├── skills/              # outils exposés à Hermes (lecture base, questions, notes)
├── docs/
│   ├── contrats-api.md  # ← le contrat commun aux 3 lots
│   └── diagrammes/      # fonctionnement global, architecture cible
└── requirements.txt
```

## Démarrage

```bash
cd serveur
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 5001 --reload
```

Pourquoi le port **5001** : c'est celui qu'utilise déjà la boîte Choregraphe du
POC (`http://<ip>:5001/whisper`). On garde le même port pour que le robot n'ait
rien à changer le jour où l'API remplace le serveur Whisper du POC.

`--host 0.0.0.0` est ce qui rend le service joignable depuis le robot et depuis
l'autre PC ; avec le défaut il ne répond qu'en local.

Vérification :

```bash
curl localhost:5001/health
curl -F "file=@essai.ogg" localhost:5001/whisper
# → {"results":[{"transcript":"..."}],"lang":"fr"}
curl -X POST localhost:5001/api/hermes -H 'Content-Type: application/json' \
     -d '{"texte":"bonjour","session_id":"demo"}'
# → {"say":"...","lang":"fr","gesture":"explain","attendre_fin":true}
curl -F "file=@essai.ogg" -F "session_id=demo" localhost:5001/api/pepper
# → transcript et say, en une seule requête : ~1 250 ms
```

Documentation interactive : `http://<ip>:5001/docs`.
Notice détaillée (exposition réseau, réglages, latences, pannes) :
`hermes/NOTICE-EXPOSITION-HTTP.md`.

## Ce qui change par rapport au POC

Le POC fait deux appels **depuis le robot** : Whisper sur `:5001/whisper`, puis
Ollama sur `:11434/api/chat` avec `qwen3.5:4b`. Dans la version cible, le second
appel disparaît du robot : c'est le serveur qui interroge Hermes (DeepSeek) et
renvoie au robot une phrase prête à dire. Un seul interlocuteur, une seule
journalisation, et le robot reste un terminal bête — c'est aussi ce qui rend la
comparaison « base » / « améliorée » mesurable.

## Règles

- L'audio est transcrit puis **supprimé** : aucun enregistrement conservé.
- Toute écriture au dossier reste en `brouillon` jusqu'à validation du médecin.
- Les formats d'échange sont dans `docs/contrats-api.md` : on ne les change pas
  dans le code sans mettre le document à jour.

## À faire

- [x] exposer Whisper et Hermes en HTTP (`/whisper`, `/api/hermes`, `/api/pepper`)
- [ ] brancher le vrai modèle Whisper (GPU T1000, `WHISPER_MODEL=large-v3`, `float16`)
- [ ] `/api/evenement` (journal d'accès, tableau de bord UC32)
- [ ] pages tablette Jinja2 + ES5 (`ALTabletService`)
- [ ] skills Hermes : `lire_dossier`, `lire_mesures`, `choisir_exercice`,
      `question_suivante`, `proposer_question`, `enregistrer_note`, `journaliser`
- [ ] arbitrer push ou poll pour l'envoi des phrases au robot (avec Maxence)
