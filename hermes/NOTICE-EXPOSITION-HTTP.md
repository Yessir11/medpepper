# Notice : exposer Whisper et Hermes en HTTP

À quoi sert ce document : rendre Whisper et Hermes joignables depuis une autre
machine, pour que le robot Pepper (ou un PC qui lui sert de relais) envoie son
enregistrement et reçoive la phrase à prononcer. Tout circule en texte et en
JSON, rien d'autre.

Le service est le même que le lot serveur (`serveur/app/`). Le gateway Hermes
n'est pas exposé tel quel : il n'écoute qu'en local, en JSON-RPC sur WebSocket,
avec un ticket à usage unique. L'API FastAPI fait le pont
(`serveur/app/hermes_gateway.py`), et c'est elle que les autres machines appellent.
Cela correspond à la règle du projet : un seul interlocuteur pour le robot.

## Les trois portes

| Route | Entrée | Sortie |
|---|---|---|
| `POST /whisper` | fichier audio, multipart `file` | `{"results":[{"transcript":"..."}],"lang":"fr"}` |
| `POST /api/hermes` | `{"texte":"...","session_id":"12"}` | `{"say":"...","lang":"fr","gesture":"explain",...}` |
| `POST /api/pepper` | fichier audio, multipart `file` | transcript **et** `say`, en une seule requête |

Trois portes et pas une seule, parce que les besoins diffèrent : le POC n'appelle
que `/whisper`, le PC qui sert de fournisseur d'IA n'a besoin que de
`/api/hermes`, et le robot en production n'a intérêt à faire qu'un seul appel,
donc `/api/pepper`.

Routes de service :

| Route | Rôle |
|---|---|
| `GET /health` | état de Whisper et de Hermes, à sonder avant une démonstration |
| `DELETE /api/session/{id}` | supprime la conversation, ici et dans la base de Hermes (nouveau patient) |
| `GET /docs` | documentation interactive générée |

## Préparer le profil Hermes (une fois par machine)

**À ne pas sauter.** Le profil par défaut de Hermes a accès au terminal et aux
fichiers du poste. L'API n'ayant pas d'authentification, elle passe par un profil
dédié, `pepper`, sans aucun outil :

```bash
hermes profile create pepper --no-alias --no-skills
hermes -p pepper config set platform_toolsets.cli '[]'
hermes -p pepper tools list        # tout doit être « disabled »
cd serveur && .venv/bin/python -c "
import pathlib
from app.hermes_client import CONSIGNE
pathlib.Path.home().joinpath('.hermes/profiles/pepper/SOUL.md').write_text(CONSIGNE)"
```

La dernière commande donne au profil la consigne de Pepper (après l'installation
du venv ci-dessous). À relancer si `CONSIGNE` change. En plus du profil, le pont
demande `toolsets=[]` à chaque session.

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
provider et au gateway de Hermes. Trois lignes s'affichent dans le terminal :

```
[medpepper] whisper : {'prechauffe': True, 'modele': 'base', 'charge_ms': 851}
[medpepper] direct  : {'prechauffe': True}
[medpepper] gateway : {'connecte': True, 'profil': 'pepper'}
```

C'est volontaire : sans ce préchauffage, le premier tour de parole du robot
paierait le chargement du modèle, soit plus d'une seconde de silence.

## Vérifier depuis l'autre machine

Remplacer `192.168.13.x` par l'adresse du poste serveur (`ip a` pour la lire).

```bash
curl http://192.168.13.x:5001/health

curl -X POST http://192.168.13.x:5001/api/hermes \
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

**Le texte, lui, sort du poste** : le transcript est envoyé à DeepSeek, et le
gateway garde les conversations dans `~/.hermes/profiles/pepper/` jusqu'au
`DELETE /api/session/{id}`. Pas de vraies données de patient en l'état.

L'audio n'est jamais écrit sur le disque par notre code. Il est décodé en mémoire par ffmpeg,
transcrit, puis le tampon est relâché. Seul le texte subsiste, conformément à la
règle du projet.

## Vitesse

Mesures sur le poste (6 cœurs, sans GPU, modèle `base`, audio de 4,3 s,
moyenne sur trois tours consécutifs) :

| Étape | Durée |
|---|---|
| Whisper `base` sur CPU | ~550 ms |
| Hermes, mode `rapide` | ~680 ms |
| `/api/pepper` de bout en bout | **~1 250 à 1 550 ms** |
| `POST /api/hermes` (gateway) | ~700 à 1 000 ms, jusqu'à 2 200 ms en simultané |

La première version additionnait environ 3 600 ms (2 200 + 1 400). Les trois réglages qui ont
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
3. **Précharger au démarrage** le modèle et les connexions, pour
   que le premier tour de parole ne paie pas le chargement.

Deux autres réglages sont déjà posés : la langue est fixée à `fr`
(`WHISPER_LANG`), ce qui supprime la passe de détection, et le faisceau est à 1
(`WHISPER_BEAM`), le plus rapide. `WHISPER_BEAM=5` améliore un peu la
transcription et coûte du temps.

Sur la machine à GPU (T1000), `WHISPER_MODEL=large-v3 WHISPER_DEVICE=cuda
WHISPER_COMPUTE=float16` donne à la fois plus de vitesse et plus de précision :
c'est la bonne configuration pour la démonstration finale.

## Les deux chemins vers Hermes

**`gateway`** passe par l'agent Hermes, profil `pepper`. C'est le chemin de
`/api/hermes`. Le ticket n'est pris qu'à la connexion, gardée ouverte ensuite.

**`rapide`** appelle directement le fournisseur configuré dans Hermes
(`~/.hermes/config.yaml` et `~/.hermes/.env`). C'est le chemin par défaut de
`/api/pepper`, et le secours de `/api/hermes` : la réponse porte alors
`"mode": "rapide"` et `erreur` en donne la raison.

Les deux se valent en vitesse. `HERMES_MODE_PEPPER=gateway` fait passer le robot
par l'agent, ou le champ `mode` pour une seule requête.

Il n'y a pas de mode `hermes -z` : il contourne les approbations et donne à
l'agent le terminal du poste. Une version antérieure l'acceptait (`mode=agent`) :
ne pas la lancer sur un réseau partagé.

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
| `"connecte": false`, ou `"mode": "rapide"` sur `/api/hermes` | `hermes gateway status`, et le profil `pepper` existe-t-il ? |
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
| `HERMES_MODE_PEPPER` | `rapide` | chemin de `/api/pepper` : `rapide` ou `gateway` |
| `HERMES_PROFIL` | `pepper` | profil Hermes du gateway, sans outils |
| `HERMES_TIMEOUT_GATEWAY` | `15` | secondes avant de passer au secours |
| `HERMES_MAX_TOURS` | `8` | tours gardés en mémoire par session |
| `HERMES_TTL_SESSION` | `1800` | secondes avant oubli d'une session |
| `HERMES_MAX_TOKENS` | `200` | longueur maximale de la réponse |
| `HERMES_RAISONNEMENT` | `none` | `auto` pour laisser le modèle réfléchir, plus lent |
| `HERMES_TIMEOUT` | `12` | secondes avant repli, mode rapide |
| `HERMES_CONSIGNE` | voir le code | consigne du chemin direct (gateway : `SOUL.md` du profil) |
| `HERMES_REPLI` | « Désolé, je n'ai pas bien entendu… » | phrase dite en cas de panne |
| `AUDIO_TAILLE_MAX` | 25 Mo | au-delà, le fichier est refusé |

La clé d'API n'est pas listée ici : elle est lue dans `~/.hermes/.env`, déposée
par `install-hermes.sh`, en `chmod 600`, et n'est jamais versionnée.

## Ce qui reste à faire

- [ ] trancher le port 5001 avec Maxence, et remplacer les deux boîtes du POC
      (Whisper puis Ollama) par un seul appel à `/api/pepper`
- [ ] brancher les skills de `serveur/skills/` sur le profil `pepper`, après avoir
      ajouté une authentification à l'API
- [ ] journaliser les tours de dialogue (`POST /api/evenement`, UC04 et UC32)
- [ ] mesurer la latence sur la machine à GPU, avec `large-v3`
