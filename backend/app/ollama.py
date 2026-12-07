"""Async local inference only: no navigation fallback."""

import asyncio
from collections import Counter
from dataclasses import dataclass
from secrets import randbits

import httpx

from .errors import ApiError
from .schemas import Move

SYSTEM_PROMPT = """You are playing a maze game. Choose your next step from the adjacent exits.
GOAL: take this exit immediately. NEW: try it before previously used exits.
USED ONCE: use it to backtrack if there is no new exit. USED TWICE OR MORE: avoid it if possible.
Return exactly the JSON of the exit you choose."""
PASSAGE_LABELS = ("NEW", "USED ONCE", "USED TWICE OR MORE")
TILE_MARKERS = {"wall": "#", "pit": "P", "fire": "F", "teleport": "T"}
SPECIAL_TILES = {"pit", "fire", "teleport"}
WALKABLE = ("floor", "teleport", "goal")


@dataclass(frozen=True)
class NavigationPrompt:
    messages: list[dict[str, str]]
    sampled_choices: tuple[tuple[int, int], ...]


def coordinate(tile: dict) -> tuple[int, int]:
    return tile["x"], tile["y"]


def passage(a: tuple[int, int], b: tuple[int, int]) -> frozenset[tuple[int, int]]:
    return frozenset((a, b))


def build_prompt(observation: dict, history: list[dict]) -> NavigationPrompt:
    # Successful outcomes count as crossings in either direction. Failed
    # attempts leave the trail and passage counts unchanged.
    start = coordinate(observation["start"])
    current = coordinate(observation["position"])
    known = {}
    crossings = Counter()
    trail = [start]
    learned_effects = {}
    learned_portals = {}
    for record in history:
        old = record["observation"]
        known.update((coordinate(tile), tile["tile"]) for tile in old["nearby"])
        outcome = record["outcome"]
        if outcome is None:
            continue
        actual = coordinate(outcome["position"])
        entry = actual
        if outcome["reason"] in SPECIAL_TILES:
            entry = coordinate(record["requested_move"])
            learned_effects[entry] = outcome["reason"]
            if outcome["status"] == "teleported":
                learned_effects[actual] = "teleport"
                learned_portals[passage(entry, actual)] = tuple(sorted((entry, actual)))
        if outcome["success"]:
            crossings[passage(coordinate(old["position"]), entry)] += 1
            trail.append(actual)
    nearby = {coordinate(tile): tile["tile"] for tile in observation["nearby"]}
    known.update(nearby)
    # Use the same view for the text and sampling options so a hidden tile
    # behaves like floor until an outcome reveals it.
    known = {point: "floor" if tile in SPECIAL_TILES else tile for point, tile in known.items()}
    known.update(learned_effects)
    nearby = {point: known[point] for point in nearby}

    previous = observation["previous_outcome"]
    previous_status = previous["status"] if previous else "new run"
    if previous and previous["reason"]:
        previous_status += f" ({previous['reason']})"
    if previous and previous["status"] in ("fire_reset", "teleported") and history:
        entry = coordinate(history[-1]["requested_move"])
        previous_status += f" after entering {entry}, landed at {current}"
    tile_memory = " ".join(
        f"{x},{y}{TILE_MARKERS.get(tile, '.')}"
        for (x, y), tile in sorted(known.items()) if tile != "out_of_bounds"
    )
    lines = [
        f"Start: {start}. Current: {current}.",
        f"Previous outcome: {previous_status}.",
        "Recent movement: " + " -> ".join(map(str, trail[-5:])),
        f"Observed tile memory (x,y): {tile_memory}",
    ]
    outside = [str(point) for point, tile in sorted(nearby.items()) if tile == "out_of_bounds"]
    if outside:
        lines.append("Out of bounds: " + ", ".join(outside))
    if "pit" in learned_effects.values():
        lines.append("P marks a pit that blocked a move.")
    if "fire" in learned_effects.values():
        lines.append("F marks fire that sent the agent back to the start.")
    if learned_portals:
        links = "; ".join(f"{a} <-> {b}" for a, b in sorted(learned_portals.values()))
        lines.append("T marks teleport tiles. Known teleport links: " + links)
    lines.append("Adjacent exits you can enter:")

    walkable = []
    unused = []
    x, y = current
    # A fixed compass order keeps the prompt consistent for clients that send
    # neighbors in different orders. Passage labels describe history only.
    for target in ((x - 1, y), (x, y - 1), (x + 1, y), (x, y + 1)):
        tile = nearby.get(target)
        if tile not in WALKABLE:
            continue
        walkable.append(target)
        count = crossings[passage(current, target)]
        if tile != "goal" and count == 0:
            unused.append(target)
        # Only a local observation can reveal the goal to the model.
        label = "GOAL" if tile == "goal" else PASSAGE_LABELS[min(count, 2)]
        move = Move(action="move", x=target[0], y=target[1])
        tile_note = " (teleport)" if tile == "teleport" else ""
        lines.append(f"{label} passage{tile_note}: {move.model_dump_json()}")
    lines.append("If you see a GOAL exit above, copy that exit. Otherwise choose using the labels.")
    # Offer multiple exits for exploration or recovery. Give a visible goal
    # the regular decision path regardless of the other exits.
    sampled_choices = ()
    if "goal" not in nearby.values():
        if len(unused) >= 2:
            sampled_choices = tuple(unused)
        elif previous and previous["status"] == "blocked" and len(walkable) >= 2:
            sampled_choices = tuple(walkable)
    return NavigationPrompt([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ], sampled_choices)


class OllamaClient:
    def __init__(self, client: httpx.AsyncClient, timeout: float = 60):
        self.client = client
        self.timeout = timeout

    async def generate(
        self, messages: list[dict], move_schema: dict | None = None, *, explore: bool = False
    ) -> str:
        options = {"temperature": 0, "num_predict": 128}
        if explore:
            options.update(temperature=1.25, top_p=0.95, seed=randbits(31))
        try:
            # asyncio.timeout sets a total deadline, beyond HTTPX's per-I/O limits.
            async with asyncio.timeout(self.timeout):
                response = await self.client.post(
                    "/api/chat",
                    json={
                        "model": "llama3.2:3b",
                        "messages": messages,
                        "stream": False,
                        "format": move_schema if move_schema is not None else Move.model_json_schema(),
                        "options": options,
                    },
                )
                response.raise_for_status()
                body = response.json()
                raw = body["message"]["content"]
                if not isinstance(raw, str) or body.get("done") is not True:
                    raise ValueError("Incomplete or invalid Ollama response")
                return raw
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ApiError(504, "ollama_timeout", "The local model did not respond within 60 seconds.") from exc
        except httpx.HTTPStatusError as exc:
            raise ApiError(502, "ollama_error", "Ollama returned an error. Check that llama3.2:3b is installed.") from exc
        except httpx.RequestError as exc:
            raise ApiError(503, "ollama_unavailable", "Cannot reach Ollama at 127.0.0.1:11434. Start Ollama and reset.") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise ApiError(502, "ollama_error", "Ollama returned an unusable response.") from exc
