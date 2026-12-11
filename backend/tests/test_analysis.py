"""棋譜の形勢解析（logic/analysis.py・api/analysis.py）"""

import time

import pytest
from fastapi.testclient import TestClient

from main import app
from api import analysis as analysis_api
from logic import analysis
from logic import kifu as kifu_format
from logic.ai.engine import get_ai_move_and_apply
from logic.game_engine import create_initial_state
from logic.replay import _apply

client = TestClient(app)


@pytest.fixture(autouse=True)
def cleanup():
    yield
    analysis_api.stop_all_for_tests()


def fake_search(score=0.0):
    """読まずに「合法手の 1 つ目」をすすめ、決まった評価値を返す探索（API のテストを速くする）"""
    from logic.ai.search import get_all_game_moves

    def search(state):
        moves = get_all_game_moves(state, state.current_player)
        return (moves[0] if moves else None), score
    return search


def ai_game_kifu(level="nyumon", plies=8) -> str:
    """AI（弱い）同士で plies 手まで進めた棋譜（初期配置の手は数えない）"""
    s = create_initial_state(level, "ai_vs_ai", None, "easy", "easy")
    while not s.game_over and len([t for t in s.kifu if t[0] in kifu_format.PLAY_TOKENS]) < plies:
        ok, _ = get_ai_move_and_apply(s)
        assert ok
    return kifu_format.from_state(s).encode()


# ── 勝率・判定 ────────────────────────────────────────────────────────────────

def test_win_rate_subtracts_tempo_and_is_seen_from_black():
    # 手番側の値から TEMPO を引くので、手番側が TEMPO 点なら五分
    assert analysis.win_rate(analysis.TEMPO, "black") == pytest.approx(0.5)
    assert analysis.win_rate(analysis.TEMPO, "white") == pytest.approx(0.5)
    # 白番で白が有利 → 黒の勝率は 5 割より下
    assert analysis.win_rate(analysis.TEMPO + 600, "white") < 0.3
    assert analysis.win_rate(analysis.TEMPO + 600, "black") > 0.7
    # 黒番と白番で同じ形勢なら、黒の勝率は 1 から引いた値になる
    assert analysis.win_rate(analysis.TEMPO + 300, "black") == pytest.approx(1 - analysis.win_rate(analysis.TEMPO + 300, "white"))


def test_win_rate_of_mate_scores():
    assert analysis.win_rate(100_004, "black") == 1.0
    assert analysis.win_rate(100_004, "white") == 0.0
    assert analysis.win_rate(-100_004, "white") == 1.0


def test_judge_uses_the_drop_of_the_movers_win_rate():
    # 黒が指して黒の勝率が 0.6 → 0.35（0.25 下がった）: 悪手
    assert analysis.judge(0.6, 0.35, "black", "m6050", "m6454") == ("bad", pytest.approx(0.25))
    # 白が指して黒の勝率が 0.4 → 0.52（白の勝率が 0.12 下がった）: 疑問手
    assert analysis.judge(0.4, 0.52, "white", "m2030", "m2434") == ("dubious", pytest.approx(0.12))
    # AI のすすめる手と同じ手は、下がっていても判定しない（読みの揺れ）
    assert analysis.judge(0.6, 0.3, "black", "m6050", "m6050")[0] is None
    # 下がり幅が小さい・勝率が上がった
    assert analysis.judge(0.6, 0.55, "black", "m6050", "m6454")[0] is None
    assert analysis.judge(0.4, 0.7, "black", "m6050", "m6454")[0] is None


# ── 解析 ──────────────────────────────────────────────────────────────────────

def test_analyze_returns_one_result_per_replay_frame():
    text = ai_game_kifu(plies=6)
    kifu = kifu_format.parse(text)
    results = list(analysis.analyze(kifu, search=fake_search(analysis.TEMPO)))
    assert [r["i"] for r in results] == list(range(len(kifu.moves) + 1))
    assert all(r["wr"] == 0.5 for r in results)
    # すすめる手は、その局面で指せる手（指し直せる）
    for i, r in enumerate(results):
        assert r["best"] and r["best_label"].startswith(("黒", "白"))
        probe = analysis._initial_state(kifu)
        for t in kifu.moves[:i]:
            assert _apply(probe, t)[0]
        assert _apply(probe, r["best"])[0], r
    # 1 つ目の局面には「この局面に来た手」がない
    assert results[0]["judge"] is None and results[0]["drop"] is None
    assert all(r["drop"] == 0 for r in results[1:])


def test_setup_frames_have_no_win_rate():
    kifu = kifu_format.parse(ai_game_kifu(level="chukyuu", plies=2))
    results = list(analysis.analyze(kifu, search=fake_search()))
    first_play = next(i for i, r in enumerate(results) if r["wr"] is not None)
    assert first_play > 1                       # 初期配置の手がある
    assert all(r["wr"] is None and r["best"] is None for r in results[:first_play])
    assert results[first_play]["judge"] is None  # 初期配置の「済」は判定しない


def test_finished_game_last_frame_is_decided():
    # 黒の投了で終わった棋譜: 最後の局面は黒の勝率 0（読まない）
    kifu = kifu_format.parse("G1.n.pp.wr.m6050m2030")
    calls = []

    def search(state):
        calls.append(1)
        return fake_search(analysis.TEMPO)(state)
    results = list(analysis.analyze(kifu, search=search))
    assert results[-1]["wr"] == 0.0 and results[-1]["best"] is None
    assert len(calls) == 2


def test_bad_move_is_marked():
    """指した側の勝率が大きく下がった手は悪手。評価値は手番側から見た値で渡る"""
    kifu = kifu_format.parse("G1.n.pp.u.m6050m2030m5040")
    # 局面 0（黒番）: 黒 +600、局面 1（白番）: 白 +600（= 黒の勝率が大きく下がった）、以降は五分
    scores = iter([analysis.TEMPO + 600, analysis.TEMPO + 600, analysis.TEMPO, analysis.TEMPO])
    from logic.ai.search import get_all_game_moves

    def search(state):
        moves = get_all_game_moves(state, state.current_player)
        # すすめる手は棋譜と違う手にする（同じ手なら判定しない）
        return moves[-1], next(scores)
    results = list(analysis.analyze(kifu, search=search))
    assert results[1]["judge"] == "bad" and results[1]["drop"] > 0.4
    # 局面 1 → 2: 白が指して白の勝率が大きく下がった
    assert results[2]["judge"] == "bad"
    assert results[3]["judge"] is None


@pytest.mark.slow
def test_analyze_with_the_real_engine(monkeypatch):
    monkeypatch.setattr(analysis, "ANALYSIS_TIME", 0.05)
    kifu = kifu_format.parse(ai_game_kifu(plies=4))
    results = list(analysis.analyze(kifu))
    assert len(results) == len(kifu.moves) + 1
    for r in results:
        assert 0.0 <= r["wr"] <= 1.0 and r["best"]


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def fast_api(monkeypatch):
    monkeypatch.setattr(analysis, "search_position", fake_search(analysis.TEMPO))
    monkeypatch.setattr(analysis, "engine_ready", lambda: True)


def poll_until_done(job_id, timeout=30.0):
    results = []
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = client.get(f"/analysis/{job_id}?since={len(results)}&timeout=2")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["since"] == len(results)
        results += body["results"]
        if body["done"]:
            return body, results
    raise AssertionError("timeout")


def test_api_analyzes_and_returns_results_in_parts(fast_api):
    text = ai_game_kifu(plies=6)
    r = client.post("/analysis", json={"kifu": text})
    assert r.status_code == 200, r.text
    start = r.json()
    assert start["total"] == len(kifu_format.parse(text).moves) + 1
    body, results = poll_until_done(start["id"])
    assert body["error"] is None and body["version"] == analysis.VERSION
    assert [x["i"] for x in results] == list(range(start["total"]))

    # 同じ棋譜をもう一度頼むと、解析し終えた結果をすぐ返す
    again = client.post("/analysis", json={"kifu": text}).json()
    assert again["id"] == start["id"] and again["done"] and len(again["results"]) == start["total"]


def test_api_rejects_bad_kifu(fast_api):
    r = client.post("/analysis", json={"kifu": "G1.n.pp.u.m9999"})
    assert r.status_code == 400


def test_api_unknown_job_404():
    assert client.get("/analysis/nope?timeout=0").status_code == 404


def test_api_waits_for_the_engine(monkeypatch):
    monkeypatch.setattr(analysis, "engine_ready", lambda: False)
    r = client.post("/analysis", json={"kifu": "G1.n.pp.u.m6050"})
    assert r.status_code == 503 and "準備中" in r.json()["detail"]


def test_api_limits_concurrent_jobs(monkeypatch):
    import threading
    gate = threading.Event()

    def slow_search(state):
        gate.wait(10)
        return fake_search()(state)
    monkeypatch.setattr(analysis, "search_position", slow_search)
    monkeypatch.setattr(analysis, "engine_ready", lambda: True)
    try:
        kifus = [f"G1.n.pp.u.{m}" for m in ("m6050", "m6151", "m6252", "m6353")]
        codes = [client.post("/analysis", json={"kifu": k}).status_code for k in kifus]
        assert codes[:analysis_api.MAX_JOBS] == [200] * analysis_api.MAX_JOBS
        assert codes[analysis_api.MAX_JOBS] == 503
    finally:
        gate.set()


def test_api_stops_when_nobody_polls(monkeypatch, fast_api):
    monkeypatch.setattr(analysis_api, "POLL_GRACE", 0.0)
    r = client.post("/analysis", json={"kifu": ai_game_kifu(plies=6)}).json()
    end = time.monotonic() + 10
    while analysis_api._jobs and time.monotonic() < end:
        time.sleep(0.05)
    assert not analysis_api._jobs
    # 中断した解析は覚えておかない（もう一度頼めば最初から）
    assert client.get(f"/analysis/{r['id']}?timeout=0").status_code == 404
