"""棋譜: 記録（GET /game/{id}/kifu）・形式（logic/kifu.py）・再生（POST /game/replay）"""

import pytest
from fastapi.testclient import TestClient

from main import app
from logic import kifu as kifu_format
from logic.ai import engine as ai_engine
from logic.game_engine import apply_boushou
from logic.replay import _apply, _describe
from tests.helpers import make_state, stack_at

client = TestClient(app)


@pytest.fixture(autouse=True)
def fast_ai(monkeypatch):
    """AI の思考時間を短縮する（手の合法性は変わらない）。"""
    fast = {k: {**v, "time_limit": 0.02} for k, v in ai_engine._DIFFICULTY_PARAMS.items()}
    monkeypatch.setattr(ai_engine, "_DIFFICULTY_PARAMS", fast)


def new_game(**body):
    r = client.post("/game/new", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def move(gid, fr, fc, tr, tc, action="auto"):
    r = client.post(f"/game/{gid}/move", json={
        "from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc, "action": action})
    assert r.status_code == 200, r.text
    return r.json()


def kifu_of(gid):
    r = client.get(f"/game/{gid}/kifu")
    assert r.status_code == 200, r.text
    return r.json()


def replay(kifu):
    r = client.post("/game/replay", json={"kifu": kifu})
    assert r.status_code == 200, r.text
    return r.json()


# ── 記録 ─────────────────────────────────────────────────────────────────────

def test_new_game_has_empty_kifu():
    s = new_game(level="nyumon", mode="ai", ai_difficulty="hard", human_player="white")
    k = kifu_of(s["game_id"])
    assert k["kifu"] == "G1.n.hp.u."
    assert k["mode"] == "ai" and k["black"] == "hard" and k["white"] == "human"
    assert k["plies"] == 0 and k["moves"] == 0 and not k["finished"]


def test_moves_are_recorded_and_undo_removes_them():
    s = new_game(level="nyumon", mode="pvp")
    gid = s["game_id"]
    move(gid, 6, 0, 5, 0)
    move(gid, 2, 0, 3, 0)
    assert kifu_of(gid)["kifu"] == "G1.n.pp.u.m6050m2030"
    client.post(f"/game/{gid}/undo")
    assert kifu_of(gid)["kifu"] == "G1.n.pp.u.m6050"


def test_rejected_move_is_not_recorded():
    s = new_game(level="nyumon", mode="pvp")
    gid = s["game_id"]
    r = client.post(f"/game/{gid}/move", json={"from_row": 2, "from_col": 0, "to_row": 3, "to_col": 0})
    assert r.status_code == 400   # 黒番に白駒は動かせない
    assert kifu_of(gid)["plies"] == 0


def test_resign_result_is_recorded_and_replayed():
    s = new_game(level="shokyuu", mode="pvp")
    gid = s["game_id"]
    move(gid, 6, 0, 5, 0)
    client.post(f"/game/{gid}/resign")       # 白番で投了 → 黒の勝ち
    k = kifu_of(gid)
    assert k["kifu"] == "G1.s.pp.br.m6050"
    assert k["finished"] and k["winner"] == "black" and k["end_reason"] == "resign"
    rep = replay(k["kifu"])
    assert len(rep["frames"]) == 2
    first, last = rep["frames"]
    assert not first["game_over"] and first["label"] is None
    assert last["game_over"] and last["winner"] == "black" and last["end_reason"] == "resign"
    assert last["label"] == "黒 1-6-1兵" and last["move_no"] == 1


def test_tutorial_game_has_no_kifu():
    r = client.post("/game/tutorial", json={"pieces": [
        {"row": 8, "col": 4, "owner": "black", "type": "帥"},
        {"row": 0, "col": 4, "owner": "white", "type": "帥"},
    ]})
    assert r.json()["kifu"] is None
    gid = r.json()["game_id"]
    assert client.get(f"/game/{gid}/kifu").status_code == 400


def test_every_state_response_carries_the_kifu_so_far():
    """フロントは応答の棋譜を 1 手ごとに保存する（途中でやめた・サーバーから消えた対局も残すため）"""
    s = new_game(level="nyumon", mode="pvp")
    gid = s["game_id"]
    assert s["kifu"]["kifu"] == "G1.n.pp.u." and s["kifu"]["plies"] == 0
    assert move(gid, 6, 0, 5, 0)["kifu"]["kifu"] == "G1.n.pp.u.m6050"
    after = move(gid, 2, 0, 3, 0)["kifu"]
    assert after == kifu_of(gid)          # GET /kifu と同じ内容
    assert client.get(f"/game/{gid}/state").json()["kifu"]["kifu"] == "G1.n.pp.u.m6050m2030"
    assert client.post(f"/game/{gid}/undo").json()["kifu"]["kifu"] == "G1.n.pp.u.m6050"
    end = client.post(f"/game/{gid}/resign").json()["kifu"]
    assert end["kifu"] == "G1.n.pp.br.m6050" and end["finished"] and end["moves"] == 1


def test_ai_move_response_carries_the_kifu(fast_ai):
    s = new_game(level="nyumon", mode="ai_vs_ai", ai_difficulty_black="easy", ai_difficulty_white="easy",
                 think_factor=3)
    r = client.post(f"/game/{s['game_id']}/ai-move")
    assert r.status_code == 200, r.text
    k = r.json()["kifu"]
    assert k["kifu"].startswith("G1.n.ee.u.t3.") and k["plies"] == 1 and k["mode"] == "ai_vs_ai"


def test_unknown_game_kifu_404():
    assert client.get("/game/nope/kifu").status_code == 404


# ── 再生 ─────────────────────────────────────────────────────────────────────

def test_setup_phase_is_recorded_and_replayed():
    s = new_game(level="joukyuu", mode="pvp")
    gid = s["game_id"]
    for body in ({"piece_type": "帥", "to_row": 8, "to_col": 4},
                 {"piece_type": "帥", "to_row": 0, "to_col": 4},
                 {"piece_type": "槍", "to_row": 7, "to_col": 4}):
        assert client.post(f"/game/{gid}/setup/place", json=body).status_code == 200
    assert client.post(f"/game/{gid}/setup/done").status_code == 200   # 白が済 → 対局開始
    final = move(gid, 7, 4, 6, 4)
    k = kifu_of(gid)
    assert k["kifu"] == "G1.j.pp.u.sK84sK04sY74dm7464"
    assert k["plies"] == 5 and k["moves"] == 1
    rep = replay(k["kifu"])
    labels = [f["label"] for f in rep["frames"][1:]]
    assert labels == ["黒 5-9-1帥 配置", "白 5-1-1帥 配置", "黒 5-8-1槍 配置",
                      "白 済（配置を終える）", "黒 5-7-1槍"]
    assert [f["move_no"] for f in rep["frames"][1:]] == [None, None, None, None, 1]
    assert [f["phase"] for f in rep["frames"]] == ["setup"] * 4 + ["play"] * 2
    assert rep["frames"][-1]["board"] == final["board"]
    assert rep["frames"][-1]["hand_pieces"] == final["hand_pieces"]
    assert rep["frames"][3]["last_move"] == {"from_row": -1, "from_col": -1, "to_row": 7, "to_col": 4}


@pytest.mark.parametrize("level", ["nyumon", "chukyuu"])
def test_ai_vs_ai_replay_matches_the_game(level):
    s = new_game(level=level, mode="ai_vs_ai", ai_difficulty_black="easy", ai_difficulty_white="normal")
    gid = s["game_id"]
    for _ in range(60):
        if s["game_over"]:
            break
        r = client.post(f"/game/{gid}/ai-move")
        assert r.status_code == 200, r.text
        s = r.json()
    k = kifu_of(gid)
    assert k["mode"] == "ai_vs_ai" and k["black"] == "easy" and k["white"] == "normal"
    rep = replay(k["kifu"])
    assert len(rep["frames"]) == k["plies"] + 1
    last = rep["frames"][-1]
    for key in ("board", "hand_pieces", "current_player", "phase", "move_count", "game_over", "winner"):
        assert last[key] == s[key], key
    # 共有リンク用の短い形からも同じ棋譜に戻り、同じ局面まで再生できる
    share = rep["share"]
    assert set(share) <= set(URL_SAFE) and len(share) < len(k["kifu"]) * 0.7
    again = replay(share)
    assert again["kifu"] == k["kifu"] and again["frames"][-1]["board"] == last["board"]


URL_SAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


@pytest.mark.parametrize("text", [
    "G1.n.pp.u.",                                                   # 0 手
    "G1.s.ph.wr.m6050",                                             # 投了で終局
    "G1.c.he.bs.t3.sK84sC83dsK04dm6454t2434b34542aY44m0010m8888",  # すべての手の種類・じっくり
    "G1.j.nn.xd.t6.d",                                              # 済だけ・引き分け・とことん
    "G1.n.ee.bl.m8080",                                             # マスの番号の最大
])
def test_share_form_round_trip(text):
    k = kifu_format.parse(text)
    packed = kifu_format.pack(k)
    assert set(packed) <= set(URL_SAFE)
    assert kifu_format.parse(packed).encode() == k.encode()


@pytest.mark.parametrize("bad", [
    "1n", "1xeeuu1", "1nzeuu1", "1neeuq1", "1neeuu2", "1neeuu1!", "1neeuu1A", "1neeuu1fwA", "1neeuu1g",
])
def test_malformed_share_form_rejected(bad):
    with pytest.raises(ValueError):
        kifu_format.parse(bad)
    assert client.post("/game/replay", json={"kifu": bad}).status_code == 400


def test_boushou_token_recorded_and_described():
    s = make_state({(5, 4): [("謀", "black")], (4, 3): [("兵", "white")],
                    (8, 0): [("帥", "black")], (0, 8): [("帥", "white")]},
                   hand={"black": ["兵"]})
    before = make_state({(5, 4): [("謀", "black")], (4, 3): [("兵", "white")],
                         (8, 0): [("帥", "black")], (0, 8): [("帥", "white")]},
                        hand={"black": ["兵"]})
    ok, err = apply_boushou(s, 5, 4, 4, 3, 0)
    assert ok, err
    assert s.kifu == ["b54430"]
    label, last = _describe(before, "b54430")
    assert label == "黒 4-5-2謀 寝返り（兵）"
    assert last == {"from_row": 5, "from_col": 4, "to_row": 4, "to_col": 3}
    assert _apply(before, "b54430") == (True, "")
    assert stack_at(before, 4, 3) == stack_at(s, 4, 3)


def test_capture_and_tsuke_labels():
    s = make_state({(5, 4): [("兵", "black")], (4, 4): [("兵", "white")], (6, 4): [("槍", "black")],
                    (8, 0): [("帥", "black")], (0, 8): [("帥", "white")]})
    assert _describe(s, "m5444")[0] == "黒 5-5-1兵 取り"
    assert _describe(s, "t5444")[0] == "黒 5-5-2兵 ツケ"
    assert _describe(s, "m6454")[0] == "黒 5-6-2槍 ツケ"
    assert _describe(s, "aY33")[0] == "黒 4-4-1槍 新"


def test_capture_tier_keeps_own_pieces_below():
    # 自駒の上に敵駒が 2 段: 取ると敵駒はすべて除かれ、自駒の上（2 段目）に乗る
    s = make_state({(5, 4): [("兵", "black"), ("兵", "black"), ("兵", "black")],
                    (4, 4): [("兵", "black"), ("兵", "white"), ("兵", "white")],
                    (8, 0): [("帥", "black")], (0, 8): [("帥", "white")]})
    assert _describe(s, "m5444")[0] == "黒 5-5-2兵 取り"


def test_label_tier_matches_the_board_after_the_move():
    """AI同士の対局を再生し、どの手も説明文の段 = 指したあとの移動先の高さ"""
    import random
    import re
    from logic.ai.engine import get_ai_move_and_apply
    from logic.game_engine import create_initial_state
    from logic.replay import replay as replay_kifu
    random.seed(3)
    seen = set()
    for level in ("chukyuu", "joukyuu"):
        st = create_initial_state(level, "ai_vs_ai", None, "easy", "easy")
        while not st.game_over and len(st.kifu) < 140:
            ok, _ = get_ai_move_and_apply(st)
            assert ok
        frames = replay_kifu(kifu_format.from_state(st).encode())["frames"]
        for f in frames[1:]:
            m = re.match(r"^[黒白] (\d)-(\d)-(\d)\S", f["label"] or "")
            if not m:
                continue
            col, row, tier = (int(x) for x in m.groups())
            assert len(f["board"][row - 1][col - 1]["stack"]) == tier, f["label"]
            seen.add(tier)
    assert seen >= {1, 2}


@pytest.mark.parametrize("bad", [
    "", "G2.n.pp.u.", "G1.x.pp.u.", "G1.n.pq.u.", "G1.n.pp.zz.", "G1.n.pp.u.m605",
    "G1.n.pp.u.m6090", "G1.n.pp.u.aQ33", "G1.n.pp.u.b54433", "G1.n.pp.u.q", "G1.n.pp.u",
])
def test_malformed_kifu_rejected(bad):
    r = client.post("/game/replay", json={"kifu": bad})
    assert r.status_code in (400, 422)


def test_illegal_move_in_kifu_rejected():
    r = client.post("/game/replay", json={"kifu": "G1.n.pp.u.m6040"})   # 兵は 2 マス進めない
    assert r.status_code == 400
    assert "1 手目" in r.json()["detail"]


def test_kifu_round_trip():
    text = "G1.c.eh.ws.sK84sK04dsY14dm1424"
    assert kifu_format.parse(text).encode() == text
    k = kifu_format.parse("G1.n.pp.xd.")
    assert k.finished and k.winner is None and k.end_reason == "sennichite" and k.mode == "pvp"


def test_too_long_kifu_rejected():
    r = client.post("/game/replay", json={"kifu": "G1.n.pp.u." + "m6050m5060" * (kifu_format.MAX_PLIES // 2 + 1)})
    assert r.status_code == 400 and "長すぎます" in r.json()["detail"]


def test_think_factor_is_recorded_in_kifu():
    s = new_game(level="nyumon", mode="ai_vs_ai", ai_difficulty_black="hard",
                 ai_difficulty_white="easy", think_factor=6)
    k = kifu_of(s["game_id"])
    assert k["kifu"] == "G1.n.he.u.t6." and k["think_factor"] == 6
    rep = replay("G1.n.he.u.t6.m6050")
    assert rep["think_factor"] == 6 and rep["kifu"] == "G1.n.he.u.t6.m6050"
    # 標準のときは設定を書かない（従来の棋譜と同じ）
    assert kifu_format.parse("G1.n.he.u.m6050").think_factor == 1
    assert client.post("/game/replay", json={"kifu": "G1.n.he.u.t2.m6050"}).status_code == 400
