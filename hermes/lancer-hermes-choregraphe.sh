#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# lancer-hermes-choregraphe.sh
#
# Lance Hermes dans de bonnes conditions pour piloter Choregraphe par l'IA.
#
# Pourquoi ce script existe :
#   1. computer_use (cua-driver) est servi par le GATEWAY, pas par la TUI.
#      Si le gateway a demarre avant la session X, il n'a pas de DISPLAY et
#      repond "no DISPLAY is set" -> il faut le relancer APRES le login.
#   2. Choregraphe lance depuis le backend `terminal` de Hermes est un enfant
#      du gateway : il meurt a chaque redemarrage du gateway. On le lance donc
#      detache (setsid via start_new_session) pour qu'il survive.
#   3. Le backend terminal doit etre `local` : en `docker`, les outils tournent
#      dans un conteneur sans acces ni au X11 ni au robot.
#
# Usage :
#   ./lancer-hermes-choregraphe.sh              # preflight + Choregraphe + TUI
#   ./lancer-hermes-choregraphe.sh --check       # preflight seul, ne lance rien
#   ./lancer-hermes-choregraphe.sh --no-gui      # ne lance pas Choregraphe
#   ./lancer-hermes-choregraphe.sh --yes         # pas de confirmation interactive
#   ./lancer-hermes-choregraphe.sh -- -c "..."   # arguments passes a hermes
# ---------------------------------------------------------------------------
set -uo pipefail

CHOREGRAPHE_BIN="/opt/Softbank Robotics/Choregraphe Suite 2.5/bin"
CHOREGRAPHE_LAUNCHER="./choregraphe_launcher"
CHOREGRAPHE_LOG="/tmp/choregraphe-hermes.log"
GATEWAY_UNIT="hermes-gateway.service"
WAIT_WINDOW=45          # secondes d'attente max pour la fenetre Choregraphe
WAIT_GATEWAY=25         # secondes d'attente max apres restart du gateway

DO_CHECK=0
DO_GUI=1
DO_TUI=1
ASSUME_YES=0
HERMES_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --check)    DO_CHECK=1 ;;
    --no-gui)   DO_GUI=0 ;;
    --no-tui)   DO_TUI=0 ;;
    --yes|-y)   ASSUME_YES=1 ;;
    --)         shift; HERMES_ARGS=("$@"); break ;;
    -h|--help)  sed -n '2,30p' "$0"; exit 0 ;;
    *)          echo "option inconnue : $1 (voir --help)" >&2; exit 2 ;;
  esac
  shift
done

ok()   { printf '\033[32m ok \033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarn\033[0m %s\n' "$*"; }
err()  { printf '\033[31mfail\033[0m %s\n' "$*" >&2; }
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

ask() {
  [ "$ASSUME_YES" = 1 ] && return 0
  [ -t 0 ] || return 1          # pas de terminal interactif -> refus par defaut
  local r
  read -r -p "$1 [o/N] " r
  case "$r" in [oO][uU][iI]|[oO]|[yY][eE][sS]|[yY]) return 0 ;; *) return 1 ;; esac
}

FAILURES=0
fail() { err "$*"; FAILURES=$((FAILURES + 1)); }

# ---------------------------------------------------------------------------
step "1/5  environment X11"
# ---------------------------------------------------------------------------
export DISPLAY="${DISPLAY:-:0}"
if [ -z "${XAUTHORITY:-}" ] && [ -f "$HOME/.Xauthority" ]; then
  export XAUTHORITY="$HOME/.Xauthority"
fi

if ! command -v xdpyinfo >/dev/null 2>&1; then
  warn "xdpyinfo absent, verification de l'affichage impossible (on continue)"
elif xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
  RES="$(xdpyinfo -display "$DISPLAY" 2>/dev/null | awk '/dimensions:/{print $2; exit}')"
  ok "X11 joignable sur $DISPLAY (${RES:-resolution inconnue}), XAUTHORITY=${XAUTHORITY:-non defini}"
else
  fail "aucun serveur X joignable sur $DISPLAY — lance ce script depuis une session graphique XFCE, pas en SSH"
fi

# ---------------------------------------------------------------------------
step "2/5  backend terminal de Hermes"
# ---------------------------------------------------------------------------
if command -v hermes >/dev/null 2>&1; then
  BACKEND="$(hermes config get terminal.backend 2>/dev/null | tail -1 | tr -d '[:space:]')"
  if [ "$BACKEND" = "local" ]; then
    ok "terminal.backend = local"
  elif [ -z "$BACKEND" ]; then
    warn "lecture de terminal.backend impossible (hermes config get a echoue)"
  else
    fail "terminal.backend = '$BACKEND' : les outils tourneraient dans un conteneur sans X11 ni acces robot"
    warn "corrige avec : hermes config set terminal.backend local"
  fi
else
  fail "commande 'hermes' introuvable dans le PATH"
fi

# ---------------------------------------------------------------------------
step "3/5  gateway (c'est lui qui heberge computer_use)"
# ---------------------------------------------------------------------------
if systemctl --user is-active --quiet "$GATEWAY_UNIT" 2>/dev/null; then
  GW_PID="$(systemctl --user show -p MainPID --value "$GATEWAY_UNIT" 2>/dev/null)"
  GW_DISPLAY=""
  [ -n "${GW_PID:-}" ] && [ -r "/proc/$GW_PID/environ" ] && \
    GW_DISPLAY="$(tr '\0' '\n' < "/proc/$GW_PID/environ" | sed -n 's/^DISPLAY=//p' | head -1)"

  if [ -n "$GW_DISPLAY" ]; then
    ok "gateway actif (pid $GW_PID), DISPLAY=$GW_DISPLAY"
  else
    warn "gateway actif (pid ${GW_PID:-?}) mais SANS DISPLAY -> computer_use dira 'no DISPLAY is set'"
    if [ "$DO_CHECK" = 1 ]; then
      warn "en mode --check : pas de redemarrage (il couperait la session en cours)"
    elif ask "Redemarrer $GATEWAY_UNIT maintenant ? (coupe la session Hermes en cours)"; then
      if systemctl --user restart "$GATEWAY_UNIT"; then
        for _ in $(seq "$WAIT_GATEWAY"); do
          sleep 1
          systemctl --user is-active --quiet "$GATEWAY_UNIT" && break
        done
        GW_PID="$(systemctl --user show -p MainPID --value "$GATEWAY_UNIT" 2>/dev/null)"
        GW_DISPLAY="$(tr '\0' '\n' < "/proc/$GW_PID/environ" 2>/dev/null | sed -n 's/^DISPLAY=//p' | head -1)"
        if [ -n "$GW_DISPLAY" ]; then
          ok "gateway relance (pid $GW_PID), DISPLAY=$GW_DISPLAY"
        else
          fail "gateway relance mais toujours sans DISPLAY (le manager systemd n'a pas DISPLAY)"
          warn "essaie : systemctl --user set-environment DISPLAY=:0 XAUTHORITY=$HOME/.Xauthority puis relance ce script"
        fi
      else
        fail "systemctl --user restart $GATEWAY_UNIT a echoue"
      fi
    else
      warn "gateway laisse tel quel : computer_use restera aveugle (xctl.py par coordonnees fonctionnera quand meme)"
    fi
  fi
else
  warn "pas de $GATEWAY_UNIT actif (gateway lance autrement ?) — computer_use peut ne pas repondre"
fi

# ---------------------------------------------------------------------------
step "4/5  Choregraphe"
# ---------------------------------------------------------------------------
choregraphe_pids() {
  # -x : nom exact. JAMAIS -f : le pattern apparaitrait dans la ligne de commande
  # du shell appelant et le script se croirait deja lance (faux positif vecu).
  pgrep -x "choregraphe-bin|choregraphe_launcher" 2>/dev/null || true
}

if [ -n "$(choregraphe_pids)" ]; then
  CPID="$(choregraphe_pids | head -1)"
  ok "deja lance (pid $CPID)"
elif [ "$DO_GUI" = 0 ]; then
  warn "--no-gui : Choregraphe non lance"
elif [ ! -x "$CHOREGRAPHE_BIN/choregraphe-bin" ]; then
  fail "introuvable : $CHOREGRAPHE_BIN/choregraphe-bin"
else
  if [ "$DO_CHECK" = 1 ]; then
    ok "absent, mais il serait lance depuis $CHOREGRAPHE_BIN (log $CHOREGRAPHE_LOG)"
  else
    # Lancement DETACHE : sinon le process meurt avec le gateway.
    NEW_PID="$(/usr/bin/python3 - "$CHOREGRAPHE_BIN" "$CHOREGRAPHE_LAUNCHER" "$CHOREGRAPHE_LOG" <<'PY'
import os, subprocess, sys
bindir, launcher, logpath = sys.argv[1:4]
env = dict(os.environ)
env.setdefault("DISPLAY", ":0")
env.setdefault("XAUTHORITY", os.path.expanduser("~/.Xauthority"))
p = subprocess.Popen([launcher], cwd=bindir, env=env,
                     stdout=open(logpath, "w"), stderr=subprocess.STDOUT,
                     start_new_session=True, close_fds=True)
print(p.pid)
PY
)"
    if [ -n "${NEW_PID:-}" ]; then
      ok "lance en session detachee (pid $NEW_PID, survit aux redemarrages du gateway) — log : $CHOREGRAPHE_LOG"
      printf '     attente de la fenetre '
      WIN=""
      for _ in $(seq "$WAIT_WINDOW"); do
        sleep 1
        printf '.'
        if command -v xwininfo >/dev/null 2>&1; then
          WIN="$(xwininfo -root -children 2>/dev/null | grep -i 'choregraphe' | head -1)"
          [ -n "$WIN" ] && break
        elif [ -n "$(choregraphe_pids)" ]; then
          WIN="process detecte"
          break
        fi
      done
      printf '\n'
      if [ -n "$WIN" ]; then
        ok "fenetre disponible"
      else
        warn "toujours pas de fenetre apres ${WAIT_WINDOW}s — regarde $CHOREGRAPHE_LOG"
        grep -E "VirtualRobotPreferences|is not available" "$CHOREGRAPHE_LOG" 2>/dev/null | head -3
      fi
    else
      fail "le lancement de Choregraphe a echoue"
    fi
  fi
fi

# ---------------------------------------------------------------------------
step "5/5  bilan"
# ---------------------------------------------------------------------------
if [ "$FAILURES" -gt 0 ]; then
  err "$FAILURES probleme(s) bloquant(s) — corrige avant de lancer la TUI"
  [ "$DO_CHECK" = 1 ] && exit 1
  warn "on continue quand meme : les outils GUI risquent d'echouer"
else
  ok "conditions reunies"
fi

if [ "$DO_CHECK" = 1 ]; then
  printf '\n--check : rien n a ete lance.\n'
  exit 0
fi

if [ "$DO_TUI" = 0 ]; then
  printf '\n--no-tui : preparation terminee, Hermes n a pas ete lance.\n'
  exit 0
fi

printf '\n\033[1mLancement de Hermes TUI — rappels\033[0m\n'
cat <<'TIP'
  - Creation dans Choregraphe : boite depuis Speech > Creation, glisser sur le
    canvas, puis câbler root -> boite -> sortie (ports ~10 px, viser le centre
    lu sur un zoom 2-4x). Verifier ensuite le XML sauvegarde, pas les pixels.
  - Ouvertures de projet : Choregraphe ne restaure PAS le dernier projet, il
    ouvre un projet vide connecte au robot virtuel.
  - Play grise = robot virtuel sans services AL (log du launcher), pas un
    probleme de focus : voir le skill pepper-naoqi-ops, Regle 4.
TIP

cd "$HOME" || true
exec hermes --tui "${HERMES_ARGS[@]}"
