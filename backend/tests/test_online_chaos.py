"""オンライン対戦: 何人もの操作がでたらめな順に届いても、状態が食い違わないか

8 人が「相手を探す・やめる・部屋を作る・閉じる・入る・指す・投了・取りやめ・見に来る・時間がたつ」を
ランダムに繰り返し、そのたびに次を確かめる:
- サーバーのエラー（500 番台）が出ない
- 1 人が同時に 2 つの終わっていない対局に入っていない・自分と対局していない
- 相手を待っている人・部屋で待っている人は、終わっていない対局に入っていない
- 対局の版は戻らない・持ち時間は負にならない
"""

import random

import pytest
from fastapi.testclient import TestClient

from main import app
from online import core
from logic.ai.search import get_all_game_moves

client = TestClient(app)
TOKENS = [f"chaos{i}{'X' * 16}" for i in range(8)]
LEVELS = ["nyumon", "shokyuu"]


class Clock:
    t = 90_000.0


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(core, "now", lambda: clock.t)
    core.STORE.reset()
    yield clock
    core.STORE.reset()


def h(token):
    return {"X-Online-Token": token}


def check_invariants(versions):
    st = core.STORE
    unfinished = {}
    for m in st.matches.values():
        assert m.seats["black"] != m.seats["white"], "自分と対局している"
        assert versions.get(m.id, 0) <= m.version, "版が戻った"
        versions[m.id] = m.version
        assert min(m.main_left.values()) >= 0
        if not m.state.game_over:
            for tok in m.seats.values():
                assert tok not in unfinished, f"{tok} が 2 局に入っている"
                unfinished[tok] = m.id
    for tok, mid in st.active.items():
        m = st.matches.get(mid)
        if m is not None and not m.state.game_over:
            assert m.color_of(tok) is not None
            assert unfinished.get(tok) == mid
    for tok in st.queue:
        assert tok not in unfinished, f"{tok} は対局中なのに相手を待っている"
    for r in st.rooms.values():
        if r.match_id is None and not r.closed:
            assert r.host not in unfinished, f"{r.host} は対局中なのに部屋で待っている"


def random_action(rng, clock, codes, my_match):
    tok = rng.choice(TOKENS)
    # 多くは「終わっていない対局の手番の人」が操作する（でたらめな人だけだと、対局がほとんど進まない）
    playing = [m for m in core.STORE.matches.values() if not m.state.game_over]
    if playing and rng.random() < 0.6:
        m = rng.choice(playing)
        tok = m.seats[m.state.current_player] if rng.random() < 0.8 else rng.choice(list(m.seats.values()))
    kind = rng.choices(
        ["enqueue", "poll_queue", "dequeue", "create_room", "join_room", "close_room", "room_status",
         "view", "act", "resign", "abort", "time"],
        weights=[8, 6, 3, 5, 6, 2, 3, 12, 40, 1, 1, 5],
    )[0]
    if kind == "enqueue":
        return client.post("/online/queue", json={"level": rng.choice(LEVELS)}, headers=h(tok))
    if kind == "poll_queue":
        r = client.get("/online/queue", headers=h(tok))
        if r.status_code == 200 and r.json().get("status") == "matched":
            my_match[tok] = r.json()["match_id"]
        return r
    if kind == "dequeue":
        return client.delete("/online/queue", headers=h(tok))
    if kind == "create_room":
        r = client.post("/online/rooms", json={"level": rng.choice(LEVELS)}, headers=h(tok))
        if r.status_code == 200:
            codes.append(r.json()["code"])
        return r
    if kind in ("join_room", "close_room", "room_status") and codes:
        code = rng.choice(codes[-6:])
        if kind == "join_room":
            r = client.post(f"/online/rooms/{code}/join", headers=h(tok))
            if r.status_code == 200 and r.json().get("match_id"):
                my_match[tok] = r.json()["match_id"]
            return r
        if kind == "close_room":
            return client.delete(f"/online/rooms/{code}", headers=h(tok))
        r = client.get(f"/online/rooms/{code}", headers=h(tok))
        if r.status_code == 200 and r.json().get("match_id"):
            my_match[tok] = r.json()["match_id"]
        return r
    if kind == "time":
        clock.t += rng.choice([1, 1, 2, 5, 10, 30, 95, 200])
        return None
    mid = my_match.get(tok) or client.get("/online/active", headers=h(tok)).json()["match_id"]
    if not mid:
        return None
    my_match[tok] = mid
    if kind == "view":
        return client.get(f"/online/matches/{mid}", headers=h(tok))
    if kind == "resign":
        return client.post(f"/online/matches/{mid}/resign", headers=h(tok))
    if kind == "abort":
        return client.post(f"/online/matches/{mid}/abort", headers=h(tok))
    # act: 自分の手番なら合法手を 1 つ指す（手番でなくても送ってみる）
    m = core.STORE.matches.get(mid)
    if m is None or m.state.game_over:
        return client.get(f"/online/matches/{mid}", headers=h(tok))
    s = m.state
    if s.phase == "setup":
        return client.post(f"/online/matches/{mid}/setup/done", headers=h(tok))
    moves = get_all_game_moves(s, s.current_player)
    boards = [mv for mv in moves if mv[0] == "board"]
    if not boards:
        return client.post(f"/online/matches/{mid}/resign", headers=h(tok))
    _, fr, fc, tr, tc, action = rng.choice(boards)
    return client.post(f"/online/matches/{mid}/move", headers=h(tok), json={
        "from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc, "action": action})


@pytest.mark.parametrize("seed", range(6))
def test_random_operations_keep_state_consistent(seed, fresh_store):
    rng = random.Random(seed)
    codes, my_match, versions = [], {}, {}
    statuses = {}
    for step in range(700):
        r = random_action(rng, fresh_store, codes, my_match)
        if r is not None:
            assert r.status_code < 500, (seed, step, r.request.method, r.request.url, r.text)
            statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
        check_invariants(versions)
    # でたらめな順でも、対局はきちんと始まり・終わっている
    finished = [m for m in core.STORE.matches.values() if m.state.game_over]
    assert finished, statuses
    assert statuses.get(200, 0) > 100
