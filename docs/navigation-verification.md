# Version 0.3 navigation fix - 2026-10-27

For the later fix to early backtracking loops, see the
[2026-11-24 update](#2026-11-24-update).

## Problem and acceptance

The user observed repeated wall attempts from `(1,1)`, followed by an invalid
model reply. The earlier live test accepted an acknowledged blocked turn; it
proved connectivity and collision handling but did not prove useful movement.

Acceptance for this fix: the real model must move the agent away from the start
across multiple Unity turns. Invalid replies must still stop the session, and
neither a hidden map, a route, nor a program-selected move may reach the model.

## Changes

- The prompt explicitly identifies the walkable neighboring coordinates from
  Unity's current observations. It includes factual visit counts and explains
  blocked outcomes and backtracking. Neighbors are not ranked or selected by code.
- Known-tile memory contains only tiles previously observed by Unity. The prompt
  includes the last eight completed turns, while retaining all observed tile
  knowledge and actual-entry counts. Full observations, raw replies, and outcomes
  remain in backend session history and logs.
- Ollama receives a per-turn JSON schema offering every in-bounds orthogonally
  adjacent coordinate, including walls. It selects a coordinate itself. The
  schema prevents diagonal/jump syntax without ranking destinations, checking a
  hidden map, or substituting a move. Backend and Unity validation remain active.
- The move schema lists `action` before `x` and `y`. Public JSON fields and
  endpoint shapes are unchanged.
- The opt-in Unity test is now `RealBackendAndModelMakeProgress`: it requires
  three completed real model turns and at least three distinct visited tiles.
  An HTTP 200 or blocked attempt alone cannot pass it. Screenshot verification
  also checks that the image was written during the current test run.
- Added backend tests for geometry constraints, transport forwarding, visit
  counts, old explored knowledge, and removal of raw-response prompt noise.

## Checks actually run

| Check | Result |
| --- | --- |
| Original prompt, local model + maze authority fixture | Six repeated wall requests, then an invalid reply; zero movement |
| Updated backend tests | 39 passed; one existing Starlette/HTTPX deprecation warning |
| Updated Unity PlayMode suite | 10 passed, 0 failed, 0 skipped |
| Real Unity turn 0 | `(1,1)` to `(1,2)`, `moved`, outcome acknowledged |
| Real Unity turn 1 | `(1,2)` to `(2,2)`, `moved`, outcome acknowledged |
| Real Unity turn 2 | `(2,2)` to `(3,2)`, `moved`, outcome acknowledged |
| Fresh screenshot | Captured and visually inspected with agent at `(3,2)` |
| Longer updated model + maze authority fixture | 50 turns: 36 moves, 14 blocked attempts, zero invalid-output errors; goal not reached |

The two fixture runs used actual Ollama outputs and a test authority loaded from
the fixed Unity map. Their outcomes were simulated by that fixture, not claimed
as Unity results. The three live turns separately used the actual wired Unity
scene and real backend/Ollama. No move was chosen by the fixture or test code.

Backend command: `python -m pytest backend/tests -q` in the root virtual
environment. Unity used installed **6000.3.26f1**, an isolated project copy, and
the PlayMode test runner with `MAZE_LIVE_TEST=1`. A fresh test backend ran on
port 8001, selected through the test-only `MAZE_BACKEND_URL` environment variable,
so an existing user server on port 8000 was not disturbed. The shipped game
still defaults to port 8000. Temporary test processes were stopped afterward.

![Actual Unity movement after three real model turns](images/unity-progress.png)

## Apply the fix to an already running demo

1. In the Python server terminal, press **Ctrl+C**. A server started without
   `--reload` continues using its old imported code until restarted.
2. From the repository root, run:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
   ```

3. In the Unity Game view, press **Reset**, then **Step** or **Run**. A new
   session is required after a server restart. No Inspector rewiring is needed.

## Limits

This demonstrates movement beyond the start, not reliable maze solving. The
longer run still looped and tried walls. Real model goal completion remains
unverified. There is no automatic retry, pathfinding fallback, or hidden-map
prompt. Invalid model replies remain visible errors. The original standalone
Windows build and team-review limitations still apply.

## 2026-11-24 update

The Version 0.3 acceptance check for this update is a complete live Llama run
in Unity, with the final `goal_reached` outcome acknowledged by Python. The
baseline prompt reached only six distinct tiles beyond the start in 50 turns
on the fixed maze fixture and repeatedly crossed the same early passage.

The updated prompt labels adjacent walkable passages as `NEW`, `USED ONCE`,
`USED TWICE OR MORE`, or `GOAL`. The counts come from successful outcomes in
either direction. The prompt includes the previously observed tiles, a short
movement trail, and the previous outcome. Llama receives the same coordinate
output schema and chooses each move. Unity continues to validate each request.

All 39 backend tests passed. The updated prompt reached `(8,8)` in 18 turns
in the fixed maze fixture using real `llama3.2:3b` outputs. The fixture supplies
local observations and applies the returned moves for this comparison.

All 10 PlayMode tests passed in Unity 6000.3.26f1. The full live test loaded
`SampleScene`, used Run with `MAZE_LIVE_GOAL_TEST=1`, reached `(8,8)` in 18 turns,
and confirmed that Python acknowledged `goal_reached`. The test used an
isolated project copy and a backend on port 8001. A separate Windows player
build was outside this verification.

![Unity after the model reaches the goal in 18 turns](images/unity-goal.png)

Restart the Python backend and click **Reset** followed by **Run** in Unity to
use the updated prompt. Completion on another run can vary with model behavior.

### Discovering the goal through local observations

The backend now uses the fixed goal coordinate for validation and reveals the
goal to Llama only when Unity observes it as an adjacent tile. The regression
checks confirm that changing an unseen goal leaves the model prompt identical
and that an adjacent goal is labeled `GOAL`. All 40 backend tests passed.

In a fresh run using `llama3.2:3b` and the fixed maze fixture, the model chose
the same 18 moves as the run with the goal coordinate in the prompt. The game
protocol is the same. The hidden-goal comparison used the fixture. The Unity
PlayMode run above predates this prompt change.

### Varying the route at junctions

The acceptance check for route variety is that fresh sessions with real
`llama3.2:3b` output can follow different routes while still finishing the
fixed maze. When the goal is out of sight, Llama samples among two or more
unused walkable passages. After a wall attempt, it can sample from multiple
observed walkable passages. Each sampled turn sends a fresh seed to Ollama.
Llama still picks the coordinate and Unity still resolves the attempt.

All 44 backend tests passed. They cover both junction choices, rejection of
unoffered replies, wall recovery, and the regular decision path when the
goal is visible. No Unity runtime code changed in this update.

Eight fresh sessions on the fixed maze fixture all finished and produced four
distinct routes, taking 18 to 50 turns. All eight took the same first branch,
with the first differences appearing later in the maze. In a separate trial
with the first Ollama seed fixed at `0`, Llama chose the other first branch,
recovered after one blocked wall attempt, and finished in 25 turns. These
checks used real Ollama replies and a fixture that applied the fixed Unity
maze rules. A live Unity run with sampled choices remains unverified. Fresh
seeds make different routes possible, with no guarantee of a new route on
every reset.
