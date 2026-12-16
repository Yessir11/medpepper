#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# install-hermes.sh — installe Hermes Agent et prépare le poste « projet Pepper »
#
# Cible : EndeavourOS / Arch Linux, 16 Go de RAM, session graphique X11.
#
# Enchaînement :
#   1. vérifications (Arch, RAM, disque, session graphique)
#   2. paquets système (git, curl, node, ffmpeg, outils X11 utilisés par le lanceur)
#   3. Hermes Agent via l'installeur officiel (non interactif + service gateway)
#   4. configuration Hermes du projet (backend terminal local, modèle DeepSeek)
#   5. clé API DEEPSEEK_API_KEY dans ~/.hermes/.env (jamais dans le dépôt)
#   6. clone de github.com/Yessir11/medpepper dans <projet>/medpepper
#   7. lanceur lancer-hermes-choregraphe.sh + skill pepper-naoqi-ops + projet
#   8. vérifications finales et récapitulatif
#
# Usage :
#   ./install-hermes.sh
#   ./install-hermes.sh --project-dir /chemin/vers/projet-pepper-agent
#   ./install-hermes.sh --check                 # diagnostic, ne modifie rien
#   DEEPSEEK_API_KEY=... ./install-hermes.sh    # clé sans prompt interactif
#   ./install-hermes.sh --with-serveur          # + venv Python du lot serveur
#   ./install-hermes.sh --help
# ---------------------------------------------------------------------------
set -euo pipefail

PROJECT_DIR="${HOME}/Documents/src/projet-pepper-agent"
REPO_URL="https://github.com/Yessir11/medpepper.git"
HERMES_INSTALLER_URL="https://hermes-agent.nousresearch.com/install.sh"
HERMES_MODEL="deepseek-flash"
HERMES_PROVIDER="deepseek"
HERMES_BASE_URL="https://api.deepseek.com/v1"
CHOREGRAPHE_BIN="/opt/Softbank Robotics/Choregraphe Suite 2.5/bin/choregraphe-bin"

DO_CHECK=0
DO_GATEWAY=1
DO_SERVEUR=0
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
export HERMES_HOME

# ---------------------------------------------------------------------------
# affichage
# ---------------------------------------------------------------------------
if [ -t 1 ]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'
  C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'
else
  C_RESET=""; C_BOLD=""; C_GREEN=""; C_YELLOW=""; C_RED=""
fi
ok()   { printf '%s ok %s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%swarn%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
err()  { printf '%sfail%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()  { err "$*"; exit 1; }
step() { printf '\n%s==> %s%s\n' "$C_BOLD" "$*" "$C_RESET"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --project-dir)
      [ $# -ge 2 ] || die "--project-dir attend un chemin"
      PROJECT_DIR="$2"; shift ;;
    --repo-url)
      [ $# -ge 2 ] || die "--repo-url attend une URL"
      REPO_URL="$2"; shift ;;
    --check|--dry-run) DO_CHECK=1 ;;
    --no-gateway)      DO_GATEWAY=0 ;;
    --with-serveur)    DO_SERVEUR=1 ;;
    -h|--help)         sed -n '2,30p' "$0"; exit 0 ;;
    *) die "option inconnue : $1 (voir --help)" ;;
  esac
  shift
done

TMP_INSTALLER=""
cleanup() { if [ -n "$TMP_INSTALLER" ]; then rm -f "$TMP_INSTALLER"; fi; }
trap cleanup EXIT

as_root() {
  if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

pkg_installed() { pacman -Qq "$1" >/dev/null 2>&1; }

# Écrit (ou remplace) KEY=VALUE dans un fichier .env sans afficher la valeur.
write_env_key() {
  local file="$1" key="$2" val="$3"
  touch "$file"
  chmod 600 "$file"
  python3 - "$file" "$key" "$val" <<'PY'
import sys
path, key, val = sys.argv[1:4]
lines = open(path, encoding="utf-8").read().splitlines()
out, done = [], False
for line in lines:
    if line.startswith(key + "="):
        out.append(f"{key}={val}")
        done = True
    else:
        out.append(line)
if not done:
    out.append(f"{key}={val}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}

# ---------------------------------------------------------------------------
step "1/8  vérifications préalables"
# ---------------------------------------------------------------------------
[ "$(id -u)" -eq 0 ] && die "ne pas lancer ce script en root : Hermes s'installe dans le HOME de l'utilisateur"
command -v pacman >/dev/null 2>&1 || die "pacman introuvable : ce script cible EndeavourOS / Arch Linux"

if [ -r /etc/os-release ]; then
  OS_NAME="$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-inconnu}")"
  OS_LIKE="$(. /etc/os-release && printf '%s %s' "${ID:-}" "${ID_LIKE:-}")"
  ok "système : $OS_NAME"
  case "$OS_LIKE" in
    *arch*|*endeavouros*) ;;
    *) warn "distribution non Arch : les paquets pacman peuvent différer" ;;
  esac
fi

MEM_KB="$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
MEM_GIB=$(( MEM_KB / 1048576 ))
if [ "$MEM_GIB" -lt 7 ]; then
  warn "RAM détectée : ${MEM_GIB} Go — Hermes + navigateur peuvent manquer de mémoire (cible : 16 Go)"
else
  ok "RAM : ${MEM_GIB} Go"
fi

DISK_KB="$(df -Pk "$HOME" | awk 'NR==2{print $4}')"
DISK_GIB=$(( DISK_KB / 1048576 ))
if [ "$DISK_GIB" -lt 10 ]; then
  warn "espace libre dans $HOME : ${DISK_GIB} Go — prévoir ~10 Go (dépôt, Hermes, navigateur)"
else
  ok "espace libre dans \$HOME : ${DISK_GIB} Go"
fi

if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  warn "aucune session graphique détectée (SSH ?) : Choregraphe et computer_use ont besoin d'un écran local"
else
  ok "session graphique : DISPLAY=${DISPLAY:-absent} WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-absent}"
fi

if command -v sudo >/dev/null 2>&1; then
  ok "sudo disponible"
else
  warn "sudo absent : les paquets système devront déjà être installés"
fi

# ---------------------------------------------------------------------------
step "2/8  paquets système"
# ---------------------------------------------------------------------------
PACKAGES=(
  git curl base-devel
  python nodejs npm
  ripgrep jq unzip ffmpeg
  xorg-xdpyinfo xorg-xwininfo xorg-xauth
)

if [ "$DO_CHECK" = 1 ]; then
  MISSING=()
  for p in "${PACKAGES[@]}"; do
    pkg_installed "$p" || MISSING+=("$p")
  done
  if [ ${#MISSING[@]} -eq 0 ]; then
    ok "tous les paquets système sont présents"
  else
    warn "paquets manquants : ${MISSING[*]}"
  fi
else
  MISSING=()
  for p in "${PACKAGES[@]}"; do
    pkg_installed "$p" || MISSING+=("$p")
  done
  if [ ${#MISSING[@]} -eq 0 ]; then
    ok "paquets système déjà présents"
  else
    if [ "$(id -u)" -ne 0 ]; then
      sudo -v || die "sudo a échoué"
    fi
    ok "installation des paquets manquants : ${MISSING[*]}"
    if ! as_root pacman -S --needed --noconfirm "${MISSING[@]}"; then
      die "pacman a échoué — lance d'abord 'sudo pacman -Syu', puis relance ce script"
    fi
  fi
fi

# ---------------------------------------------------------------------------
step "3/8  Hermes Agent (installeur officiel)"
# ---------------------------------------------------------------------------
export PATH="$HOME/.local/bin:$PATH"
if command -v hermes >/dev/null 2>&1; then
  ok "Hermes déjà installé : $(hermes --version 2>/dev/null | head -1)"
  ok "pour mettre à jour plus tard : hermes update"
elif [ "$DO_CHECK" = 1 ]; then
  warn "Hermes non installé (l'installeur officiel serait téléchargé et lancé)"
else
  TMP_INSTALLER="$(mktemp "${TMPDIR:-/tmp}/hermes-install.XXXXXX.sh")"
  if ! curl -fsSL "$HERMES_INSTALLER_URL" -o "$TMP_INSTALLER"; then
    die "téléchargement de l'installeur Hermes impossible ($HERMES_INSTALLER_URL)"
  fi
  INSTALLER_ARGS=(--non-interactive)
  if [ "$DO_GATEWAY" = 1 ]; then
    INSTALLER_ARGS+=(--install-gateway-service)
  else
    INSTALLER_ARGS+=(--no-gateway-service)
  fi
  ok "lancement de l'installeur Hermes (${INSTALLER_ARGS[*]}) — log : $HERMES_HOME/logs/install.log"
  if ! bash "$TMP_INSTALLER" "${INSTALLER_ARGS[@]}"; then
    die "l'installeur Hermes a échoué — voir $HERMES_HOME/logs/install.log"
  fi
  export PATH="$HOME/.local/bin:$PATH"
  hash -r 2>/dev/null || true
fi

if command -v hermes >/dev/null 2>&1; then
  ok "commande hermes : $(command -v hermes)"
else
  [ "$DO_CHECK" = 1 ] || die "hermes introuvable après installation (PATH ? ~/.local/bin)"
fi

# ---------------------------------------------------------------------------
step "4/8  configuration Hermes du projet"
# ---------------------------------------------------------------------------
set_cfg() {
  if ! hermes config set "$1" "$2" >/dev/null; then
    warn "hermes config set $1 $2 a échoué"
  fi
}

if [ "$DO_CHECK" = 1 ]; then
  if command -v hermes >/dev/null 2>&1; then
    ok "terminal.backend actuel : $(hermes config get terminal.backend 2>/dev/null | tail -1)"
    ok "model.default actuel    : $(hermes config get model.default 2>/dev/null | tail -1)"
    ok "model.provider actuel   : $(hermes config get model.provider 2>/dev/null | tail -1)"
  else
    warn "Hermes absent : configuration non vérifiable"
  fi
else
  if command -v hermes >/dev/null 2>&1; then
    # backend local obligatoire : en docker les outils n'ont ni X11 ni accès robot
    set_cfg terminal.backend "local"
    set_cfg terminal.cwd "."
    set_cfg model.provider "$HERMES_PROVIDER"
    set_cfg model.default "$HERMES_MODEL"
    set_cfg model.base_url "$HERMES_BASE_URL"
    ok "configuration appliquée : terminal.backend=local, ${HERMES_PROVIDER}/${HERMES_MODEL}"
  fi
fi

# ---------------------------------------------------------------------------
step "5/8  clé API DeepSeek"
# ---------------------------------------------------------------------------
ENV_FILE="$HERMES_HOME/.env"
KEY_OK=0
if [ -n "${DEEPSEEK_API_KEY:-}" ]; then
  if [ "$DO_CHECK" = 1 ]; then
    ok "DEEPSEEK_API_KEY fournie dans l'environnement"
  else
    write_env_key "$ENV_FILE" DEEPSEEK_API_KEY "$DEEPSEEK_API_KEY"
    ok "DEEPSEEK_API_KEY enregistrée dans $ENV_FILE (chmod 600)"
  fi
  KEY_OK=1
elif [ -f "$ENV_FILE" ] && grep -qE '^DEEPSEEK_API_KEY=.*[^[:space:]]' "$ENV_FILE"; then
  ok "DEEPSEEK_API_KEY déjà présente dans $ENV_FILE"
  KEY_OK=1
fi

if [ "$KEY_OK" = 0 ]; then
  if [ "$DO_CHECK" = 1 ]; then
    warn "DEEPSEEK_API_KEY absente (à mettre dans $ENV_FILE)"
  elif [ -t 0 ]; then
    read -rsp "Clé API DeepSeek (https://platform.deepseek.com/api_keys, Entrée pour plus tard) : " USER_KEY
    printf '\n'
    if [ -n "${USER_KEY:-}" ]; then
      write_env_key "$ENV_FILE" DEEPSEEK_API_KEY "$USER_KEY"
      unset USER_KEY
      ok "clé enregistrée dans $ENV_FILE (chmod 600)"
      KEY_OK=1
    else
      warn "clé non saisie : Hermes ne pourra pas appeler DeepSeek tant qu'elle manque"
    fi
  else
    warn "pas de terminal interactif : ajoute DEEPSEEK_API_KEY=... dans $ENV_FILE"
  fi
fi

# ---------------------------------------------------------------------------
step "6/8  dépôt medpepper et dossier du projet"
# ---------------------------------------------------------------------------
PROJECT_DIR="${PROJECT_DIR%/}"

if [ "$DO_CHECK" = 1 ]; then
  if [ -d "$PROJECT_DIR/medpepper/.git" ]; then
    ok "dépôt déjà cloné : $PROJECT_DIR/medpepper ($(git -C "$PROJECT_DIR/medpepper" log -1 --format='%h %s' 2>/dev/null))"
  elif [ -e "$PROJECT_DIR/medpepper" ]; then
    warn "$PROJECT_DIR/medpepper existe mais n'est pas un dépôt git"
  else
    warn "dépôt absent : serait cloné dans $PROJECT_DIR/medpepper depuis $REPO_URL"
  fi
else
  mkdir -p "$PROJECT_DIR"
  if [ -d "$PROJECT_DIR/medpepper/.git" ]; then
    if git -C "$PROJECT_DIR/medpepper" pull --ff-only >/dev/null 2>&1; then
      ok "dépôt medpepper mis à jour ($(git -C "$PROJECT_DIR/medpepper" log -1 --format='%h' 2>/dev/null))"
    else
      warn "pull de $PROJECT_DIR/medpepper impossible (modifications locales ?) — dépôt laissé tel quel"
    fi
  elif [ -e "$PROJECT_DIR/medpepper" ]; then
    warn "$PROJECT_DIR/medpepper existe mais n'est pas un dépôt git — laissé tel quel"
  else
    if ! git clone "$REPO_URL" "$PROJECT_DIR/medpepper"; then
      die "clone de $REPO_URL impossible (réseau ? accès au dépôt ?)"
    fi
    ok "dépôt cloné : $PROJECT_DIR/medpepper"
  fi
fi

# ---------------------------------------------------------------------------
step "7/8  lanceur Hermes, skill Pepper et projet Hermes"
# ---------------------------------------------------------------------------
REPO_HERMES_DIR="$PROJECT_DIR/medpepper/hermes"
LAUNCHER_SRC="$REPO_HERMES_DIR/lancer-hermes-choregraphe.sh"
LAUNCHER_DST="$PROJECT_DIR/lancer-hermes-choregraphe.sh"
SKILL_SRC="$REPO_HERMES_DIR/skills/pepper-naoqi-ops"
SKILL_DST="$HERMES_HOME/skills/robotics/pepper-naoqi-ops"

if [ "$DO_CHECK" = 1 ]; then
  [ -f "$LAUNCHER_SRC" ] && ok "lanceur disponible dans le dépôt" || warn "lanceur absent de $REPO_HERMES_DIR"
  [ -d "$SKILL_SRC" ] && ok "skill pepper-naoqi-ops disponible dans le dépôt" || warn "skill absent de $REPO_HERMES_DIR"
  [ -x "$LAUNCHER_DST" ] && ok "lanceur déjà installé : $LAUNCHER_DST" || warn "lanceur pas encore installé dans $PROJECT_DIR"
else
  if [ -f "$LAUNCHER_SRC" ]; then
    install -m 0755 "$LAUNCHER_SRC" "$LAUNCHER_DST"
    ok "lanceur installé : $LAUNCHER_DST"
  else
    warn "lanceur absent du dépôt ($LAUNCHER_SRC) — étape ignorée"
  fi

  if [ -d "$SKILL_SRC" ]; then
    mkdir -p "$(dirname "$SKILL_DST")"
    rm -rf "$SKILL_DST"
    cp -R "$SKILL_SRC" "$SKILL_DST"
    ok "skill Hermes installé : $SKILL_DST"
  else
    warn "skill Pepper absent du dépôt ($SKILL_SRC) — étape ignorée"
  fi

  if [ ! -f "$PROJECT_DIR/README.md" ]; then
    cat > "$PROJECT_DIR/README.md" <<'EOF'
# projet-pepper-agent

Poste de travail Pepper (AMS projet 1). Le dépôt complet est dans `medpepper/` :

- `medpepper/serveur/` — API FastAPI, Whisper, skills Hermes
- `medpepper/poc-pepper/` — projet Choregraphe du POC
- `medpepper/hermes/` — installation et configuration de Hermes

Lancer Hermes avec Choregraphe : `./lancer-hermes-choregraphe.sh`
EOF
    ok "README du projet écrit : $PROJECT_DIR/README.md"
  fi

  if command -v hermes >/dev/null 2>&1; then
    if ! hermes project list 2>/dev/null | grep -qi 'pepper'; then
      if hermes project create "Pepper Med" "$PROJECT_DIR" --primary "$PROJECT_DIR/medpepper" \
           --description "AMS projet 1 — assistant vocal Pepper" --use >/dev/null 2>&1; then
        ok "projet Hermes « Pepper Med » créé"
      else
        warn "création du projet Hermes « Pepper Med » impossible (sans gravité)"
      fi
    else
      ok "projet Hermes « Pepper » déjà enregistré"
    fi
  fi
fi

if [ "$DO_SERVEUR" = 1 ] && [ "$DO_CHECK" = 0 ]; then
  step "option --with-serveur : environnement Python du lot serveur"
  SERVEUR_DIR="$PROJECT_DIR/medpepper/serveur"
  if [ -f "$SERVEUR_DIR/requirements.txt" ]; then
    if [ ! -x "$SERVEUR_DIR/.venv/bin/python" ]; then
      python3 -m venv "$SERVEUR_DIR/.venv"
    fi
    if "$SERVEUR_DIR/.venv/bin/pip" install --upgrade pip >/dev/null && \
       "$SERVEUR_DIR/.venv/bin/pip" install -r "$SERVEUR_DIR/requirements.txt"; then
      ok "venv serveur prêt : $SERVEUR_DIR/.venv (WHISPER_MODEL=small conseillé sur 16 Go sans GPU)"
    else
      warn "installation des dépendances du serveur incomplète (voir $SERVEUR_DIR/requirements.txt)"
    fi
  else
    warn "requirements.txt introuvable dans $SERVEUR_DIR"
  fi
fi

# ---------------------------------------------------------------------------
step "8/8  vérifications finales"
# ---------------------------------------------------------------------------
if command -v hermes >/dev/null 2>&1; then
  ok "$(hermes --version 2>/dev/null | head -1)"
  BACKEND="$(hermes config get terminal.backend 2>/dev/null | tail -1 | tr -d '[:space:]')"
  if [ "$BACKEND" = "local" ]; then
    ok "terminal.backend = local"
  elif [ "$BACKEND" = "docker" ]; then
    err "terminal.backend = docker : les outils n'auraient ni X11 ni accès au robot"
  elif [ -n "$BACKEND" ]; then
    warn "terminal.backend = $BACKEND (attendu : local)"
  fi
fi

if [ -x "$CHOREGRAPHE_BIN" ]; then
  ok "Choregraphe 2.5 présent"
else
  warn "Choregraphe 2.5 absent ($CHOREGRAPHE_BIN) — à installer manuellement, paquet propriétaire non automatisé"
fi

if [ "$DO_CHECK" = 1 ]; then
  printf '\n--check : aucune modification effectuée.\n'
  exit 0
fi

printf '\n%sInstallation terminée.%s\n' "$C_BOLD" "$C_RESET"
cat <<EOF
  Projet   : $PROJECT_DIR
  Dépôt    : $PROJECT_DIR/medpepper
  Lanceur  : $LAUNCHER_DST
  Hermes   : $(command -v hermes 2>/dev/null || echo 'introuvable')
  Config   : $HERMES_HOME/config.yaml
  Clé API  : $ENV_FILE (DEEPSEEK_API_KEY)

Étapes suivantes :
  1. Se connecter dans une session graphique X11 (Choregraphe exige X11 ; Wayland pur non suffisant).
  2. Vérifier l'affichage et Hermes : $LAUNCHER_DST --check
  3. Lancer Hermes + Choregraphe : $LAUNCHER_DST
  4. Robot Pepper à joindre (192.168.13.254) : même réseau, ports NAOqi 9559 et SSH 22.
EOF
