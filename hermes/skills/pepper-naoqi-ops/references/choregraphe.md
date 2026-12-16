# Choregraphe (2.5.x) as a GUI client of NAOqi

Choregraphe is a Qt front-end: it uploads a behaviour package to the connected
NAOqi and asks Autonomous Life for focus. Almost every "Play does nothing" ends
in one of three places — focus refused, no AL in the session, or the diagram
itself is not what you think it is. Decide which before changing anything.

## Project layout on disk (2.5.10)

```
<dir>/<name>.pml                  project file (XML)
<dir>/behavior_1/behavior.xar     the diagram  (PLAIN XML here, not a zip/tar)
<dir>/manifest.xml                install metadata
<dir>/translations/               i18n
```

Do not assume `.xar` is an archive: on 2.5.10 `file` reports `XML 1.0 document`.
`zipfile`/`tarfile` both raise, which is a format fact, not a corrupt save.

## Verify the diagram without trusting the canvas

Choregraphe does not always repaint after a synthetic drag, so a cable can exist
while the canvas still shows none. Read the saved XML instead:

```bash
/usr/bin/python3 - <<'EOF'
import re
s = open('/path/behavior_1/behavior.xar', encoding='utf-8', errors='replace').read()
print("Boxes:", re.findall(r'<Box\s+name="([^"]+)"', s))
for m in re.findall(r'<Link[^>]*>', s):
    print(m)
EOF
```

`id="-1"` / `id="0"` is the root box. A link with `outputowner="0"` comes out of
the root; `inputowner="0"` goes back to the diagram output. Root → box → output
is therefore two links referencing the box's id.

## Class A — focus refused (AL is alive)

"Play" runs, then:

> ALAutonomousLife::switchFocus failed. Your behavior
> `.lastUploadedChoregraphBehavior/behavior_1` will not run.

An upload happened; AL declined focus. See `autonomous-life-focus.md`.

## Class B — no AL in the client's session (AL never started)

▶ stays greyed, no dialog, and **no upload is produced**. Confirm from the
launcher's own stderr/log — these three lines together are conclusive:

```
[E] VirtualRobotPreferences: Could not find robot model template file
[I] con.connection: ALMemoryWatcher is not available, related features may be disabled.
[I] con.connection: ALAudioDevice is not available, related features may be disabled.
```

No `ALBehaviorManager` in the session means no upload and no play; `ALTextToSpeech`
missing means a `Say` box could never speak anyway (a VM with no audio device is a
common trigger). Fix the session (connect the real robot, or repair the embedded
one) — chasing `ALAutonomousLife` here wastes the debugging session.

Sanity check either way: `find / -maxdepth 8 -name '.lastUploaded*' 2>/dev/null`.
No result after a Play attempt = nothing was ever uploaded.

## Read the box scripts — the POC's real contract

Every Python box's source is inline in the `.xar`, inside `<script><content><![CDATA[…]]>`. Unescape and read it and you get, without asking anyone: the URL and port the robot calls, the HTTP encoding it uses, and the exact JSON it expects back.

```bash
/usr/bin/python3 - <<'EOF'
import re, html
s = html.unescape(open('behavior_1/behavior.xar', encoding='utf-8').read())
for m in re.finditer(r'<script[^>]*>(.*?)</script>', s, re.S):
    code = m.group(1).replace('<content><![CDATA[', '').replace(']]></content>', '').strip()
    if code:
        print('----'); print(code[:1200])
EOF
```

Expect the box Python to be **2.7 stdlib only** (`urllib2`, `qi`, hand-built `multipart/form-data` with a random boundary). That is a design constraint on any API meant to replace the POC's server: accept a plain multipart POST and answer with a small JSON object — no streaming, no `requests`, no typed client the robot would have to install. Keep the POC's own field names (`results[0].transcript` style) so the behaviour does not have to change on day one.

Watch for two servers called from the robot, not one: a POC often hits a transcription service and then a separate LLM endpoint directly. In the target architecture the LLM call usually moves server-side (the robot asks one API), which is a decision to state explicitly — it changes who logs, who decides and what the comparative evaluation measures.

## Driving the window from a shell on the same machine

```bash
ps aux | grep -E 'choregraphe|naoqi' | grep -v grep        # already running?
export DISPLAY=:0 XAUTHORITY=$HOME/.Xauthority
# launch it DETACHED — see the Python snippet below (`background=true` dies with the gateway)
xwininfo -root -children | grep -i choregraphe             # window + geometry
```

Launch it **detached**, never with `terminal(background=true)`: a GUI started that
way is a child of the Hermes gateway and disappears the moment the gateway restarts
(which is exactly what you do to give `computer_use` a DISPLAY). Python:

```bash
/usr/bin/python3 - <<'EOF'
import os, subprocess
p = subprocess.Popen(["./choregraphe_launcher"],
                     cwd="/opt/Softbank Robotics/Choregraphe Suite 2.5/bin",
                     env=dict(os.environ, DISPLAY=":0",
                              XAUTHORITY=os.path.expanduser("~/.Xauthority")),
                     start_new_session=True, close_fds=True,
                     stdout=open("/tmp/choregraphe.log", "w"), stderr=subprocess.STDOUT)
print("pid", p.pid)
EOF
```

Redirect the log for a reason: it is where the Class B evidence above appears.

On the `e-mc127-11` box the whole preflight is scripted:
`~/Documents/src/projet-pepper-agent/lancer-hermes-choregraphe.sh` checks X11, the
`local` terminal backend and the gateway's DISPLAY, launches Choregraphe detached,
then execs the TUI (`--check` / `--no-gui` / `--no-tui` / `--yes`). Detection must
use `pgrep -x`, never `pgrep -f`: with `-f` the pattern appears in the calling
shell's own command line and the script reports Choregraphe as already running.

Element indices vs coordinates inside this app: Play/Stop, the panels, the Inspector
fields and the library tree are exposed in the AX tree, so `computer_use(element=N)`
works; the **menu bar** (File/Edit/Connection/View) and the **diagram canvas and its
ports** are not — drive those with `x11_gui.py` coordinates.

Then use the X11 recipes in the `computer-use` skill (`scripts/x11_gui.py`).
Dialog-specific gotchas that cost real time:

- Every Choregraphe dialog/menu is a **separate top-level window**; capture the
  root window to see them, and `xprop -root _NET_ACTIVE_WINDOW` to find a modal
  that is eating your clicks.
- The `Save project as` dialog's **Create in** field has a path completer: long
  absolute paths get truncated at an early segment and the Save button stays
  greyed. Type a short path (`/tmp`) or fill it segment by segment, and re-capture
  before clicking Save. Accept/Cancel are at the bottom-right; confirm the button
  is enabled before clicking.
- Library tree: clicking a category row only *selects* it; expanding needs the
  triangle (or `Right` on the keyboard after selecting). Prefer keyboard
  navigation (`Right`, `Down`) over hunting pixel coordinates.
- A new project opens with an empty canvas and connects to the **virtual robot**,
  not the project you had open before — relaunching does not restore it, so reopen
  the saved project explicitly after an interrupted session.
- Minimal diagram by hand: library `Speech > Creation > Say`, drag it onto the
  canvas, then drag root's output to the Say box's `▶` input, then Say's output to
  the diagram output. The port hit area is ~10 px: capture the canvas, upscale the
  region 2–4× and read the port centre off the zoom before aiming. A drop with no
  visible result may still have applied — click empty canvas to force a repaint
  before repeating it.
