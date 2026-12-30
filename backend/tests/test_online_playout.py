"""オンライン対戦: 2 人がオンラインの API だけで、配置から決着まで指し切れるか（合法手をランダムに選ぶ）

- サーバーの局面と、同じ手を手元で（ルールの関数で）進めた局面が、毎手一致すること
- 指せるのは手番の人だけ・版は 1 手ごとに増える・時計は手番の人だけ動く
- 終局したら 2 人とも次の対局を始められ、棋譜は最後まで再生できること
"""

import copy
import random

import pytest
from fastapi.testclient import TestClient

from main import app
from online import core
from logic.ai.search import get_all_game_moves
from logic.game_engine import (
    create_initial_state, apply_move, apply_arata, apply_boushou, apply_setup_place, apply_setup_done,
)
from logic.setup import get_valid_setup_positions

client = TestClient(app)

A = "playoutAAAAAAAAAAAAA"
B = "playoutBBBBBBBBBBBBB"


class Clock:
    t = 50_000.0


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(core, "now", lambda: clock.t)
    monkeypatch.setattr(core, "MAX_MOVES", 160)    # テストを短くする（超えたら引き分け）
    core.STORE.reset()
    yield clock
    core.STORE.reset()


def h(token):
    return {"X-Online-Token": token}


def board_of(state_dict):
    """画面に送る局面から、比べる部分（盤・手駒・手番・段階）だけを取り出す"""
    return {k: state_dict[k] for k in ("board", "hand_pieces", "current_player", "phase", "game_over", "winner")}


def pick_setup(state, rng):
    """配置の段階の手: 帥がまだなら帥、ほかは手駒からランダム。ときどき「済」"""
    p = state.current_player
    hand = state.hand_pieces[p]
    has_sui = any(pc.type.value == "帥" and pc.owner == p for row in state.board for cell in row for pc in cell)
    if has_sui and (not hand or rng.random() < 0.15):
        return ("done",)
    types = sorted({pc.type.value for pc in hand})
    t = "帥" if not has_sui else rng.choice(types)
    pos = get_valid_setup_positions(state.board, p, state.rules.max_stack)
    r, c = rng.choice(pos)
    return ("place", t, r, c)


def send(mid, token, mv):
    """手を API で送る"""
    kind = mv[0]
    if kind == "board":
        _, fr, fc, tr, tc, action = mv
        return client.post(f"/online/matches/{mid}/move", headers=h(token), json={
            "from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc, "action": action})
    if kind == "arata":
        _, pt, tr, tc = mv
        return client.post(f"/online/matches/{mid}/arata", headers=h(token), json={
            "piece_type": pt, "to_row": tr, "to_col": tc})
    if kind == "boushou":
        _, fr, fc, tr, tc, idx = mv
        return client.post(f"/online/matches/{mid}/boushou", headers=h(token), json={
            "from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc, "target_index": idx})
    if kind == "place":
        _, pt, tr, tc = mv
        return client.post(f"/online/matches/{mid}/setup/place", headers=h(token), json={
            "piece_type": pt, "to_row": tr, "to_col": tc})
    assert kind == "done"
    return client.post(f"/online/matches/{mid}/setup/done", headers=h(token))


def apply_local(state, mv):
    """同じ手を手元の局面に指す"""
    kind = mv[0]
    if kind == "board":
        return apply_move(state, *mv[1:])
    if kind == "arata":
        return apply_arata(state, *mv[1:])
    if kind == "boushou":
        return apply_boushou(state, *mv[1:])
    if kind == "place":
        return apply_setup_place(state, *mv[1:])
    return apply_setup_done(state)


@pytest.mark.parametrize("level", ["nyumon", "shokyuu", "chukyuu", "joukyuu"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_play_out_whole_game(level, seed, fresh_store):
    rng = random.Random(f"{level}-{seed}")
    clock = fresh_store
    code = client.post("/online/rooms", json={"level": level, "time_control": "long"}, headers=h(A)).json()["code"]
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    client.get(f"/online/matches/{mid}", headers=h(A))
    first = client.get(f"/online/matches/{mid}", headers=h(B)).json()   # B から見た局面
    assert first["started"]
    seat = {first["you"]: B, ("white" if first["you"] == "black" else "black"): A}

    # 手元の局面（同じルールの関数で同じ手を進める）
    local = create_initial_state(level, "pvp")
    assert board_of(local.to_dict(mid)) == board_of(first["state"])

    version = first["version"]
    kinds = set()
    for ply in range(1000):
        server_state = core.STORE.matches[mid].state
        if server_state.game_over:
            break
        p = server_state.current_player
        if server_state.phase == "setup":
            mv = pick_setup(server_state, rng)
        else:
            moves = get_all_game_moves(server_state, p)
            assert moves, f"{level} seed={seed}: 指せる手がない（ply {ply}）"
            mv = rng.choice(moves)
        kinds.add(mv[0] if mv[0] != "board" else mv[5])

        # 手番でない人は指せない
        other = seat["white" if p == "black" else "black"]
        assert send(mid, other, mv).status_code == 409

        clock.t += 1.0
        r = send(mid, seat[p], mv)
        assert r.status_code == 200, (level, seed, ply, mv, r.text)
        v = r.json()
        assert v["version"] > version     # 終局の手は「指した」「終わった」で 2 つ進むことがある
        prev_version, version = version, v["version"]

        ok, err = apply_local(local, copy.deepcopy(mv))
        assert ok, (mv, err)
        if not local.game_over and local.phase == "play" and len(local.move_history) >= core.MAX_MOVES:
            local.game_over, local.winner, local.end_reason = True, None, "move_limit"
        assert board_of(v["state"]) == board_of(local.to_dict(mid)), (level, seed, ply, mv)

        # 時計: 指した人の持ち時間が 1 秒減り、手番の人の時計だけが動く
        clk = v["clock"]
        assert min(clk["main_ms"].values()) >= 0
        assert clk["running"] == (None if v["state"]["game_over"] else v["state"]["current_player"])

        # 相手の画面にも同じ局面が届く
        other_view = client.get(f"/online/matches/{mid}", params={"since": prev_version, "timeout": 0},
                                headers=h(other)).json()
        assert other_view["version"] == version
        assert board_of(other_view["state"]) == board_of(v["state"])
    else:
        pytest.fail("終わらなかった")

    end = client.get(f"/online/matches/{mid}", headers=h(A)).json()
    s = end["state"]
    assert s["game_over"] and s["end_reason"] in ("sui", "sennichite", "move_limit")
    assert (s["winner"] is None) == (s["end_reason"] != "sui")
    assert s["kifu"]["finished"] and s["kifu"]["end_reason"] == s["end_reason"]

    # 棋譜を最後まで再生できる（終局の局面まで）
    rp = client.post("/game/replay", json={"kifu": s["kifu"]["kifu"]})
    assert rp.status_code == 200, rp.text
    frames = rp.json()["frames"] if "frames" in rp.json() else rp.json()["positions"]
    assert len(frames) == s["kifu"]["plies"] + 1

    # 2 人とも次の対局を始められる
    for t in (A, B):
        assert client.get("/online/active", headers=h(t)).json() == {"match_id": None}
    assert client.post("/online/queue", json={"level": level}, headers=h(A)).json()["status"] == "waiting"
    assert kinds   # 何かしら指した
