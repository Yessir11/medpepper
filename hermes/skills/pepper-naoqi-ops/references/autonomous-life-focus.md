# Autonomous Life focus — decision table and command sequence

Why a behaviour does not start on a NAOqi 2.5 robot even though Choregraphe uploaded and packaged it correctly.

## How Choregraphe launches a behaviour

On **Play**, Choregraphe picks one of two calls based on the behaviour's **Nature** and the current **Life state**:

| Life state | No nature | Solitary Nature | Interactive Nature |
|---|---|---|---|
| disabled | startBehavior | startBehavior | startBehavior |
| solitary | startBehavior | **switchFocus** | **switchFocus** |
| interactive | startBehavior | **switchFocus** ⚠ | **switchFocus** |

⚠ Calling `switchFocus` for a Solitary activity while in the Interactive state will not start the activity — this is the documented cause of a `switchFocus failed` dialog with a perfectly valid project.

`switchFocus` also fails when Autonomous Life has no focus to give: state `safeguard`, rest position, or another interactive activity that will not release focus. The activity name it receives is the temporary package `.<something>ChoregrapheBehavior<N>/behavior_1`, which is normal and not a sign of a bad upload.

## Diagnostic sequence (SSH on the robot)

```bash
ssh nao@<robot-ip>          # factory password: nao
qicli call ALAutonomousLife.getState            # interactive | solitary | disabled | safeguard
qicli call ALAutonomousLife.focusedActivity     # who holds the focus
qicli call ALBehaviorManager.getRunningBehaviors
qicli call ALBehaviorManager.getInstalledBehaviors   # is the app really there
qicli call ALMotion.getRobotPosition
```

Reading the result:

- `safeguard` → robot believes it fell / is not upright: stand it up, chest button, `qicli call ALMotion.wakeUp`.
- `interactive` + a focused activity the user does not expect → a previous app never released focus. Stop it: `qicli call ALBehaviorManager.stopBehavior <name>`, or reset the whole state (below).
- `disabled` → focus is not the problem; the failure is in the behaviour itself (check the box that logged, e.g. tablet-service boxes).
- Nothing running after Play and no dialog → the call never reached AL (connection, wrong package name, behaviour not exposed in Project Properties).

## Reset that actually works

```bash
qicli call ALAutonomousLife.setState disabled   # also calls stopAll(), clearing the focus holder
qicli call ALAutonomousLife.setState solitary
```

The direct `interactive → solitary` transition is refused by the state machine. `disabled` first, then `solitary`.

Then either:

- set the behaviour's **Nature = Interactive** (Behaviour properties) and Play again, or
- keep AL `disabled` while developing — Choregraphe then uses `startBehavior`, which needs no focus at all. This is the fast path for iterating on a diagram.

## Key press / posture facts

- Double-click the chest button → rest position. The robot loses focus and does **not** take it back on its own; wake it before playing.
- Chest button press → wake / stand (from rest), and is the standard way out of a fall-related safeguard.
- While AL is `disabled`, autonomous abilities (Basic Awareness, blinking, breathing) are off — expect a still robot; that is not a fault.

## NAOqi 2.9 specifics

- Choregraphe is **not supported** on 2.9: SoftBank's own FAQ states "Choregraphe and settings webpage are not compatible with NAOqi 2.9". Quote it rather than debugging legacy behaviour there.
- The running Android/QiSDK app owns the focus; there is no idle Autonomous Life and no Basic channel to hand focus back.
- To take the robot away from an app: stop/close the app in Command Center (or the app switcher on the tablet) before attempting anything legacy.
- APIs behave differently too: `ALTabletService`-based boxes (Show Image / Show App / Show Web View) do not have the same surface as under 2.5 — expect tablet boxes to fail even once focus is solved.
- Remote programmatic access still works over SSH with `qicli`/`qi` (this is the supported escape hatch SoftBank's engineers point to), which is why the SSH path is the recommended Hermes integration for 2.9.
