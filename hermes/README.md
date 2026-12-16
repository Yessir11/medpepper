# Lot Hermes — installation et configuration du poste

Hermes Agent est l'agent IA côté serveur du projet MedPepper : il lit la base via
les skills (`serveur/skills/`) et produit les phrases que l'API renvoie au robot.
Ce dossier contient tout ce qu'il faut pour l'installer sur le poste de travail
(EndeavourOS / Arch Linux, 16 Go de RAM) et le brancher sur le dépôt.

## Contenu

| Fichier | Rôle |
|---|---|
| `install-hermes.sh` | installe Hermes + paquets système + configuration du projet |
| `lancer-hermes-choregraphe.sh` | lance Choregraphe puis Hermes TUI dans de bonnes conditions (X11, gateway avec DISPLAY) |
| `skills/pepper-naoqi-ops/` | skill Hermes pour piloter/déboguer Pepper (NAOqi, Choregraphe) |

## Installation

```bash
git clone https://github.com/Yessir11/medpepper.git
cd medpepper/hermes
./install-hermes.sh
```

Le script demande la clé API DeepSeek (ou la lit dans `DEEPSEEK_API_KEY`) et
l'écrit dans `~/.hermes/.env` (chmod 600). Elle n'est **jamais** versionnée.

Options :

```bash
./install-hermes.sh --check                    # diagnostic, ne modifie rien
./install-hermes.sh --project-dir /chemin/projet-pepper-agent
./install-hermes.sh --no-gateway               # sans service gateway systemd --user
./install-hermes.sh --with-serveur             # + venv Python du lot serveur
DEEPSEEK_API_KEY=... ./install-hermes.sh       # clé sans prompt
./install-hermes.sh --help
```

Par défaut le projet est préparé dans `~/Documents/src/projet-pepper-agent` :

```
projet-pepper-agent/
├── medpepper/                    # dépôt cloné (serveur/, poc-pepper/, hermes/)
├── lancer-hermes-choregraphe.sh  # copié depuis medpepper/hermes/
└── README.md
```

## Ce que fait `install-hermes.sh`

1. Vérifie Arch/EndeavourOS, RAM (cible 16 Go), espace disque (~10 Go libres), session graphique.
2. Installe les paquets pacman : `git`, `curl`, `base-devel`, `python`, `nodejs`, `npm`,
   `ripgrep`, `jq`, `unzip`, `ffmpeg`, `xorg-xdpyinfo`, `xorg-xwininfo`, `xorg-xauth`.
3. Installe Hermes avec l'installeur officiel
   (`https://hermes-agent.nousresearch.com/install.sh --non-interactive --install-gateway-service`),
   avec le navigateur et le pilote computer_use (cua-driver).
4. Configure Hermes : `terminal.backend=local`, `terminal.cwd=.`,
   `model.provider=deepseek`, `model.default=deepseek-flash`,
   `model.base_url=https://api.deepseek.com/v1`.
5. Enregistre `DEEPSEEK_API_KEY` dans `~/.hermes/.env`.
6. Clone `github.com/Yessir11/medpepper` dans `<projet>/medpepper` (ou `git pull --ff-only`).
7. Copie le lanceur, installe le skill `pepper-naoqi-ops` dans
   `~/.hermes/skills/robotics/` et crée le projet Hermes « Pepper Med ».
8. Vérifie `hermes --version`, `terminal.backend` et la présence de Choregraphe.

## Ce que le script ne fait pas

- **Choregraphe 2.5** : paquet propriétaire SoftBank, à installer manuellement dans
  `/opt/Softbank Robotics/Choregraphe Suite 2.5/`. Le lanceur vérifie sa présence.
- **Le robot Pepper** (192.168.13.254, NAOqi 9559, SSH 22) : doit être sur le même réseau.
- **Un LLM local** : inutile sur 16 Go, Hermes appelle DeepSeek via l'API.
  Whisper (`faster-whisper`, `WHISPER_MODEL=large-v3` sur GPU) tourne dans le lot serveur ;
  sur une machine 16 Go sans GPU, préférer `WHISPER_MODEL=small`
  (`--with-serveur` crée le venv du serveur).

## Lancer

```bash
~/Documents/src/projet-pepper-agent/lancer-hermes-choregraphe.sh --check   # preflight
~/Documents/src/projet-pepper-agent/lancer-hermes-choregraphe.sh           # Choregraphe + TUI
```

Choregraphe exige une session **X11** (Wayland pur non suffisant). Le script de
lancement redémarre `hermes-gateway.service` si le gateway a démarré sans `DISPLAY`,
car `computer_use` (cua-driver) est hébergé par le gateway.
