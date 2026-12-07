"""API tests use explicit fake model replies, never live Ollama or pathfinding."""

import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.errors import ApiError
from backend.app.main import create_app
from backend.app.ollama import OllamaClient, build_prompt
from backend.app.schemas import Position, adjacent_move_schema

V05_EXAMPLE = json.loads((Path(__file__).resolve().parents[2] / "examples/decide-request.json").read_text())
EXAMPLE = {key: value for key, value in V05_EXAMPLE.items() if key != "maze_size"}
EXAMPLE["goal"] = {"x": 8, "y": 8}


class FakeOllama:
    def __init__(self, reply='{"action":"move","x":1,"y":2}'):
        self.reply = reply
        self.messages = []
        self.requests = []

    async def generate(self, messages, move_schema=None, *, explore=False):
        self.messages.append(copy.deepcopy(messages))
        self.requests.append((move_schema, explore))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def report(position=None, status="moved", success=True, reason=None, turn=0):
    return {"session_id": EXAMPLE["session_id"], "turn": turn,
            "outcome": {"success": success, "status": status,
                        "position": position or {"x": 1, "y": 2}, "reason": reason}}


def test_health_and_successful_turn_history():
    model = FakeOllama()
    app = create_app(model)
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        result = client.post("/decide", json=EXAMPLE)
        assert result.status_code == 200
        assert result.json()["move"] == {"action": "move", "x": 1, "y": 2}
        assert client.post("/decide", json=EXAMPLE).status_code == 409
        assert client.post("/outcome", json=report()).json()["recorded"] is True
        assert client.post("/outcome", json=report()).status_code == 409
        next_request = copy.deepcopy(EXAMPLE)
        next_request.update(turn=1, position={"x": 1, "y": 2}, previous_outcome=report()["outcome"])
        next_request["nearby"] = [{"x": 1, "y": 3, "tile": "floor"},
                                  {"x": 1, "y": 1, "tile": "floor"},
                                  {"x": 0, "y": 2, "tile": "wall"},
                                  {"x": 2, "y": 2, "tile": "floor"}]
        model.reply = '{"action":"move","x":1,"y":3}'
        assert client.post("/decide", json=next_request).status_code == 200
        prompt = model.messages[-1][1]["content"]
        assert "Start: (1, 1). Current: (1, 2)." in prompt
        assert "Previous outcome: moved." in prompt
        assert "Recent movement: (1, 1) -> (1, 2)" in prompt
        assert 'USED ONCE passage: {"action":"move","x":1,"y":1}' in prompt


def test_wall_attempt_is_returned_and_position_stays_unchanged():
    app = create_app(FakeOllama('{"action":"move","x":2,"y":1}'))
    with TestClient(app) as client:
        assert client.post("/decide", json=EXAMPLE).json()["move"]["x"] == 2
        outcome = report({"x": 1, "y": 1}, "blocked", False, "wall")
        assert client.post("/outcome", json=outcome).status_code == 200
        session = app.state.sessions.sessions[EXAMPLE["session_id"]]
        assert session.position == EXAMPLE["position"]
        assert session.history[0]["outcome"] == outcome["outcome"]


@pytest.mark.parametrize("raw", [
    "not json", '```json\n{"action":"move","x":1,"y":2}\n```',
    '{"action":"move","x":2,"y":2}', '{"action":"move","x":1,"y":1}',
    '{"action":"move","x":-1,"y":1}', '{"action":"move","x":true,"y":2}',
    '{"action":"move","x":"1","y":2}', '{"action":"move","x":1.0,"y":2}',
    '{"action":"jump","x":1,"y":2}', '{"action":"move","x":1}',
    '{"action":"move","x":1,"y":2,"extra":1}',
])
def test_invalid_model_output_never_returns_move(raw):
    app = create_app(FakeOllama(raw))
    with TestClient(app) as client:
        response = client.post("/decide", json=EXAMPLE)
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "invalid_model_output"
        assert "move" not in response.json()
        assert client.post("/decide", json=EXAMPLE).status_code == 409
        session = app.state.sessions.sessions[EXAMPLE["session_id"]]
        assert session.history[0]["raw_response"] == raw
        assert session.history[0]["requested_move"] is None


@pytest.mark.parametrize("field,value", [("turn", True), ("turn", -1), ("turn", "0"),
                                         ("session_id", ""), ("nearby", []), ("extra", 1)])
def test_bad_request_is_normalized_without_calling_model(field, value):
    model = FakeOllama()
    body = copy.deepcopy(EXAMPLE)
    body[field] = value
    with TestClient(create_app(model)) as client:
        response = client.post("/decide", json=body)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
        assert model.messages == []


def test_bad_neighbors_and_malformed_json():
    model = FakeOllama()
    with TestClient(create_app(model)) as client:
        for tile in ["out_of_bounds", "goal"]:
            body = copy.deepcopy(EXAMPLE)
            body["nearby"][0]["tile"] = tile
            assert client.post("/decide", json=body).status_code == 422
        body = copy.deepcopy(EXAMPLE)
        body["nearby"][0] = body["nearby"][1]
        assert client.post("/decide", json=body).status_code == 422
        assert client.post("/decide", content="{", headers={"Content-Type": "application/json"}).status_code == 422
        assert model.messages == []


def test_edge_observations_accept_out_of_bounds():
    body = copy.deepcopy(EXAMPLE)
    body.update(start={"x": 0, "y": 0}, position={"x": 0, "y": 0})
    body["nearby"] = [{"x": -1, "y": 0, "tile": "out_of_bounds"},
                      {"x": 0, "y": -1, "tile": "out_of_bounds"},
                      {"x": 1, "y": 0, "tile": "floor"},
                      {"x": 0, "y": 1, "tile": "floor"}]
    with TestClient(create_app(FakeOllama('{"action":"move","x":0,"y":1}'))) as client:
        assert client.post("/decide", json=body).status_code == 200


def test_goal_outcome_and_new_session_reset():
    body = copy.deepcopy(EXAMPLE)
    body["goal"] = {"x": 1, "y": 2}
    body["nearby"][0]["tile"] = "goal"
    model = FakeOllama()
    app = create_app(model)
    with TestClient(app) as client:
        assert client.post("/decide", json=body).status_code == 200
        assert 'GOAL passage: {"action":"move","x":1,"y":2}' in model.messages[-1][1]["content"]
        assert model.requests[-1][1] is False
        assert client.post("/outcome", json=report()).status_code == 409
        assert client.post("/outcome", json=report(status="goal_reached")).status_code == 200
        assert client.post("/decide", json=body).status_code == 409
        body["session_id"] = "new-run"
        assert client.post("/decide", json=body).status_code == 200
        assert len(app.state.sessions.sessions["new-run"].history) == 1


def test_sequence_and_outcome_consistency():
    with TestClient(create_app(FakeOllama())) as client:
        body = copy.deepcopy(EXAMPLE)
        body["turn"] = 1
        assert client.post("/decide", json=body).status_code == 409
        assert client.post("/outcome", json=report()).status_code == 409
        assert client.post("/decide", json=EXAMPLE).status_code == 200
        assert client.post("/outcome", json=report(turn=1)).status_code == 409
        assert client.post("/outcome", json=report({"x": 4, "y": 4})).status_code == 409
        invalid = report()
        invalid["outcome"]["reason"] = "wall"
        assert client.post("/outcome", json=invalid).status_code == 422
        assert client.post("/outcome", json=report()).status_code == 200
        body["previous_outcome"] = report()["outcome"]
        assert client.post("/decide", json=body).status_code == 409  # stale position


@pytest.mark.parametrize("failure,status,code", [
    (httpx.ConnectError("offline"), 503, "ollama_unavailable"),
    (httpx.ReadTimeout("slow"), 504, "ollama_timeout"),
    (httpx.Response(404, json={"error": "missing model"}), 502, "ollama_error"),
    (httpx.Response(200, json={"message": {"content": "x"}, "done": False}), 502, "ollama_error"),
    (httpx.Response(200, content="broken"), 502, "ollama_error"),
])
def test_ollama_transport_errors(failure, status, code):
    async def exercise():
        async def handler(request):
            if isinstance(failure, Exception):
                raise failure
            return failure
        async with httpx.AsyncClient(base_url="http://ollama", transport=httpx.MockTransport(handler)) as transport:
            with pytest.raises(ApiError) as caught:
                await OllamaClient(transport).generate([])
            assert (caught.value.status, caught.value.code) == (status, code)
    asyncio.run(exercise())


def test_ollama_payload_and_total_deadline():
    async def exercise():
        async def good(request):
            payload = json.loads(request.content)
            assert payload["model"] == "llama3.2:3b"
            assert payload["stream"] is False
            assert payload["format"]["additionalProperties"] is False
            return httpx.Response(200, json={"done": True, "message": {"content": "raw"}})
        async with httpx.AsyncClient(base_url="http://ollama", transport=httpx.MockTransport(good)) as transport:
            assert await OllamaClient(transport).generate([]) == "raw"
        async def slow(request):
            await asyncio.sleep(1)
        async with httpx.AsyncClient(base_url="http://ollama", transport=httpx.MockTransport(slow)) as transport:
            with pytest.raises(ApiError) as caught:
                await OllamaClient(transport, timeout=0.01).generate([])
            assert caught.value.code == "ollama_timeout"
    asyncio.run(exercise())


@pytest.mark.parametrize("status,code", [(503, "ollama_unavailable"), (504, "ollama_timeout")])
def test_model_failures_pause_session(status, code):
    app = create_app(FakeOllama(ApiError(status, code, "test error")))
    with TestClient(app) as client:
        response = client.post("/decide", json=EXAMPLE)
        assert response.status_code == status
        assert response.json() == {"error": {"code": code, "message": "test error"}}
        assert client.post("/decide", json=EXAMPLE).status_code == 409


def test_concurrent_decision_is_rejected_and_health_still_responds():
    async def exercise():
        started, release = asyncio.Event(), asyncio.Event()
        class SlowModel:
            async def generate(self, messages, move_schema=None, *, explore=False):
                started.set()
                await release.wait()
                return '{"action":"move","x":1,"y":2}'
        app = create_app(SlowModel())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/decide", json=EXAMPLE))
            await started.wait()
            try:
                assert (await client.post("/decide", json=EXAMPLE)).status_code == 409
                assert (await client.get("/health")).status_code == 200
            finally:
                release.set()
            assert (await first).status_code == 200
    asyncio.run(exercise())


def test_unexpected_error_returns_safe_body():
    with TestClient(create_app(FakeOllama(RuntimeError("private details"))), raise_server_exceptions=False) as client:
        response = client.post("/decide", json=EXAMPLE)
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "private details" not in response.text


@pytest.mark.parametrize("x,y,expected", [
    (1, 1, {(1, 2), (2, 1), (1, 0), (0, 1)}),
    (0, 0, {(0, 1), (1, 0)}),
    (9, 9, {(9, 8), (8, 9)}),
])
def test_generation_constraints_offer_all_adjacent_tiles_without_choosing(x, y, expected):
    schema = adjacent_move_schema(Position(x=x, y=y))
    offered = {(entry["properties"]["x"]["const"], entry["properties"]["y"]["const"])
               for entry in schema["oneOf"]}
    assert offered == expected
    assert all(entry["additionalProperties"] is False for entry in schema["oneOf"])
    # At (1,1), the east wall remains an allowed model attempt. This schema
    # enforces geometry, not wall knowledge or a hidden route.
    if (x, y) == (1, 1):
        assert (2, 1) in offered


def test_prompt_keeps_old_tile_knowledge_but_omits_raw_response_noise():
    history = []
    for turn in range(12):
        old = copy.deepcopy(EXAMPLE)
        old["turn"] = turn
        if turn == 0:
            old["position"] = {"x": 6, "y": 5}
            old["nearby"] = [{"x": 6, "y": 6, "tile": "wall"},
                             {"x": 7, "y": 5, "tile": "floor"},
                             {"x": 6, "y": 4, "tile": "floor"},
                             {"x": 5, "y": 5, "tile": "wall"}]
        history.append({"observation": old, "raw_response": "RAW_NOT_FOR_PROMPT",
                        "requested_move": {"action": "move", "x": 2, "y": 1},
                        "outcome": report({"x": 1, "y": 1}, "blocked", False, "wall")["outcome"]})
    messages = build_prompt(EXAMPLE, history).messages
    prompt = messages[1]["content"]
    assert 'NEW passage: {"action":"move","x":1,"y":2}' in prompt
    memory = next(line for line in prompt.splitlines() if line.startswith("Observed tile memory"))
    assert set(memory.split(": ", 1)[1].split()) == {
        "0,1#", "1,0#", "1,2.", "2,1#", "5,5#", "6,4.", "6,6#", "7,5.",
    }
    assert "RAW_NOT_FOR_PROMPT" not in prompt


def test_prompt_distinguishes_an_unused_exit_from_returning_over_the_same_passage():
    next_tile = {"x": 1, "y": 2}
    current = copy.deepcopy(EXAMPLE)
    current["nearby"][1]["tile"] = "floor"
    history = [
        {"observation": current, "outcome": report()["outcome"]},
        {"observation": {**current, "position": next_tile, "nearby": []},
         "outcome": report(current["start"])["outcome"]},
    ]
    blocked = report(current["start"], "blocked", False, "wall")["outcome"]
    current["previous_outcome"] = blocked
    history.append({"observation": current, "outcome": blocked})
    navigation = build_prompt(current, history)
    prompt = navigation.messages[1]["content"]
    assert 'USED TWICE OR MORE passage: {"action":"move","x":1,"y":2}' in prompt
    assert 'NEW passage: {"action":"move","x":2,"y":1}' in prompt
    assert "Previous outcome: blocked (wall)." in prompt
    assert "Recent movement: (1, 1) -> (1, 2) -> (1, 1)\n" in prompt
    reordered = {**current, "nearby": list(reversed(current["nearby"]))}
    assert build_prompt(reordered, history) == navigation
    assert set(navigation.sampled_choices) == {(1, 2), (2, 1)}
    regular = {**current, "previous_outcome": history[1]["outcome"]}
    assert build_prompt(regular, history[:2]).sampled_choices == ()


def test_unseen_goal_coordinates_do_not_change_the_model_prompt():
    def prompt_for(goal):
        old = {**EXAMPLE, "goal": goal}
        blocked = report(old["start"], "blocked", False, "wall")["outcome"]
        current = {**old, "turn": 1, "previous_outcome": blocked}
        return build_prompt(current, [{"observation": old, "outcome": blocked}]).messages

    eastern_goal = prompt_for({"x": 8, "y": 8})
    western_goal = prompt_for({"x": 1, "y": 8})
    assert eastern_goal == western_goal
    assert "GOAL passage:" not in eastern_goal[1]["content"]


def test_ollama_receives_the_current_position_constraints():
    async def exercise():
        schema = adjacent_move_schema(Position(x=1, y=1))
        sent_options = []
        async def handler(request):
            payload = json.loads(request.content)
            assert payload["format"] == schema
            sent_options.append(payload["options"])
            return httpx.Response(200, json={"done": True, "message": {"content": "raw"}})
        async with httpx.AsyncClient(base_url="http://ollama", transport=httpx.MockTransport(handler)) as transport:
            client = OllamaClient(transport)
            assert await client.generate([], schema) == "raw"
            assert await client.generate([], schema, explore=True) == "raw"
        assert sent_options[0]["temperature"] == 0
        assert sent_options[1]["temperature"] > 0
        assert isinstance(sent_options[1]["seed"], int)
    asyncio.run(exercise())


@pytest.mark.parametrize("x,y,status", [(1, 2, 200), (2, 1, 200), (1, 0, 502)])
def test_junction_samples_between_multiple_unused_walkable_passages(x, y, status):
    body = copy.deepcopy(EXAMPLE)
    body["nearby"][1]["tile"] = "floor"
    model = FakeOllama(json.dumps({"action": "move", "x": x, "y": y}))
    with TestClient(create_app(model)) as client:
        result = client.post("/decide", json=body)
    schema, explore = model.requests[0]
    assert explore is True
    points = {(entry["properties"]["x"]["const"], entry["properties"]["y"]["const"])
              for entry in schema["oneOf"]}
    assert points == {(1, 2), (2, 1)}
    assert result.status_code == status
    if status == 200:
        assert result.json()["move"] == {"action": "move", "x": x, "y": y}
    else:
        assert result.json()["error"]["code"] == "invalid_model_output"


def test_visible_goal_uses_regular_decision_even_at_a_junction():
    body = copy.deepcopy(EXAMPLE)
    body["goal"] = {"x": 1, "y": 2}
    for tile, kind in zip(body["nearby"], ("goal", "floor", "floor", "wall")):
        tile["tile"] = kind
    prompt = build_prompt(body, [])
    assert prompt.sampled_choices == ()
    assert 'GOAL passage: {"action":"move","x":1,"y":2}' in prompt.messages[-1]["content"]


def test_untried_special_tiles_are_indistinguishable_from_floor_for_llama():
    body = copy.deepcopy(V05_EXAMPLE)
    for tile, kind in zip(body["nearby"], ("pit", "fire", "teleport", "floor")):
        tile["tile"] = kind
    floor = {**body, "nearby": [{**n, "tile": "floor"} for n in body["nearby"]]}
    hidden_prompt = build_prompt(body, [{"observation": body, "outcome": None}])
    assert hidden_prompt == build_prompt(floor, [{"observation": floor, "outcome": None}])
    assert set(hidden_prompt.sampled_choices) == {(1, 2), (2, 1), (1, 0), (0, 1)}


def test_fire_is_revealed_per_tile_after_the_reported_reset():
    body = copy.deepcopy(V05_EXAMPLE)
    body["nearby"][0]["tile"] = "fire"
    body["nearby"][1]["tile"] = "fire"
    outcome = {"success": True, "status": "fire_reset", "position": body["start"], "reason": "fire"}
    current = {**body, "turn": 1, "previous_outcome": outcome}
    visit = {"observation": body, "requested_move": {"action": "move", "x": 1, "y": 2}, "outcome": outcome}
    prompt = build_prompt(current, [visit]).messages[-1]["content"]
    assert "Previous outcome: fire_reset (fire) after entering (1, 2), landed at (1, 1)" in prompt
    assert "1,2F" in prompt and "2,1." in prompt
    assert 'NEW passage: {"action":"move","x":2,"y":1}' in prompt


def test_v05_effects_are_reported_and_exploration_survives_displacement():
    start = (12, 12)
    goal = (14, 14)
    entry, landing = (11, 12), (3, 3)
    tiles = {(13, 12): "pit", (12, 13): "fire", entry: "teleport", landing: "teleport",
             (3, 2): "floor", start: "floor", goal: "goal"}

    def point(p):
        return {"x": p[0], "y": p[1]}

    def observation(turn, position, previous):
        x, y = position
        neighbors = [(x, y + 1), (x + 1, y), (x, y - 1), (x - 1, y)]
        return {"session_id": "effects", "turn": turn, "maze_size": 15,
                "start": point(start), "goal": point(goal), "position": point(position),
                "nearby": [{**point(p), "tile": tiles.get(p, "wall")} for p in neighbors],
                "previous_outcome": previous}

    model = FakeOllama()
    app = create_app(model)
    position, previous = start, None
    scenarios = [
        ((13, 12), "blocked", "pit", start),
        ((12, 13), "fire_reset", "fire", start),
        (entry, "teleported", "teleport", landing),
        ((3, 2), "moved", None, (3, 2)),
        (landing, "teleported", "teleport", entry),
    ]
    with TestClient(app) as client:
        for turn, (target, status, reason, actual) in enumerate(scenarios):
            model.reply = json.dumps({"action": "move", **point(target)})
            response = client.post("/decide", json=observation(turn, position, previous))
            assert response.status_code == 200, response.text
            prompt = model.messages[-1][1]["content"]
            if turn == 0:
                assert 'NEW passage: {"action":"move","x":12,"y":13}' in prompt
                assert "13,12." in prompt and "12,13." in prompt and "11,12." in prompt
                assert "fire" not in prompt and "teleport" not in prompt and "pit" not in prompt
            if turn == 1:
                assert "13,12P" in prompt and "12,13." in prompt
                assert "fire" not in prompt
            if turn == 2:
                assert "Previous outcome: fire_reset (fire) after entering (12, 13)" in prompt
                assert "13,12P" in prompt and "12,13F" in prompt
                assert "11,12." in prompt and "teleport" not in prompt
            if turn == 3:
                assert "Current: (3, 3)." in prompt
                assert "Known teleport links: (3, 3) <-> (11, 12)" in prompt
            outcome = {"success": status != "blocked", "status": status, "reason": reason,
                       "position": point(actual)}
            report_body = {"session_id": "effects", "turn": turn, "outcome": outcome}
            if status in ("teleported", "fire_reset"):
                wrong_position = (13, 12) if turn != 4 else (9, 9)
                wrong = {**report_body, "outcome": {**outcome, "position": point(wrong_position)}}
                assert client.post("/outcome", json=wrong).status_code == 409
            assert client.post("/outcome", json=report_body).status_code == 200
            position, previous = actual, outcome
        session = app.state.sessions.sessions["effects"]
        assert session.next_turn == len(scenarios)
        assert session.position == point(entry)
        assert len(session.history) == len(scenarios)
        assert session.teleport_pairs == {entry: landing, landing: entry}
        assert not session.finished


def test_v05_border_is_valid_for_observation_but_not_for_a_move_outside_it():
    body = {**V05_EXAMPLE, "start": {"x": 14, "y": 14}, "position": {"x": 14, "y": 14},
            "nearby": [{"x": 14, "y": 15, "tile": "out_of_bounds"},
                       {"x": 15, "y": 14, "tile": "out_of_bounds"},
                       {"x": 14, "y": 13, "tile": "floor"},
                       {"x": 13, "y": 14, "tile": "wall"}]}
    model = FakeOllama('{"action":"move","x":15,"y":14}')
    with TestClient(create_app(model)) as client:
        assert client.post("/decide", json={**body, "maze_size": 10}).status_code == 422
        response = client.post("/decide", json=body)
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "invalid_model_output"
    schema, explore = model.requests[0]
    assert not explore
    points = {(item["properties"]["x"]["const"], item["properties"]["y"]["const"])
              for item in schema["oneOf"]}
    assert points == {(13, 14), (14, 13)}
