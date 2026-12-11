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


def fake_search(score=0.0, last=False):
    """読まずに合法手の 1 つ目（last なら最後）をすすめ、決まった評価値を返す探索（テストを速くする）"""
    from logic.ai.search import get_all_game_moves

    def search(state, time_limit=0.5):
        moves = get_all_game_moves(state, state.current_player)
        return ((moves[-1] if last else moves[0]) if moves else None), score
    return search


def scripted_search(scan: dict, verify: dict):
    """局面（何手指した後か）と読みの時間で評価値を決める探索。すすめる手はいつも棋譜と違う手（合法手の最後）"""
    from logic.ai.search import get_all_game_moves
    verify_time = analysis.MODES["normal"].verify

    def search(state, time_limit):
        moves = get_all_game_moves(state, state.current_player)
        n = len(state.kifu)
        table = verify if time_limit >= verify_time else scan
        return (moves[-1] if moves else None), table[n]
    return search


def final(results):
    """届いた順の結果を局面ごとにまとめる（同じ局面が後から来たら置き換える）"""
    out = {}
    for r in results:
        out[r["i"]] = r
    return [out[i] for i in sorted(out)]


def ai_game_kifu(level="nyumon", plies=8) -> str:
    """AI（弱い）同士で plies 手まで進めた棋譜（初期配置の手は数えない）"""
    s = create_initial_state(level, "ai_vs_ai", None, "easy", "easy")
    while not s.game_over and len([t for t in s.kifu if t[0] in kifu_format.PLAY_TOKENS]) < plies:
        ok, _ = get_ai_move_and_apply(s)
        assert ok
    return kifu_format.from_state(s).encode()


# ── 勝率・判定 ────────────────────────────────────────────────────────────────

def test_win_rate_is_seen_from_black():
    assert analysis.win_rate(0, "black") == pytest.approx(0.5)
    assert analysis.win_rate(0, "white") == pytest.approx(0.5)
    # 白番で白が有利 → 黒の勝率は 5 割より下
    assert analysis.win_rate(300, "white") < 0.3
    assert analysis.win_rate(300, "black") > 0.7
    # 黒番と白番で同じ形勢なら、黒の勝率は 1 から引いた値になる
    assert analysis.win_rate(120, "black") == pytest.approx(1 - analysis.win_rate(120, "white"))
    # +WIN_SCALE 点で 73%
    assert analysis.win_rate(analysis.WIN_SCALE, "black") == pytest.approx(0.731, abs=0.001)


def test_win_rate_of_mate_scores():
    assert analysis.win_rate(100_004, "black") == 1.0
    assert analysis.win_rate(100_004, "white") == 0.0
    assert analysis.win_rate(-100_004, "white") == 1.0


def test_judge_uses_the_drop_of_the_movers_win_rate():
    # 黒が指して黒の勝率が 0.7 → 0.35（0.35 下がった）: 悪手
    assert analysis.judge(0.7, 0.35, "black", "m6050", "m6454") == ("bad", pytest.approx(0.35))
    # 白が指して黒の勝率が 0.4 → 0.6（白の勝率が 0.2 下がった）: 疑問手
    assert analysis.judge(0.4, 0.6, "white", "m2030", "m2434") == ("dubious", pytest.approx(0.2))
    # AI のすすめる手と同じ手は、下がっていても判定しない（読みの揺れ）
    assert analysis.judge(0.6, 0.3, "black", "m6050", "m6050")[0] is None
    # 下がり幅が小さい・勝率が上がった
    assert analysis.judge(0.6, 0.5, "black", "m6050", "m6454")[0] is None
    assert analysis.judge(0.4, 0.7, "black", "m6050", "m6454")[0] is None


def test_strong_ai_moves_are_judged_only_by_a_longer_read():
    """確かめ直しの読みより長く考えたコムギ（上級AI）の手には印を付けない"""
    normal, deep = analysis.MODES["normal"], analysis.MODES["deep"]
    vs_human = kifu_format.parse("G1.n.hp.u.m6050")          # 黒 = コムギ（5 秒）、白 = 人間
    assert analysis.judged_sides(vs_human, normal) == ["white"]
    assert analysis.judged_sides(vs_human, deep) == ["black", "white"]
    tokoton = kifu_format.parse("G1.n.hh.u.t6.m6050")        # AI同士・とことん（30 秒）
    assert analysis.judged_sides(tokoton, deep) == []
    weak = kifu_format.parse("G1.n.ne.u.t6.m6050")           # ふつう・弱いは読む深さの上限とランダムがあるので判定する
    assert analysis.judged_sides(weak, normal) == ["black", "white"]
    assert analysis.ai_think_time(tokoton, "black") == 30.0 and analysis.ai_think_time(vs_human, "white") is None


# ── 解析 ──────────────────────────────────────────────────────────────────────

def test_analyze_returns_one_result_per_replay_frame():
    text = ai_game_kifu(plies=6)
    kifu = kifu_format.parse(text)
    results = list(analysis.analyze(kifu, search=fake_search(0.0)))
    assert [r["i"] for r in results] == list(range(len(kifu.moves) + 1))
    assert all(r["wr"] == 0.5 and r["judge"] is None and r["drop"] is None for r in results)
    # すすめる手は、その局面で指せる手（指し直せる）
    for i, r in enumerate(results):
        assert r["best"] and r["best_label"].startswith(("黒", "白"))
        probe = analysis._initial_state(kifu)
        for t in kifu.moves[:i]:
            assert _apply(probe, t)[0]
        assert _apply(probe, r["best"])[0], r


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

    def search(state, time_limit):
        calls.append(time_limit)
        return fake_search(0.0)(state)
    results = list(analysis.analyze(kifu, search=search))
    assert results[-1]["wr"] == 0.0 and results[-1]["best"] is None
    assert calls == [analysis.MODES["normal"].scan] * 2


def test_bad_move_is_marked_only_when_a_longer_read_agrees():
    """1 段目で勝率が大きく下がった手を、長い読みで確かめ直す。下がったままなら悪手、そうでなければ印なし"""
    kifu = kifu_format.parse("G1.n.pp.u.m6050m2030m5040")
    # 短い読み: 局面 0（黒番）黒 +600 → 局面 1（白番）白 +600 → 局面 2（黒番）0 → 局面 3 0
    #   1 手目（黒）・2 手目（白）とも指した側の勝率が大きく下がった候補
    # 長い読み: 局面 2 は黒 -600（白がよいまま）→ 2 手目の白は下がっていなかった
    search = scripted_search(scan={0: 600.0, 1: 600.0, 2: 0.0, 3: 0.0}, verify={0: 600.0, 1: 600.0, 2: -600.0})
    seen = []
    results = list(analysis.analyze(kifu, search=search, progress=lambda d, t: seen.append((d, t))))
    first = results[:4]
    assert all(r["judge"] is None for r in first)            # 1 段目では印を付けない
    out = final(results)
    assert out[1]["judge"] == "bad" and out[1]["drop"] > 0.9
    assert out[2]["judge"] is None and out[2]["wr"] < 0.05     # 長い読みの値に置き換わる
    assert out[3]["judge"] is None
    assert seen == [(0, 2), (1, 2), (2, 2)]


def test_verification_stops_at_the_time_budget(monkeypatch):
    """確かめ直しは下がり幅の大きい順に、時間の上限まで。確かめなかった候補には印を付けない"""
    monkeypatch.setitem(analysis.MODES, "normal", analysis.Mode(scan=0.5, verify=3.0, verify_budget=6.0))
    kifu = kifu_format.parse("G1.n.pp.u.m6050m2030m5040m3040")
    # どの局面も手番側 +600（= どの手も指した側の勝率が大きく下がる）。局面 2 だけ +300（2 手目の下がり幅が小さい）
    scores = {0: 600.0, 1: 600.0, 2: 300.0, 3: 600.0, 4: 600.0}
    out = final(analysis.analyze(kifu, search=scripted_search(scan=scores, verify=scores)))
    marked = [r["i"] for r in out if r["judge"]]
    assert len(marked) == 1 and marked[0] != 2   # 2 局面ぶん（1 手）だけ確かめた


@pytest.mark.slow
def test_analyze_with_the_real_engine(monkeypatch):
    monkeypatch.setitem(analysis.MODES, "normal", analysis.Mode(scan=0.05, verify=0.1, verify_budget=1.0))
    kifu = kifu_format.parse(ai_game_kifu(plies=4))
    results = final(analysis.analyze(kifu))
    assert len(results) == len(kifu.moves) + 1
    for r in results:
        assert 0.0 <= r["wr"] <= 1.0 and r["best"]


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def fast_api(monkeypatch):
    monkeypatch.setattr(analysis, "search_position", fake_search(0.0))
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
    assert start["mode"] == "normal" and start["unjudged"] == []
    body, results = poll_until_done(start["id"])
    assert body["error"] is None and body["version"] == analysis.VERSION
    assert body["verify"] == {"done": 0, "total": 0}     # 候補がなければ確かめ直しはない
    assert [x["i"] for x in final(results)] == list(range(start["total"]))

    # 同じ棋譜をもう一度頼むと、解析し終えた結果をすぐ返す
    again = client.post("/analysis", json={"kifu": text}).json()
    assert again["id"] == start["id"] and again["done"] and len(again["results"]) == len(results)


def test_api_reports_verification(monkeypatch):
    """確かめ直しの進み具合を返し、確かめ直した局面の結果をもう一度送る"""
    monkeypatch.setattr(analysis, "engine_ready", lambda: True)
    monkeypatch.setattr(analysis, "search_position", scripted_search(
        scan={0: 600.0, 1: 600.0, 2: 0.0, 3: 0.0}, verify={0: 600.0, 1: 600.0, 2: -600.0}))
    text = "G1.n.pp.u.m6050m2030m5040"
    start = client.post("/analysis", json={"kifu": text}).json()
    body, results = poll_until_done(start["id"])
    assert body["verify"] == {"done": 2, "total": 2}
    assert len(results) == 4 + 4                 # 1 段目 4 局面 + 確かめ直した 2 手の前後
    out = final(results)
    assert [r["judge"] for r in out] == [None, "bad", None, None]


def test_api_deep_mode_is_a_separate_analysis(fast_api):
    text = "G1.n.hp.u.m6050m2030"
    normal = client.post("/analysis", json={"kifu": text}).json()
    deep = client.post("/analysis", json={"kifu": text, "mode": "deep"}).json()
    assert normal["id"] != deep["id"] and deep["mode"] == "deep"
    # 黒はコムギ（5 秒）: ふつうの解析（確かめ直し 3 秒）では印を付けず、じっくり（8 秒）なら付ける
    assert normal["unjudged"] == ["black"] and deep["unjudged"] == []
    assert client.post("/analysis", json={"kifu": text, "mode": "fast"}).status_code == 422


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

    def slow_search(state, time_limit=0.5):
        gate.wait(10)
        return fake_search()(state)
    monkeypatch.setattr(analysis, "search_position", slow_search)
    monkeypatch.setattr(analysis, "engine_ready", lambda: True)
    try:
        # じっくりは同時に 1 局まで（ふつうはまだ始められる）
        assert client.post("/analysis", json={"kifu": "G1.n.pp.u.m6050", "mode": "deep"}).status_code == 200
        r = client.post("/analysis", json={"kifu": "G1.n.pp.u.m6151", "mode": "deep"})
        assert r.status_code == 503 and "じっくり" in r.json()["detail"]
        kifus = [f"G1.n.pp.u.{m}" for m in ("m6252", "m6353", "m6454")]
        codes = [client.post("/analysis", json={"kifu": k}).status_code for k in kifus]
        assert codes == [200] * (analysis_api.MAX_JOBS - 1) + [503]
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
