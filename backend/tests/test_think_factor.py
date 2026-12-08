"""AI同士の思考時間の倍率（じっくり ×3 / とことん ×6）"""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from main import app
from logic.ai import engine as ai_engine
from logic.game_engine import create_initial_state

client = TestClient(app)


def new_game(**body):
    return client.post("/game/new", json=body)


@pytest.mark.parametrize("mode,extra,expected", [
    ("ai_vs_ai", {"ai_difficulty_black": "hard", "ai_difficulty_white": "normal"}, 3),
    ("ai", {"ai_difficulty": "hard", "human_player": "black"}, 1),   # 人との対局では延ばさない
    ("pvp", {}, 1),
])
def test_think_factor_only_for_ai_vs_ai(mode, extra, expected):
    r = new_game(level="nyumon", mode=mode, think_factor=3, **extra)
    assert r.status_code == 200, r.text
    assert r.json()["think_factor"] == expected


def test_think_factor_defaults_to_standard_and_rejects_other_values():
    assert new_game(level="nyumon", mode="ai_vs_ai").json()["think_factor"] == 1
    assert new_game(level="nyumon", mode="ai_vs_ai", think_factor=2).status_code == 422


def _ai_vs_ai_state(factor):
    return create_initial_state("nyumon", "ai_vs_ai", ai_difficulty_black="hard",
                                ai_difficulty_white="hard", think_factor=factor)


def _capture_time(monkeypatch, fast_ready):
    """探索関数を差し替えて、渡された思考時間を記録する（手は返さない＝合法手なし扱い）"""
    seen = []

    def fake_search(state, player, time_limit, **kwargs):
        seen.append(time_limit)
        return None

    monkeypatch.setattr(ai_engine.fast_engine, "ready", lambda: fast_ready)
    monkeypatch.setattr(ai_engine.fast_engine, "find_best_move_fast", fake_search)
    monkeypatch.setattr(ai_engine, "find_best_move", fake_search)
    return seen


@pytest.mark.parametrize("factor", [1, 3, 6])
def test_engine_multiplies_time_limit(monkeypatch, factor):
    seen = _capture_time(monkeypatch, fast_ready=True)
    ai_engine.get_ai_move_and_apply(_ai_vs_ai_state(factor))
    assert seen == [ai_engine._DIFFICULTY_PARAMS["hard"]["time_limit"] * factor]


def test_engine_uses_standard_time_while_fast_engine_warms_up(monkeypatch):
    seen = _capture_time(monkeypatch, fast_ready=False)
    ai_engine.get_ai_move_and_apply(_ai_vs_ai_state(6))
    assert seen == [ai_engine._DIFFICULTY_PARAMS["hard"]["time_limit"]]


def test_only_one_long_think_at_a_time(monkeypatch):
    """長い探索は同時に 1 局だけ。標準の探索は長い探索の最中でも待たずに走る"""
    running = {"long": 0, "max_long": 0, "normal_overlapped": False}
    lock = threading.Lock()
    base = ai_engine._DIFFICULTY_PARAMS["hard"]["time_limit"]

    def fake_search(state, player, time_limit, **kwargs):
        is_long = time_limit > base
        with lock:
            if is_long:
                running["long"] += 1
                running["max_long"] = max(running["max_long"], running["long"])
            elif running["long"]:
                running["normal_overlapped"] = True
        time.sleep(0.2)
        with lock:
            if is_long:
                running["long"] -= 1
        return None

    monkeypatch.setattr(ai_engine.fast_engine, "ready", lambda: True)
    monkeypatch.setattr(ai_engine.fast_engine, "find_best_move_fast", fake_search)

    threads = [threading.Thread(target=ai_engine.get_ai_move_and_apply, args=(_ai_vs_ai_state(f),))
               for f in (3, 6)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    normal = threading.Thread(target=ai_engine.get_ai_move_and_apply, args=(_ai_vs_ai_state(1),))
    normal.start()
    for t in [*threads, normal]:
        t.join()
    assert running["max_long"] == 1
    assert running["normal_overlapped"]
