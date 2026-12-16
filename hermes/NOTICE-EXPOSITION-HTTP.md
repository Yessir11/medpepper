# Notice : exposer Whisper et Hermes en HTTP

À quoi sert ce document : rendre Whisper et Hermes joignables depuis une autre
machine, pour que le robot Pepper (ou un PC qui lui sert de relais) envoie son
enregistrement et reçoive la phrase à prononcer. Tout circule en texte et en
JSON, rien d'autre.

Le service est le même que le lot serveur (`serveur/app/`). Hermes n'est pas
exposé directement : il n'offre pas d'API HTTP de conversation, seulement une
TUI, un gateway de messagerie et `hermes -z` en ligne de commande. C'est donc
l'API FastAPI qui l'enveloppe, et c'est elle que les autres machines appellent.
Cela correspond à la règle du projet : un seul interlocuteur pour le robot.

## Les trois portes

| Route | Entrée | Sortie |
|---|---|---|
| `POST /whisper` | fichier audio, multipart `file` | `{"results":[{"transcript":"..."}],"lang":"fr"}` |
| `POST /api/dialogue` | `{"texte":"...","session_id":"12"}` | `{"say":"...","lang":"fr","gesture":"explain",...}` |
| `POST /api/pepper` | fichier audio, multipart `file` | transcript **et** `say`, en une seule requête |

Trois portes et pas une seule, parce que les besoins diffèrent : le POC n'appelle
que `/whisper`, le PC qui sert de fournisseur d'IA n'a besoin que de
`/api/dialogue`, et le robot en production n'a intérêt à faire qu'un seul appel,
donc `/api/pepper`.

Routes de service :

| Route | Rôle |
|---|---|
| `GET /health` | état de Whisper et de Hermes, à sonder avant une démonstration |
| `GET /api/dialogue?q=...` | même chose que le POST, pour essayer depuis un navigateur |
| `POST /api/dialogue/texte` | texte brut en entrée, texte brut en sortie, pour un client minimal |
| `DELETE /api/session/{id}` | vide la mémoire de conversation (nouveau patient) |
| `GET /docs` | documentation interactive générée |

## Démarrer

```bash
cd serveur
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 5001
```

`--host 0.0.0.0` est ce qui rend le service joignable depuis une autre machine ;
avec le défaut (`127.0.0.1`) il ne répond qu'en local. Le port 5001 est celui du
contrat robot, déjà codé en dur dans la boîte Choregraphe du POC.

Au démarrage, le service charge le modèle Whisper et ouvre la connexion au
provider de Hermes. Les deux lignes s'affichent dans le terminal :

```
[medpepper] whisper : {'prechauffe': True, 'modele': 'base', 'charge_ms': 851}
[medpepper] hermes  : {'prechauffe': True}
```

C'est volontaire : sans ce préchauffage, le premier tour de parole du robot
paierait le chargement du modèle, soit plus d'une seconde de silence.

## Vérifier depuis l'autre machine

Remplacer `192.168.13.x` par l'adresse du poste serveur (`ip a` pour la lire).

```bash
curl http://192.168.13.x:5001/health

curl -X POST http://192.168.13.x:5001/api/dialogue \
     -H 'Content-Type: application/json' \
     -d '{"texte":"bonjour, qu'"'"'est-ce que tu sais faire ?","session_id":"demo"}'

curl -F "file=@essai.ogg" http://192.168.13.x:5001/whisper

curl -F "file=@essai.ogg" -F "session_id=demo" http://192.168.13.x:5001/api/pepper
```

Si `/health` répond en local mais pas depuis l'autre machine, c'est le pare-feu :

```bash
sudo ufw allow from 192.168.13.0/24 to any port 5001 proto tcp   # si ufw
sudo firewall-cmd --add-port=5001/tcp --zone=home                # si firewalld
```

N'ouvrir que sur le réseau local. Le service n'a **aucune authentification** :
il n'est pas destiné à être exposé sur Internet.

## Ce que le robot envoie

La boîte *Record* de Choregraphe écrit un `.ogg` (Opus) si le paramètre de
micros est « Front head microphone only (.ogg) », sinon un `.wav`. Les deux
passent, ainsi que `.mp3`, `.opus`, `.flac`, `.m4a`, `.webm`. Pepper poste en
`application/octet-stream` avec un nom de fichier bricolé : le serveur
reconnaît aussi le format à ses premiers octets, donc un nom sans extension ne
bloque pas.

L'audio n'est jamais écrit sur le disque. Il est décodé en mémoire par ffmpeg,
transcrit, puis le tampon est relâché. Seul le texte subsiste, conformément à la
règle du projet.

## Vitesse

Mesures sur le poste (6 cœurs, sans GPU, modèle `base`, audio de 4,3 s,
moyenne sur trois tours consécutifs) :

| Étape | Durée |
|---|---|
| Whisper `base` sur CPU | ~550 ms |
| Hermes, mode `rapide` | ~680 ms |
| `/api/pepper` de bout en bout | **~1 250 ms** |

La première version de ce service mettait 3 600 ms. Les trois réglages qui ont
fait la différence, par ordre de gain :

1. **Couper le raisonnement du modèle** (`reasoning_effort: none`).
   `deepseek-flash` réfléchit avant de répondre, et ses jetons de réflexion sont
   prélevés sur le même budget que la réponse. Mesuré : 160 jetons de réflexion,
   1 727 ms, et une réponse **vide** parce que le budget était épuisé. Sans
   réflexion : 629 ms et une réponse complète. C'est le réglage le plus rentable,
   et il corrige en même temps des phrases coupées en plein mot.
2. **Passer Whisper de `small` à `base`** : 2 224 ms contre 665 ms sur le même
   extrait, pour une transcription très proche. `tiny` descend à 396 ms mais
   déforme les noms propres. `WHISPER_MODEL=small` revient à la précision.
3. **Précharger au démarrage** le modèle et la connexion au fournisseur, pour
   que le premier tour de parole ne paie pas le chargement.

Deux autres réglages sont déjà posés : la langue est fixée à `fr`
(`WHISPER_LANG`), ce qui supprime la passe de détection, et le faisceau est à 1
(`WHISPER_BEAM`), le plus rapide. `WHISPER_BEAM=5` améliore un peu la
transcription et coûte du temps.

Sur la machine à GPU (T1000), `WHISPER_MODEL=large-v3 WHISPER_DEVICE=cuda
WHISPER_COMPUTE=float16` donne à la fois plus de vitesse et plus de précision :
c'est la bonne configuration pour la démonstration finale.

## Les deux modes de Hermes

Réglage : `HERMES_MODE=rapide` (défaut) ou `HERMES_MODE=agent`. Le mode se
choisit aussi par requête, champ `mode`.

**`rapide`** appelle directement le fournisseur configuré dans Hermes. Le module
lit `~/.hermes/config.yaml` (`model.provider`, `model.base_url`, `model.default`)
et la clé dans `~/.hermes/.env` : même fournisseur, même modèle, aucune
configuration en double. La connexion reste ouverte entre deux requêtes, donc la
poignée de main TLS n'est payée qu'une fois. Compter **~680 ms**.

**`agent`** lance `hermes -z`, l'agent complet, avec ses outils et ses skills.
C'est ce mode qu'il faudra pour les skills de `serveur/skills/` (`lire_dossier`,
`choisir_exercice`, etc.), puisqu'ils supposent un agent qui appelle des outils.
Mesuré **~4,3 s** sur le poste : 0,8 s de démarrage du process, puis le
chargement des outils et des skills. Trop lent pour une réplique de
conversation, acceptable pour un tour qui doit lire la base.

La bascule est donc à faire tour par tour, pas une fois pour toutes : `rapide`
pour bavarder, `agent` quand la réponse dépend du dossier du patient.

## Cohérence du dialogue

Le serveur garde l'historique par `session_id`, 8 tours au maximum, oublié au
bout de 30 minutes sans activité. Le robot n'a rien à mémoriser : il renvoie le
même `session_id` à chaque tour, et `DELETE /api/session/{id}` repart de zéro.

Sans `session_id`, tout le monde partage la session `defaut`, ce qui mélange les
conversations : en donnant un identifiant par patient, on évite cela.

La consigne donnée à Hermes (`HERMES_CONSIGNE`) impose une réponse orale, une ou
deux phrases, sans Markdown ni emoji, puisque tout sera prononcé tel quel par la
synthèse vocale du robot. Elle rappelle aussi que le transcript peut être
approximatif, et interdit le diagnostic et le conseil de traitement.

## Si quelque chose ne répond pas

Le robot ne se fige jamais. Quand Whisper échoue, la réponse est un `200` avec
un transcript vide et un champ `erreur` : la boîte Choregraphe demande de
répéter. Quand Hermes ne répond pas, `say` contient une phrase de repli
(`HERMES_REPLI`) et `erreur` dit pourquoi. C'est toujours du JSON valide.

| Symptôme | Cause probable |
|---|---|
| `"whisper": false` dans `/health` | `pip install -r requirements.txt` non fait |
| `"cle": false` dans `/health` | `DEEPSEEK_API_KEY` absente de `~/.hermes/.env`, relancer `install-hermes.sh` |
| `erreur: audio illisible par ffmpeg` | fichier tronqué, ou ffmpeg absent (`pacman -S ffmpeg`) |
| `address already in use` sur 5001 | un autre service tient le port, voir ci-dessous |
| réponse en 4 s au lieu de 1,2 s | `HERMES_MODE=agent` est actif |
| `say` vide ou coupé en plein mot | `HERMES_RAISONNEMENT` n'est pas à `none` |

### Le port 5001 peut être déjà pris

Sur le poste de développement, un conteneur Docker (`spiderfoot`) occupait
`127.0.0.1:5001`. Trois issues, à choisir selon le contexte :

```bash
ss -ltnp | grep :5001          # voir qui tient le port
docker stop spiderfoot         # libérer le port
uvicorn app.main:app --host 0.0.0.0 --port 5002   # ou servir ailleurs
```

Servir ailleurs oblige à changer l'URL dans la boîte Choregraphe du robot, qui
pointe sur 5001. Tant que ce n'est pas tranché avec Maxence, libérer 5001 reste
le plus simple.

## Réglages

Tous par variables d'environnement, aucun secret dans le dépôt.

| Variable | Défaut | Rôle |
|---|---|---|
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `large-v3` |
| `WHISPER_DEVICE` | `auto` | `cpu`, `cuda` |
| `WHISPER_COMPUTE` | `int8` | `float16` sur GPU |
| `WHISPER_LANG` | `fr` | vide pour laisser détecter, plus lent |
| `WHISPER_BEAM` | `1` | `5` pour plus de précision |
| `WHISPER_THREADS` | `0` | `0` laisse ctranslate2 décider |
| `HERMES_MODE` | `rapide` | `rapide` ou `agent` |
| `HERMES_MAX_TOURS` | `8` | tours gardés en mémoire par session |
| `HERMES_TTL_SESSION` | `1800` | secondes avant oubli d'une session |
| `HERMES_MAX_TOKENS` | `200` | longueur maximale de la réponse |
| `HERMES_RAISONNEMENT` | `none` | `auto` pour laisser le modèle réfléchir, plus lent |
| `HERMES_TIMEOUT` | `12` | secondes avant repli, mode rapide |
| `HERMES_CONSIGNE` | voir le code | consigne donnée à Hermes |
| `HERMES_REPLI` | « Désolé, je n'ai pas bien entendu… » | phrase dite en cas de panne |
| `AUDIO_TAILLE_MAX` | 25 Mo | au-delà, le fichier est refusé |

La clé d'API n'est pas listée ici : elle est lue dans `~/.hermes/.env`, déposée
par `install-hermes.sh`, en `chmod 600`, et n'est jamais versionnée.

## Ce qui reste à faire

- [ ] trancher le port 5001 avec Maxence, et remplacer les deux boîtes du POC
      (Whisper puis Ollama) par un seul appel à `/api/pepper`
- [ ] brancher les skills de `serveur/skills/` sur le mode `agent`
- [ ] journaliser les tours de dialogue (`POST /api/evenement`, UC04 et UC32)
- [ ] mesurer la latence sur la machine à GPU, avec `large-v3`
