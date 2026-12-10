"""AI同士の対局をサーバーで最後まで進める（観戦している画面を閉じても止まらない）"""

import time

import pytest
from fastapi.testclient import TestClient

from main import app
from api import autoplay
from logic.ai import engine as ai_engine

client = TestClient(app)


@pytest.fixture(autouse=True)
def fast_autoplay(monkeypatch):
    """AI の思考時間と手の間隔を短縮し、テストの後は進めている対局を止める"""
    fast = {k: {**v, "time_limit": 0.02} for k, v in ai_engine._DIFFICULTY_PARAMS.items()}
    monkeypatch.setattr(ai_engine, "_DIFFICULTY_PARAMS", fast)
    monkeypatch.setattr(autoplay, "MOVE_INTERVAL", {"setup": 0.0, "play": 0.0})
    yield
    autoplay.stop_all_for_tests()


def new_ai_vs_ai(level="nyumon"):
    r = client.post("/game/new", json={
        "level": level, "mode": "ai_vs_ai", "ai_difficulty_black": "easy", "ai_difficulty_white": "easy"})
    assert r.status_code == 200, r.text
    return r.json()["game_id"]


def wait_until(pred, timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_game_runs_to_the_end_without_the_client():
    gid = new_ai_vs_ai()
    r = client.post(f"/game/{gid}/autoplay")
    assert r.status_code == 200, r.text
    assert r.json()["autoplay"] == {"running": True, "error": None}
    # 画面は何も送らない（閉じた）。サーバーだけで終局まで進む
    wait_until(lambda: not autoplay.status(gid)["running"], timeout=120)
    s = client.get(f"/game/{gid}/state").json()
    assert s["game_over"] and s["end_reason"] in ("sui", "sennichite", "move_limit", "no_moves")
    assert s["kifu"]["finished"] and s["kifu"]["plies"] > 0
    assert s["autoplay"] == {"running": False, "error": None}
    # 進めた手はそのまま再生できる
    rep = client.post("/game/replay", json={"kifu": s["kifu"]["kifu"]})
    assert rep.status_code == 200 and rep.json()["frames"][-1]["game_over"]


def test_setup_phase_is_played_too():
    gid = new_ai_vs_ai("chukyuu")
    client.post(f"/game/{gid}/autoplay")
    s = wait_until(lambda: (lambda s: s if s["phase"] == "play" and s["move_count"] >= 2 else None)(
        client.get(f"/game/{gid}/state").json()))
    assert s["setup_done"] == {"black": True, "white": True}


def test_start_is_idempotent_and_ai_move_is_refused_while_running(monkeypatch):
    monkeypatch.setattr(autoplay, "MOVE_INTERVAL", {"setup": 0.5, "play": 0.5})
    gid = new_ai_vs_ai()
    assert client.post(f"/game/{gid}/autoplay").status_code == 200
    assert client.post(f"/game/{gid}/autoplay").json()["autoplay"]["running"]
    assert len([r for r in autoplay._runners if r == gid]) == 1
    # 画面が古い版（自分で 1 手ずつ頼む）でも、二重に指さない
    assert client.post(f"/game/{gid}/ai-move").status_code == 409


def test_wait_returns_on_the_next_move():
    gid = new_ai_vs_ai()
    first = client.post(f"/game/{gid}/autoplay").json()
    since = first["kifu"]["plies"]
    nxt = client.get(f"/game/{gid}/wait", params={"since": since}).json()
    assert nxt["kifu"]["plies"] != since or nxt["game_over"]
    assert nxt["game_id"] == gid and "board" in nxt and "autoplay" in nxt


def test_wait_times_out_with_the_same_state(monkeypatch):
    monkeypatch.setattr(autoplay, "MOVE_INTERVAL", {"setup": 30.0, "play": 30.0})
    gid = new_ai_vs_ai()
    client.post(f"/game/{gid}/autoplay")
    s = wait_until(lambda: (lambda s: s if s["kifu"]["plies"] >= 1 else None)(
        client.get(f"/game/{gid}/state").json()))
    t0 = time.monotonic()
    r = client.get(f"/game/{gid}/wait", params={"since": s["kifu"]["plies"], "timeout": 0.5}).json()
    assert 0.4 < time.monotonic() - t0 < 5
    assert r["kifu"]["plies"] == s["kifu"]["plies"] and r["autoplay"]["running"]


def test_stop_halts_the_game():
    gid = new_ai_vs_ai()
    client.post(f"/game/{gid}/autoplay")
    runner = autoplay._runners[gid]
    client.post(f"/game/{gid}/autoplay/stop")
    assert not autoplay.status(gid)["running"]      # 枠はすぐに空く
    runner.thread.join(5)                             # 考え中だった 1 手を指して止まる
    assert not runner.thread.is_alive()
    plies = client.get(f"/game/{gid}/state").json()["kifu"]["plies"]
    time.sleep(0.3)
    s = client.get(f"/game/{gid}/state").json()
    assert s["kifu"]["plies"] == plies and not s["autoplay"]["running"]
    # wait もすぐに返る（進めていない対局は待たない）
    t0 = time.monotonic()
    client.get(f"/game/{gid}/wait", params={"since": plies})
    assert time.monotonic() - t0 < 2
    # もう一度 start すれば続きから進む
    assert client.post(f"/game/{gid}/autoplay").json()["autoplay"]["running"]


def test_only_ai_vs_ai_games():
    r = client.post("/game/new", json={"level": "nyumon", "mode": "pvp"})
    assert client.post(f"/game/{r.json()['game_id']}/autoplay").status_code == 400
    assert client.post("/game/nope/autoplay").status_code == 404
    assert client.get("/game/nope/wait", params={"since": 0}).status_code == 404


def test_stop_frees_the_slot_at_once(monkeypatch):
    """考え中の 1 手を待たずに枠を空ける（止めた対局が上限を埋めたままにならない）"""
    monkeypatch.setattr(autoplay, "MAX_RUNNERS", 1)
    monkeypatch.setattr(autoplay, "MOVE_INTERVAL", {"setup": 5.0, "play": 5.0})
    a, b = new_ai_vs_ai(), new_ai_vs_ai()
    assert client.post(f"/game/{a}/autoplay").status_code == 200
    client.post(f"/game/{a}/autoplay/stop")
    assert client.post(f"/game/{b}/autoplay").status_code == 200


def test_too_many_games_at_once(monkeypatch):
    monkeypatch.setattr(autoplay, "MAX_RUNNERS", 2)
    monkeypatch.setattr(autoplay, "MOVE_INTERVAL", {"setup": 5.0, "play": 5.0})
    a, b, c = new_ai_vs_ai(), new_ai_vs_ai(), new_ai_vs_ai()
    assert client.post(f"/game/{a}/autoplay").status_code == 200
    assert client.post(f"/game/{b}/autoplay").status_code == 200
    r = client.post(f"/game/{c}/autoplay")
    assert r.status_code == 503 and "混み合っています" in r.json()["detail"]


def test_ai_failure_is_reported(monkeypatch):
    monkeypatch.setattr(autoplay, "get_ai_move_and_apply", lambda state: (False, "テスト用の失敗"))
    gid = new_ai_vs_ai()
    client.post(f"/game/{gid}/autoplay")
    wait_until(lambda: not autoplay.status(gid)["running"])
    assert client.get(f"/game/{gid}/state").json()["autoplay"] == {"running": False, "error": "テスト用の失敗"}
    # もう一度 start すると理由は消える
    monkeypatch.setattr(autoplay, "get_ai_move_and_apply", ai_engine.get_ai_move_and_apply)
    assert client.post(f"/game/{gid}/autoplay").json()["autoplay"]["error"] is None
