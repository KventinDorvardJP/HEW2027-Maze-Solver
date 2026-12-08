# Version 0.5 verification

Version 0.5 extends the demo to a fixed 15 × 15 maze. The acceptance checks
cover ordinary movement, pits blocking movement, fire returning the agent to
the start, and teleports moving the agent to their pair. The backend must
acknowledge the actual outcome and preserve the same session after tile effects.
The real model must drive at least a live navigation attempt through Unity.

## Checks run on 2026-12-08

| Check | Result |
| --- | --- |
| Backend pytest | 46 passed, with the existing Starlette deprecation warning |
| Unity 6000.3.26f1 EditMode | 19 passed |
| Unity 6000.3.26f1 PlayMode | 11 passed, including the live Ollama smoke test |
| Live Unity smoke | The actual `SampleScene` made three real `llama3.2:3b` moves from `(1,1)` to `(3,2)`, and Python acknowledged each outcome |
| Full live Unity run | A separate goal test passed. Llama used the teleport from `(5,2)` to `(10,10)` and reached `(13,13)` in 17 turns. Python acknowledged the teleport and final goal outcomes |
| Live backend and Ollama with a maze test fixture | The model entered `(5,2)`, teleported to `(10,10)`, and reached `(13,13)` in 13 turns. The fixture resolved the tile effects and the backend acknowledged the outcomes |
| Examples and whitespace | All four JSON examples parsed and `git diff --check` passed |

The automated board and controller tests cover the actual blocked position
for pits, the reported landing for fire and both teleport directions, and
the same turn sequence after an effect. Backend tests cover invalid landings,
pair consistency, legacy 10 × 10 observations, and exploration history after
effects. The fixture copied the fixed tile rules for verification and applied
the model's decisions without selecting moves itself.

The PlayMode suite ran with `MAZE_LIVE_TEST=1` against a separate backend on
port 8001. The full run also set `MAZE_LIVE_GOAL_TEST=1`. Fire and pit handling
were verified with controlled test inputs rather than observed during that
live solve.

![Version 0.5 Unity scene after Llama reached the goal](images/unity-v05.png)

The later pair `B` update added `(7,11) ↔ (8,10)` to the board. All 20 Unity
EditMode tests passed after the update, including a check that both directions
land on the correct `B` tile while pair `A` remains usable. The screenshot
above is from the original one-pair demo.

The discovery update made untried pits, fire, and teleports appear as floor
both in the prompt and among the model's possible choices. All 48 backend
tests passed, including checks that effects are learned per tile. A live
Ollama run through the backend with a fixed-maze fixture chose the hidden fire
at `(4,2)` on turn `3`. The fixture returned the agent to `(1,1)`, and the
same session continued on turn `4` with fire in the model's memory. Two earlier
bounded trials did not encounter fire. Unity runtime code was unchanged for
the discovery update.

## Remaining checks

Team review of the protocol, teammate-machine acceptance, and standalone
Windows build verification remain open. The model can still backtrack, hit
hazards, or take longer on other runs. For setup, see the [demo guide](unity-demo.md).
