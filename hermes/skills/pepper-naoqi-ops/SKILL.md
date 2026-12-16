---
name: pepper-naoqi-ops
description: "Use when driving or debugging SoftBank Pepper (NAOqi)."
version: 1.1.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [pepper, naoqi, softbank, aldebaran, choregraphe, qisdk, ros, humanoid, robotics]
    related_skills: [hermes-agent, systematic-debugging]
---

# Pepper / NAOqi operations

Working with a SoftBank Robotics Pepper (or NAO): connecting to it, running behaviours, debugging why a behaviour refuses to start, and deciding how a Hermes agent should drive it.

## When to Use

- The user mentions Pepper, NAO, NAOqi, Choregraphe, QiSDK, SoftBank Robotics, or a robot at a `192.168.x.x` address they want to control.
- A Choregraphe behaviour will not start ("switchFocus failed", "will not run"), or a tablet/image box fails on the robot.
- Choosing between a ROS bridge, a NAOqi SDK sidecar, and SSH `qicli` for an agent integration.
- Auditing whether the Hermes catalog already has something for this platform.

## Rule 0 — establish the OS version before proposing anything

**2.5 and 2.9 are different products with different toolchains.** Every other recommendation in this skill is conditional on this answer, so get it first: Choregraphe's connection dialog, the tablet's Settings → About, or the version string the robot reports.

| | NAOqi 2.5 | NAOqi 2.9 |
|---|---|---|
| Brain | on the robot | on the Android tablet |
| Official tooling | Choregraphe, Python 2.7 / C++ NAOqi SDK (`ALProxy`) | QiSDK (Android/Java), `qicli` / `qi` over SSH on the robot |
| Choregraphe | supported | **not compatible** (SoftBank FAQ: "Choregraphe and settings webpage are not compatible with NAOqi 2.9") |
| Autonomy | Autonomous Life runs at idle, behaviours take focus | no idle Autonomous Life; the running tablet app owns focus |
| API surface | ~1000 APIs, sensors and actuators | ~20 high-level APIs |

Never propose the Python `pynaoqi` SDK for a 2.9 robot, and never promise Choregraphe "Play" will work against it.

## Rule 1 — Hermes → Pepper integration paths (in this order)

1. **ROS bridge** (cleanest, reuses an existing Hermes plugin): `naoqi_driver` exposes Pepper as a ROS/ROS 2 node (0.6.0+ added NAOqi 2.9 support; **audio is disabled**), then rosbridge in front of it, then the `hermes-ros` plugin (topics, odom, camera frames, drive, e-stop, safety interlock). `ros2-console` is the read-only variant over SSH.
2. **HTTP/Python-3 shim**: a Python 2.7 NAOqi sidecar that speaks to the robot and exposes HTTP (PepperBox-style, or a hand-written Flask shim). Hermes stays Python 3 and calls the shim — do not try to import the 2.7 SDK into the Hermes process.
3. **SSH + `qicli`** (2.9-friendly, no install on the robot): `ssh nao@<robot-ip>` then `qicli call <Service>.<method> args`. Wrap it in a skill with an explicit allowlist of services/methods and speed/duration caps before letting an agent drive motion unattended.

The Hermes marketplace has no Pepper/NAOqi skill: the robotics skills there target NVIDIA Isaac / FoundationPose / Jetson workflows. Plan on writing the thin integration yourself rather than shopping the catalog (the `hermes-agent` skill's marketplace-discovery reference covers how to prove that before saying so).

Motion safety: any path that can move the robot needs an e-stop the agent cannot clear itself, speed limits below the plugin defaults for indoor use, and a human within reach for first runs.

## Rule 2 — "switchFocus failed" = focus refused, not a broken diagram

Error shape: *"ALAutonomousLife::switchFocus failed. Your behavior .lastUploadedChoregraphBehavior/behavior_1 will not run."* Choregraphe uploaded the temporary behaviour fine; Autonomous Life declined to give it focus. The diagram, the boxes, and the packaging are innocent. Work the causes in this order — full state matrix and command sequence in `references/autonomous-life-focus.md`.

1. **Version**: 2.9 → the tablet app holds focus, no idle AL; stop the app or move to QiSDK, don't debug Choregraphe further.
2. **Current state / focused activity / running behaviours** (`qicli call ALAutonomousLife.getState`, `.focusedActivity`, `ALBehaviorManager.getRunningBehaviors`) — a leftover interactive activity blocking focus is the most common 2.5 cause.
3. **Behaviour Nature vs Life state**: a `Solitary` behaviour while AL is `interactive` calls `switchFocus` and is refused by design. Set Nature = Interactive, or put AL in `disabled` so Choregraphe uses `startBehavior` and focus stops mattering.
4. **`safeguard` state or rest position**: both silently block all focus. Stand the robot up, wake it (`ALMotion.wakeUp`), then retry.
5. Only then read the log (`Show Details…` / View → Log) — it names the actual blocking state.

Pitfall that costs a round trip: `setState` refuses a direct `interactive → solitary`. Go `disabled` first (`setState disabled` also calls `stopAll()` and clears the blocker), then `solitary`.

## Rule 3 — diagnose with the robot's own services, not with guesses

Before editing a project, ask the robot what it thinks: state, focused activity, running behaviours, and `ALBehaviorManager` behaviour list. A behaviour that shows up as running for a moment and exits immediately is a code/diagram problem (look for the box that logged the failure). A behaviour that never appears at all splits two ways: an upload happened and focus was refused (Rule 2), or nothing was ever uploaded because the session has no AL (Rule 4) — check for the uploaded package before blaming focus. Keeping those apart is most of the debugging.

## Rule 4 — Choregraphe's "Play" can also be dead for a reason that is not focus

Choregraphe 2.5 is a Qt client of NAOqi; two unrelated failures look similar from
the outside and must be separated **before** touching Autonomous Life:

| Symptom | What it is | How to prove it |
|---|---|---|
| Play starts, then `switchFocus failed` dialog | focus refused by AL | Rule 2 |
| ▶ button greyed, nothing happens, no dialog | the client's own robot session has **no AL services** | no upload occurred, and the launcher log names the missing services |

The proof that settles it: an attempted Play leaves a temporary behaviour on the
robot. If no `.lastUploadedChoregraphBehavior` (or equivalent) exists anywhere and
the log shows `ALMemoryWatcher is not available` / `ALAudioDevice is not
available` / `Could not find robot model template file`, the session is crippled —
no `ALBehaviorManager`, so nothing can be uploaded or played. That is a client/
install problem: reconnect to the real robot or fix the embedded one; do not go
chasing `ALAutonomousLife`.

Verify a diagram from the **saved project XML**, not from pixels: in 2.5.10
`behavior_1/behavior.xar` is a plain XML document listing `<Box name=...>` and
`<Link inputowner=... outputowner=...>` (id `0`/`-1` = root). That is a stronger
statement that "root → Say → output" is wired than any screenshot, and it still
works when the GUI canvas fails to repaint after a drag.

Layout, log strings and the exact verification snippet: `references/choregraphe.md`.

## Rule 5 — the voice round trip is already half-built on the robot

- **Do not plan to embed a TTS.** `ALTextToSpeech` (Acapela) already runs on the robot, offline, FR/EN, and `ALAnimatedSpeech` adds gestures to the same call. If the voice itself is the problem, synthesise on the server (Piper / XTTS) and play the file with `ALAudioPlayer` — the sound still comes out of the robot, but no model runs on it.
- **Recording:** the stock Choregraphe *Record* box calls `ALAudioDevice.startMicrophonesRecording(path)` and appends the extension itself — `.ogg` only when the microphone parameter is `Front head microphone only (.ogg)`, `.wav` otherwise. So "the spec says OGG but the file is a WAV" is a box parameter, not a code bug; look there before rewriting anything. Pull the file with `scp`/SFTP over SSH (account `nao`) rather than streaming: live audio subscription needs the Python 2.7 SDK, which is a dead end from a Python 3 host.
- **Transcription:** faster-whisper reads OGG/Opus directly, so there is no conversion step between the robot's file and inference; an 8 GB GPU runs `large-v3` in int8 comfortably.
- **Split the work:** the robot records, displays and speaks; every decision (what to say, which question next) belongs to the server. That keeps the robot replaceable and the dialogue auditable, and it means a robot-side failure never loses the record of the conversation.
- **Read the existing boxes before designing the server side.** A POC behaviour already fixes the contract: endpoint, port, request encoding and response shape are in the box code, which sits inline in `behavior.xar`. Matching what the robot already sends beats inventing a cleaner format and then asking the robot owner to rewrite his diagram. Snippet in `references/choregraphe.md`.

## Reference

- `references/autonomous-life-focus.md` — state × Nature decision table, the `qicli` diagnostic/fix sequence, safeguard and tablet-app specifics, and the 2.9 wording to quote back to the user.
- `references/choregraphe.md` — project layout, the two "Play does nothing" classes with their log lines, verifying links from `behavior.xar`, and driving the GUI from a headless shell.
