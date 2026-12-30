"""オンライン対戦（/online/...）: ランダム対局・部屋・同期・持ち時間・切断"""

import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from main import app
from online import core
from logic import kifu as kifu_format

client = TestClient(app)

A = "tokenAAAAAAAAAAAAAAA"
B = "tokenBBBBBBBBBBBBBBB"
C = "tokenCCCCCCCCCCCCCCC"


class Clock:
    t = 10_000.0


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    """毎回まっさらな状態・止まった時計から始める（時間は clock.t を進めて動かす）"""
    clock = Clock()
    monkeypatch.setattr(core, "now", lambda: clock.t)
    # 対局開始の画面の間（時計を止める）は、それを確かめるテストだけで使う
    monkeypatch.setattr(core, "INTRO_S", 0.0)
    core.STORE.reset()
    yield clock
    core.STORE.reset()


def h(token):
    return {"X-Online-Token": token}


def detail(r):
    return r.json()["detail"]


def start_random(level="nyumon", open_both=True):
    """ランダム対局を組む。open_both: 2 人とも対局画面を開いた（時計が動き出した）ところまで進める"""
    r1 = client.post("/online/queue", json={"level": level}, headers=h(A))
    assert r1.json()["status"] == "waiting", r1.text
    r2 = client.post("/online/queue", json={"level": level}, headers=h(B))
    assert r2.json()["status"] == "matched", r2.text
    mid = r2.json()["match_id"]
    if open_both:
        open_match(mid)
    return mid


def view(mid, token, **params):
    r = client.get(f"/online/matches/{mid}", params=params, headers=h(token))
    assert r.status_code == 200, r.text
    return r.json()


def open_match(mid):
    """2 人とも対局画面を開く（ここで対局が始まる）"""
    view(mid, A)
    assert view(mid, B)["started"]


def seats(mid):
    """(黒のトークン, 白のトークン)。色はランダムに決まる"""
    return (A, B) if view(mid, A)["you"] == "black" else (B, A)


def move(mid, token, fr, fc, tr, tc):
    return client.post(f"/online/matches/{mid}/move", headers=h(token), json={
        "from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc})


# ── 入口 ─────────────────────────────────────────────────────────────────────

def test_config():
    c = client.get("/online/config").json()
    assert c["levels"] == ["nyumon", "shokyuu", "chukyuu", "joukyuu"]
    assert {t["id"] for t in c["time_controls"]} == {"short", "normal", "long"}
    assert c["random_time_control"]["id"] == "normal"
    assert c["name_max"] == 10


@pytest.mark.parametrize("headers", [{}, {"X-Online-Token": "short"}, {"X-Online-Token": "bad token!!!!!!!!!!"}])
def test_token_required(headers):
    r = client.post("/online/queue", json={"level": "nyumon"}, headers=headers)
    assert r.status_code == 401
    assert "識別子" in detail(r)["message"]


def test_guest_name_is_stable_and_hides_token():
    assert core.guest_name(A) == core.guest_name(A)
    assert core.guest_name(A).startswith("ゲスト") and A not in core.guest_name(A)


@pytest.mark.parametrize("raw, expected", [
    (None, None), ("", None), ("   ", None),
    ("  たろう  ", "たろう"),
    ("た\u200bろう", "たろう"),                  # 見えない文字は除く
    ("た\nろ\tう", "た ろ う"),                  # 改行・タブは空白 1 つに
    ("a    b", "a b"),
    ("\x00\x07\u202e", None),                   # 制御文字・向きを変える文字だけ
    ("あいうえおかきくけこさ", "あいうえおかきくけこ"),   # 10 文字で切る
    ("😀なまえ", "😀なまえ"),
])
def test_clean_name(raw, expected):
    assert core.clean_name(raw) == expected


def test_names_from_profile_in_random_match():
    client.post("/online/queue", json={"level": "nyumon", "name": "たろう"}, headers=h(A))
    r = client.post("/online/queue", json={"level": "nyumon", "name": " はなこ "}, headers=h(B))
    mid = r.json()["match_id"]
    va, vb = view(mid, A), view(mid, B)
    assert va["players"][va["you"]]["name"] == "たろう"
    assert vb["players"][vb["you"]]["name"] == "はなこ"
    assert {c: p["name"] for c, p in va["players"].items()} == {c: p["name"] for c, p in vb["players"].items()}


def test_names_in_room_and_guest_name_without_one():
    code = client.post("/online/rooms", json={"level": "nyumon", "name": "たろう"}, headers=h(A)).json()["code"]
    # 名前を送らない（前の版の画面）→「ゲスト1234」
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    v = view(mid, B)
    other = "white" if v["you"] == "black" else "black"
    assert v["players"][v["you"]]["name"] == core.guest_name(B)
    assert v["players"][other]["name"] == "たろう"


def test_join_room_with_name():
    code = client.post("/online/rooms", json={"level": "nyumon"}, headers=h(A)).json()["code"]
    mid = client.post(f"/online/rooms/{code}/join", json={"name": "はなこ"}, headers=h(B)).json()["match_id"]
    v = view(mid, A)
    other = "white" if v["you"] == "black" else "black"
    assert v["players"][v["you"]]["name"] == core.guest_name(A)
    assert v["players"][other]["name"] == "はなこ"


def test_name_too_long_is_rejected():
    r = client.post("/online/queue", json={"level": "nyumon", "name": "x" * 101}, headers=h(A))
    assert r.status_code == 422
    assert client.get("/online/queue", headers=h(A)).json()["status"] == "none"


def test_online_can_be_disabled():
    code = ("import os; os.environ['ONLINE_ENABLED']='0'; from main import app; "
            "print(any(getattr(r, 'path', '').startswith('/online') for r in app.routes))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# ── ランダム対局 ─────────────────────────────────────────────────────────────

def test_random_match_pairs_two_players():
    mid = start_random()
    q = client.get("/online/queue", headers=h(A)).json()
    assert q == {"status": "matched", "match_id": mid}
    va, vb = view(mid, A), view(mid, B)
    assert {va["you"], vb["you"]} == {"black", "white"}
    assert va["kind"] == "random" and va["state"]["level"] == "nyumon"
    assert va["state"]["mode"] == "pvp" and va["state"]["current_player"] == "black"
    assert va["clock"]["time_control"]["id"] == "normal"
    assert va["players"]["black"]["name"].startswith("ゲスト")


def test_random_match_only_same_level():
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    r = client.post("/online/queue", json={"level": "joukyuu"}, headers=h(B))
    assert r.json()["status"] == "waiting"
    assert client.get("/online/queue", headers=h(A)).json()["status"] == "waiting"


def test_random_match_never_pairs_with_self():
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    r = client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    assert r.json()["status"] == "waiting"
    assert len(core.STORE.queue) == 1


def test_stale_queue_entry_is_skipped(fresh_store):
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    fresh_store.t += core.QUEUE_STALE_S + 1      # A は待ちを確かめに来なくなった（画面を閉じた）
    r = client.post("/online/queue", json={"level": "nyumon"}, headers=h(B))
    assert r.json()["status"] == "waiting"
    assert client.get("/online/queue", headers=h(A)).json()["status"] == "none"


def test_polling_keeps_queue_entry_alive(fresh_store):
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    for _ in range(3):
        fresh_store.t += core.QUEUE_STALE_S - 5
        assert client.get("/online/queue", headers=h(A)).json()["status"] == "waiting"
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(B)).json()["status"] == "matched"


def test_cancel_queue():
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    assert client.delete("/online/queue", headers=h(A)).json() == {"status": "none"}
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(B)).json()["status"] == "waiting"


def test_cancel_after_matched_returns_match():
    """やめるを押したときにはもう相手が見つかっていた → その対局に入る（相手を置き去りにしない）"""
    mid = start_random()
    assert client.delete("/online/queue", headers=h(A)).json() == {"status": "matched", "match_id": mid}


def test_queue_long_poll_returns_when_matched():
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    r = client.get("/online/queue", params={"wait": 0.3}, headers=h(A))
    assert r.json()["status"] == "waiting"


def test_cannot_start_second_game_while_playing():
    mid = start_random()
    r = client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    assert r.status_code == 409 and detail(r)["match_id"] == mid
    r = client.post("/online/rooms", json={"level": "nyumon"}, headers=h(B))
    assert r.status_code == 409 and detail(r)["match_id"] == mid
    assert client.get("/online/active", headers=h(A)).json() == {"match_id": mid}
    assert client.get("/online/active", headers=h(C)).json() == {"match_id": None}


# ── 部屋 ────────────────────────────────────────────────────────────────────

def make_room(level="chukyuu", tc="short"):
    r = client.post("/online/rooms", json={"level": level, "time_control": tc}, headers=h(A))
    assert r.status_code == 200, r.text
    return r.json()


def test_room_flow():
    room = make_room()
    code = room["code"]
    assert len(code) == 6 and room["status"] == "waiting" and room["is_host"]
    assert all(ch in core.ROOM_CODE_CHARS for ch in code)
    # 相手は入る前に部屋の設定を見られる
    info = client.get(f"/online/rooms/{code}", headers=h(B)).json()
    assert info["status"] == "waiting" and not info["is_host"]
    assert info["level"] == "chukyuu" and info["time_control"]["id"] == "short"
    joined = client.post(f"/online/rooms/{code.lower()}/join", headers=h(B)).json()   # 小文字でも入れる
    assert joined["status"] == "matched"
    mid = joined["match_id"]
    host = client.get(f"/online/rooms/{code}", params={"wait": 1}, headers=h(A)).json()
    assert host["status"] == "matched" and host["match_id"] == mid
    v = view(mid, A)
    assert v["kind"] == "room" and v["room_code"] == code
    assert v["state"]["phase"] == "setup" and v["clock"]["time_control"]["id"] == "short"
    # 3 人目は入れないし、対局 ID も見えない
    r = client.post(f"/online/rooms/{code}/join", headers=h(C))
    assert r.status_code == 409
    assert "match_id" not in client.get(f"/online/rooms/{code}", headers=h(C)).json()
    assert client.get(f"/online/matches/{mid}", headers=h(C)).status_code == 403
    # 入った人がもう一度押しても同じ対局
    assert client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"] == mid


def test_room_errors():
    code = make_room()["code"]
    assert client.post(f"/online/rooms/{code}/join", headers=h(A)).status_code == 400   # 自分の部屋
    assert client.post("/online/rooms/ZZZZZZ/join", headers=h(B)).status_code == 404
    assert client.delete(f"/online/rooms/{code}", headers=h(B)).status_code == 403
    assert client.delete(f"/online/rooms/{code}", headers=h(A)).json()["status"] == "closed"
    assert client.post(f"/online/rooms/{code}/join", headers=h(B)).status_code == 410
    assert client.post("/online/rooms", json={"level": "nope"}, headers=h(A)).status_code == 422


def test_room_closes_when_host_leaves(fresh_store):
    code = make_room()["code"]
    fresh_store.t += core.ROOM_HOST_STALE_S + 1
    r = client.post(f"/online/rooms/{code}/join", headers=h(B))
    assert r.status_code == 410


def test_room_host_polling_keeps_room_open(fresh_store):
    code = make_room()["code"]
    for _ in range(3):
        fresh_store.t += core.ROOM_HOST_STALE_S - 10
        assert client.get(f"/online/rooms/{code}", headers=h(A)).json()["status"] == "waiting"
    assert client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["status"] == "matched"


def test_new_room_closes_old_one():
    old = make_room()["code"]
    new = make_room()["code"]
    assert old != new
    assert client.get(f"/online/rooms/{old}", headers=h(A)).json()["status"] == "closed"


def test_host_waiting_in_queue_closes_room():
    """部屋を作ったあとランダム対局を待ち始めたら、部屋は閉じる（同時に 2 局にならないように）"""
    code = make_room()["code"]
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    assert client.post(f"/online/rooms/{code}/join", headers=h(B)).status_code == 410


# ── 対局の同期 ───────────────────────────────────────────────────────────────

def test_moves_sync_between_players():
    mid = start_random()
    black, white = seats(mid)
    v0 = view(mid, white)["version"]
    assert move(mid, white, 2, 0, 3, 0).status_code == 409          # 相手の手番
    r = move(mid, black, 6, 0, 5, 0)
    assert r.status_code == 200, r.text
    after = view(mid, white, since=v0, timeout=5)                    # 待っていた白に届く
    assert after["version"] > v0 and after["state"]["current_player"] == "white"
    assert after["state"]["last_move"] == {"from_row": 6, "from_col": 0, "to_row": 5, "to_col": 0}
    assert after["state"]["kifu"]["plies"] == 1
    assert move(mid, white, 2, 0, 3, 0).status_code == 200
    assert move(mid, white, 3, 0, 4, 0).status_code == 409            # 2 手続けては指せない


def test_long_poll_times_out_without_change():
    mid = start_random()
    v = view(mid, A)["version"]
    assert view(mid, A, since=v, timeout=0.3)["version"] == v


def test_illegal_move_is_400_and_changes_nothing():
    mid = start_random()
    black, _ = seats(mid)
    v = view(mid, black)["version"]
    r = move(mid, black, 6, 0, 2, 0)
    assert r.status_code == 400 and detail(r)["message"]
    assert view(mid, black)["version"] == v


def test_valid_moves_and_arata():
    mid = start_random()
    black, _ = seats(mid)
    vm = client.get(f"/online/matches/{mid}/valid-moves", params={"row": 6, "col": 0}, headers=h(black)).json()
    assert [5, 0] in vm["valid_moves"]
    assert client.get(f"/online/matches/{mid}/valid-moves", params={"row": 9, "col": 0},
                      headers=h(black)).status_code == 422
    assert "valid_positions" in client.get(f"/online/matches/{mid}/valid-arata", headers=h(black)).json()
    assert client.get(f"/online/matches/{mid}/valid-moves", params={"row": 6, "col": 0},
                      headers=h(C)).status_code == 403


def test_unknown_match_404():
    assert client.get("/online/matches/nope", headers=h(A)).status_code == 404
    assert client.get("/online/matches/nope", params={"since": 1}, headers=h(A)).status_code == 404


def test_resign_any_time_and_frees_players():
    mid = start_random()
    black, white = seats(mid)
    r = client.post(f"/online/matches/{mid}/resign", headers=h(white))    # 相手の手番でも投了できる
    s = r.json()["state"]
    assert s["game_over"] and s["winner"] == "black" and s["end_reason"] == "resign"
    assert s["kifu"]["kifu"].startswith("G1.n.pp.br.")
    assert client.post(f"/online/matches/{mid}/resign", headers=h(black)).status_code == 409
    assert move(mid, black, 6, 0, 5, 0).status_code == 409
    assert client.get("/online/active", headers=h(A)).json() == {"match_id": None}
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(A)).json()["status"] == "waiting"


def test_move_limit_is_draw(monkeypatch):
    monkeypatch.setattr(core, "MAX_MOVES", 2)
    mid = start_random()
    black, white = seats(mid)
    assert move(mid, black, 6, 0, 5, 0).status_code == 200
    s = move(mid, white, 2, 0, 3, 0).json()["state"]
    assert s["game_over"] and s["winner"] is None and s["end_reason"] == "move_limit"


def test_setup_phase_turns():
    code = make_room(level="chukyuu")["code"]
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    open_match(mid)
    black, white = seats(mid)
    pos = client.get(f"/online/matches/{mid}/setup/valid-positions", headers=h(black)).json()["valid_positions"]
    assert pos
    r0, c0 = pos[0]
    place = {"piece_type": "帥", "to_row": r0, "to_col": c0}
    assert client.post(f"/online/matches/{mid}/setup/place", json=place, headers=h(white)).status_code == 409
    r = client.post(f"/online/matches/{mid}/setup/place", json=place, headers=h(black))
    assert r.status_code == 200, r.text
    assert r.json()["state"]["current_player"] == "white"
    assert client.post(f"/online/matches/{mid}/setup/done", headers=h(black)).status_code == 409


# ── 持ち時間・切断 ───────────────────────────────────────────────────────────

def test_clock_charges_only_the_mover(fresh_store):
    mid = start_random()
    black, white = seats(mid)
    fresh_store.t += 60
    view(mid, black)                                   # 考えている間も画面は見に来ている
    fresh_store.t += 40
    v = move(mid, black, 6, 0, 5, 0).json()
    assert v["clock"]["main_ms"] == {"black": 500_000, "white": 600_000}
    assert v["clock"]["running"] == "white"
    fresh_store.t += 7
    v = view(mid, black)
    assert v["clock"]["main_ms"]["white"] == 593_000
    assert v["clock"]["deadline_ms"] == (593 + 30) * 1000


def think(clock, mid, seconds):
    """seconds 秒考える。その間も 2 人の画面は 30 秒ごとに対局を見に来ている"""
    while seconds > 0:
        step = min(30, seconds)
        clock.t += step
        seconds -= step
        view(mid, A)
        view(mid, B)


def test_byoyomi_then_timeout(fresh_store):
    mid = start_random()
    black, white = seats(mid)
    think(fresh_store, mid, 600 + 25)                  # 持ち時間を使い切り、秒読み 30 秒のうち 25 秒で指す
    assert move(mid, black, 6, 0, 5, 0).status_code == 200
    think(fresh_store, mid, 600 + 20)
    assert move(mid, white, 2, 0, 3, 0).status_code == 200
    v = view(mid, black)
    assert v["clock"]["main_ms"] == {"black": 0, "white": 0} and v["clock"]["deadline_ms"] == 30_000
    fresh_store.t += 30 + core.GRACE_S - 0.1           # 猶予のうちに届いた手は受け付ける
    assert move(mid, black, 5, 0, 4, 0).status_code == 200
    fresh_store.t += 30 + core.GRACE_S + 0.1           # 白が秒読みを使い切った
    v = view(mid, black)                               # 黒が見に来たときに判定される
    s = v["state"]
    assert s["game_over"] and s["winner"] == "black" and s["end_reason"] == "timeout"
    assert v["clock"]["running"] is None and v["clock"]["deadline_ms"] is None
    assert s["kifu"]["finished"] and s["kifu"]["end_reason"] == "timeout"
    assert move(mid, white, 3, 0, 4, 1).status_code == 409


def test_late_move_after_deadline_is_rejected(fresh_store):
    """時間切れの後に届いた手は受け付けず、その場で時間切れ負けにする"""
    mid = start_random()
    black, white = seats(mid)
    think(fresh_store, mid, 600 + 30)
    fresh_store.t += core.GRACE_S + 0.1
    r = move(mid, black, 6, 0, 5, 0)
    assert r.status_code == 409
    s = view(mid, black)["state"]
    assert s["end_reason"] == "timeout" and s["winner"] == "white" and s["kifu"]["plies"] == 0


def test_timeout_detected_by_long_poll(fresh_store):
    mid = start_random()
    black, white = seats(mid)
    v = view(mid, white)["version"]
    fresh_store.t += 600 + 30 + core.GRACE_S + 1
    after = view(mid, white, since=v, timeout=2)
    assert after["state"]["end_reason"] == "timeout" and after["state"]["winner"] == "white"


def test_disconnect_loses_only_on_own_turn(fresh_store):
    mid = start_random()
    black, white = seats(mid)
    assert move(mid, black, 6, 0, 5, 0).status_code == 200
    # 黒（手番でない）が来なくなっても負けにならない。白は見に来ている
    for _ in range(4):
        fresh_store.t += 30
        view(mid, white)
    assert not view(mid, white)["state"]["game_over"]
    assert move(mid, white, 2, 0, 3, 0).status_code == 200
    # 手番の黒が DISCONNECT_LOSS_S 来なければ切断負け（持ち時間は残っている）
    fresh_store.t += core.DISCONNECT_LOSS_S + 1
    v = view(mid, white)
    assert v["state"]["end_reason"] == "disconnect" and v["state"]["winner"] == "white"
    assert v["players"]["black"]["connected"] is False


def test_polling_player_is_not_disconnected(fresh_store):
    mid = start_random()
    black, white = seats(mid)
    for _ in range(6):                                 # 考えているだけ（見には来ている）
        fresh_store.t += 30
        view(mid, black)
        view(mid, white)
    v = view(mid, white)
    assert not v["state"]["game_over"] and v["players"]["black"]["connected"]


def test_finished_match_is_removed_later(fresh_store):
    mid = start_random()
    client.post(f"/online/matches/{mid}/resign", headers=h(A))
    fresh_store.t += core.FINISHED_TTL_S + core.SWEEP_INTERVAL_S + 1
    client.get("/online/active", headers=h(C))         # 片付けを動かす
    assert client.get(f"/online/matches/{mid}", headers=h(A)).status_code == 404


def test_sweep_ends_abandoned_match(fresh_store):
    """2 人とも来なくなった対局も、片付けのときに終局する（いつまでも残らない）"""
    mid = start_random()
    fresh_store.t += core.DISCONNECT_LOSS_S + core.SWEEP_INTERVAL_S + 1
    core.STORE.sweep()
    m = core.STORE.matches[mid]
    assert m.state.game_over and m.state.end_reason == "disconnect"
    assert core.STORE.active == {}


# ── 2 人がそろってから始まる ─────────────────────────────────────────────────

def test_clock_waits_until_both_open(fresh_store):
    mid = start_random(open_both=False)
    va = view(mid, A)
    assert not va["started"] and va["clock"]["running"] is None
    assert va["join_deadline_ms"] == core.JOIN_TIMEOUT_S["random"] * 1000
    assert va["players"][("white" if va["you"] == "black" else "black")]["connected"] is False
    r = client.post(f"/online/matches/{mid}/move", headers=h(A), json={
        "from_row": 6, "from_col": 0, "to_row": 5, "to_col": 0})
    assert r.status_code == 409 and "待って" in detail(r)["message"]
    fresh_store.t += 20
    vb = view(mid, B)                                  # 2 人目が開いた → 始まる
    assert vb["started"] and vb["version"] > va["version"] and vb["join_deadline_ms"] is None
    assert vb["clock"]["running"] == "black"
    assert vb["clock"]["main_ms"] == {"black": 600_000, "white": 600_000}   # 待っていた 20 秒は引かない
    # 待っていた A の待ち受けにも届く
    assert view(mid, A, since=va["version"], timeout=5)["started"]


def test_random_match_aborted_if_opponent_never_opens(fresh_store):
    mid = start_random(open_both=False)
    v = view(mid, A)["version"]
    fresh_store.t += core.JOIN_TIMEOUT_S["random"] + 1
    s = view(mid, A, since=v, timeout=2)["state"]
    assert s["game_over"] and s["end_reason"] == "aborted" and s["winner"] is None
    assert s["kifu"]["finished"] is False and s["kifu"]["plies"] == 0   # 棋譜には残らない
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(A)).json()["status"] == "waiting"


def test_room_host_away_while_sending_invite(fresh_store):
    """部屋を作った人が LINE で招待リンクを送っている間（画面が止まっている間）に相手が入っても、
    戻ってきてから時計が動き出す"""
    code = client.post("/online/rooms", json={"level": "nyumon"}, headers=h(A)).json()["code"]
    fresh_store.t += 5 * 60                            # 5 分 LINE を使っていた
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    assert not view(mid, B)["started"]
    fresh_store.t += 2 * 60                            # さらに 2 分後に戻ってきた
    room = client.get(f"/online/rooms/{code}", headers=h(A)).json()
    assert room["status"] == "matched" and room["match_id"] == mid
    v = view(mid, A)
    assert v["started"] and not v["state"]["game_over"]
    assert v["clock"]["main_ms"] == {"black": 600_000, "white": 600_000}


def test_room_aborted_if_host_never_returns(fresh_store):
    code = client.post("/online/rooms", json={"level": "nyumon"}, headers=h(A)).json()["code"]
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    view(mid, B)
    fresh_store.t += core.JOIN_TIMEOUT_S["room"] + 1
    s = view(mid, B)["state"]
    assert s["end_reason"] == "aborted" and s["winner"] is None


def test_long_poll_alone_also_counts_as_opening():
    """対局画面の最初の取得をせずに待ち受けから始めても、来たことになって対局が始まる"""
    mid = start_random(open_both=False)
    v = view(mid, A)["version"]
    after = view(mid, B, since=v, timeout=5)
    assert after["started"] and after["version"] > v


def test_leave_before_start_is_abort_not_loss():
    mid = start_random(open_both=False)
    view(mid, A)
    s = client.post(f"/online/matches/{mid}/resign", headers=h(A)).json()["state"]
    assert s["game_over"] and s["end_reason"] == "aborted" and s["winner"] is None


def test_abort_before_start():
    mid = start_random(open_both=False)
    view(mid, A)
    s = client.post(f"/online/matches/{mid}/abort", headers=h(A)).json()["state"]
    assert s["game_over"] and s["end_reason"] == "aborted" and s["winner"] is None
    # もう一度押しても・相手が押しても、終わった対局をそのまま返す
    assert client.post(f"/online/matches/{mid}/abort", headers=h(A)).status_code == 200
    assert client.post(f"/online/matches/{mid}/abort", headers=h(B)).json()["state"]["end_reason"] == "aborted"
    assert client.get("/online/active", headers=h(A)).json() == {"match_id": None}


def test_abort_after_start_is_refused_not_a_loss():
    """取りやめを押した瞬間に相手が来ていた: 負けにせず 409（対局は続く）"""
    mid = start_random()
    r = client.post(f"/online/matches/{mid}/abort", headers=h(A))
    assert r.status_code == 409 and "始まりました" in detail(r)["message"]
    v = view(mid, A)
    assert not v["state"]["game_over"] and v["started"]


def test_abort_does_not_start_the_clock():
    """取りやめは「対局画面を開いた」ことにしない（開いていない人の取りやめで対局が始まらない）"""
    mid = start_random(open_both=False)
    view(mid, B)
    s = client.post(f"/online/matches/{mid}/abort", headers=h(A)).json()
    assert s["state"]["end_reason"] == "aborted" and not s["started"]


# ── 棋譜 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason,code", [("timeout", "t"), ("disconnect", "c")])
def test_kifu_online_end_reasons_round_trip(reason, code):
    k = kifu_format.Kifu(level="nyumon", black="human", white="human", finished=True,
                         winner="white", end_reason=reason, moves=["m6050"])
    text = k.encode()
    assert text == f"G1.n.pp.w{code}.m6050"
    assert kifu_format.parse(text) == k
    assert kifu_format.unpack(kifu_format.pack(k)) == k


def test_online_kifu_replays():
    mid = start_random()
    black, white = seats(mid)
    move(mid, black, 6, 0, 5, 0)
    move(mid, white, 2, 0, 3, 0)
    s = client.post(f"/online/matches/{mid}/resign", headers=h(black)).json()["state"]
    r = client.post("/game/replay", json={"kifu": s["kifu"]["kifu"]})
    assert r.status_code == 200, r.text


# ── 同時に届いた操作 ─────────────────────────────────────────────────────────

def _concurrent(fn, n):
    import threading
    results, barrier = [], threading.Barrier(n)

    def run():
        barrier.wait()
        results.append(fn())

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_double_submit_applies_once():
    mid = start_random()
    black, _ = seats(mid)
    rs = _concurrent(lambda: move(mid, black, 6, 0, 5, 0), n=4)
    assert sorted(r.status_code for r in rs) == [200, 409, 409, 409]
    assert view(mid, black)["state"]["kifu"]["plies"] == 1


def test_many_players_pair_up_without_duplicates():
    tokens = [f"tokenP{i:02d}xxxxxxxxxxxx" for i in range(10)]
    import threading
    lock, order = threading.Lock(), iter(tokens)

    def join():
        with lock:
            tk = next(order)
        return client.post("/online/queue", json={"level": "nyumon"}, headers=h(tk)).json()

    _concurrent(join, n=10)
    mids = {}
    for tk in tokens:
        q = client.get("/online/queue", headers=h(tk)).json()
        assert q["status"] == "matched"
        mids.setdefault(q["match_id"], []).append(tk)
    assert len(mids) == 5 and all(len(v) == 2 for v in mids.values())


# ── レーティング ─────────────────────────────────────────────────────────────

def me(token):
    r = client.get("/online/me", headers=h(token))
    assert r.status_code == 200, r.text
    return r.json()


def set_rating(token, value, games=30):
    core.STORE.ratings.cache[token] = core.rating_mod.Rating(value, games)


def test_new_player_starts_at_1500():
    assert me(A) == {"rating": 1500, "games": 0, "wins": 0, "losses": 0, "draws": 0,
                     "pool": "all", "persistent": False}


def test_random_match_moves_ratings_and_shows_them():
    mid = start_random()
    black, white = seats(mid)
    v = view(mid, black)
    assert v["rated"] and v["rating_change"] is None
    assert v["players"]["black"]["rating"]["rating"] == 1500 and v["players"]["white"]["rating"]["games"] == 0
    s = client.post(f"/online/matches/{mid}/resign", headers=h(white)).json()
    # 初めての人どうし（K = 40）: 勝った方 +20、負けた方 −20
    assert s["rating_change"] == {"black": {"before": 1500, "after": 1520, "delta": 20},
                                  "white": {"before": 1500, "after": 1480, "delta": -20}}
    assert view(mid, black)["rating_change"] == s["rating_change"]
    assert me(black)["rating"] == 1520 and me(black)["wins"] == 1 and me(black)["games"] == 1
    assert me(white)["rating"] == 1480 and me(white)["losses"] == 1
    # 次の対局の欄には新しいレーティングが出る
    mid2 = start_random()
    assert view(mid2, black)["players"][view(mid2, black)["you"]]["rating"]["rating"] == 1520


def test_natural_end_moves_ratings():
    """帥を取って終わった対局も動く"""
    from tests.helpers import make_state
    mid = start_random()
    black, white = seats(mid)
    m = core.STORE.matches[mid]
    m.state = make_state({(5, 4): [("大", "black")], (4, 4): [("帥", "white")], (8, 0): [("帥", "black")]},
                         level="nyumon")
    s = move(mid, black, 5, 4, 4, 4).json()
    assert s["state"]["game_over"] and s["state"]["winner"] == "black"
    assert s["rating_change"]["black"]["delta"] == 20


def test_draw_between_equals_changes_nothing(monkeypatch):
    monkeypatch.setattr(core, "MAX_MOVES", 2)
    mid = start_random()
    black, white = seats(mid)
    move(mid, black, 6, 0, 5, 0)
    s = move(mid, white, 2, 0, 3, 0).json()
    assert s["state"]["end_reason"] == "move_limit"
    assert s["rating_change"]["black"]["delta"] == 0
    assert me(black)["draws"] == 1 and me(black)["rating"] == 1500


def test_room_and_aborted_matches_are_not_rated(fresh_store):
    code = client.post("/online/rooms", json={"level": "nyumon"}, headers=h(A)).json()["code"]
    mid = client.post(f"/online/rooms/{code}/join", headers=h(B)).json()["match_id"]
    open_match(mid)
    s = client.post(f"/online/matches/{mid}/resign", headers=h(A)).json()
    assert s["rated"] is False and s["rating_change"] is None
    # ランダム対局でも、始まる前に終わった（不成立）ものは動かさない
    mid = start_random(open_both=False)
    view(mid, A)
    s = client.post(f"/online/matches/{mid}/resign", headers=h(A)).json()
    assert s["state"]["end_reason"] == "aborted" and s["rating_change"] is None
    assert me(A)["games"] == 0 and me(B)["games"] == 0


def test_experienced_player_moves_less():
    set_rating(A, 1500, games=30)
    set_rating(B, 1500, games=30)
    mid = start_random()
    black, white = seats(mid)
    s = client.post(f"/online/matches/{mid}/resign", headers=h(white)).json()
    assert s["rating_change"]["black"]["delta"] == 10   # K = 20


def test_matchmaking_prefers_closest_rating():
    set_rating(A, 1500)
    set_rating(C, 1560)
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(A)).json()["status"] == "waiting"
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(C)).json()["status"] == "matched"
    core.STORE.reset()
    # 先に待っている人より、レーティングの近い人と組む
    set_rating(A, 1500)
    set_rating(C, 1620)
    set_rating(B, 1600)
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(C))   # A と 120 差: 組めるが…
    assert client.get("/online/queue", headers=h(A)).json()["status"] == "matched"
    core.STORE.reset()
    set_rating(A, 1500)
    set_rating(C, 1640)
    set_rating(B, 1630)
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(A))
    client.post("/online/queue", json={"level": "nyumon"}, headers=h(C))   # A と 140 差（上限 150 以内）
    # C はもう A と組んでいる。B が来ても C とは組めない
    assert client.get("/online/queue", headers=h(C)).json()["status"] == "matched"


def test_far_ratings_pair_after_waiting(fresh_store):
    set_rating(A, 1500)
    set_rating(B, 1900)
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(A)).json()["status"] == "waiting"
    assert client.post("/online/queue", json={"level": "nyumon"}, headers=h(B)).json()["status"] == "waiting"
    fresh_store.t += 5        # 上限 150 + 25 × 5 = 275 → まだ組めない
    assert client.get("/online/queue", headers=h(A)).json()["status"] == "waiting"
    fresh_store.t += 7        # 12 秒待った A の上限 450 → 400 差の B と組める
    r = client.get("/online/queue", headers=h(B)).json()
    assert r["status"] == "matched"
    assert client.get("/online/queue", headers=h(A)).json() == r


def test_rating_window():
    assert core.rating_window(0) == 150
    assert core.rating_window(10) == 400
    assert core.rating_window(core.RATING_WINDOW_ANY_S) == float("inf")


def test_clock_starts_after_the_intro(fresh_store, monkeypatch):
    """2 人がそろってから INTRO_S 秒（対局開始の画面）は時計を動かさない"""
    monkeypatch.setattr(core, "INTRO_S", 4.0)
    mid = start_random(open_both=False)
    view(mid, A)
    v = view(mid, B)
    assert v["started"] and v["intro_ms"] == 4000
    fresh_store.t += 3
    v = view(mid, A)
    assert v["intro_ms"] == 1000 and v["clock"]["main_ms"]["black"] == 600_000
    fresh_store.t += 11
    v = view(mid, A)
    assert v["intro_ms"] == 0 and v["clock"]["main_ms"]["black"] == 590_000
    black, white = seats(mid)
    assert move(mid, black, 6, 0, 5, 0).json()["clock"]["main_ms"]["black"] == 590_000


def test_move_during_intro_costs_no_time(fresh_store, monkeypatch):
    monkeypatch.setattr(core, "INTRO_S", 4.0)
    mid = start_random()
    black, white = seats(mid)
    fresh_store.t += 1
    v = move(mid, black, 6, 0, 5, 0).json()
    assert v["clock"]["main_ms"]["black"] == 600_000 and v["intro_ms"] == 0
