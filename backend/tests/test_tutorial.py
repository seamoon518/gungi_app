"""チュートリアル用の局面から対局を始める API（POST /game/tutorial）"""

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

SUIS = [
    {"row": 8, "col": 4, "owner": "black", "type": "帥"},
    {"row": 0, "col": 4, "owner": "white", "type": "帥"},
]


def tutorial(pieces, **hands):
    return client.post("/game/tutorial", json={"pieces": SUIS + pieces, **hands})


def test_creates_play_phase_game_from_position():
    r = tutorial(
        [{"row": 5, "col": 4, "owner": "black", "type": "砦"},
         {"row": 5, "col": 4, "owner": "black", "type": "兵"}],
        hand_black=["槍"],
    )
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["phase"] == "play" and s["level"] == "nyumon" and s["mode"] == "pvp"
    assert s["current_player"] == "black" and s["ai_player"] is None
    assert [p["type"] for p in s["board"][5][4]["stack"]] == ["砦", "兵"]  # 後に書いた駒が上
    assert [p["type"] for p in s["hand_pieces"]["black"]] == ["槍"]
    assert s["hand_pieces"]["white"] == []


def test_tutorial_game_accepts_normal_moves():
    s = tutorial([{"row": 6, "col": 4, "owner": "black", "type": "大"}]).json()
    # 大で白の帥を取ると黒の勝ち
    r = client.post(f"/game/{s['game_id']}/move", json={
        "from_row": 6, "from_col": 4, "to_row": 0, "to_col": 4, "action": "auto"})
    assert r.status_code == 200, r.text
    assert r.json()["game_over"] and r.json()["winner"] == "black"


def test_rejects_missing_or_extra_sui():
    r = client.post("/game/tutorial", json={"pieces": [
        SUIS[0], {"row": 5, "col": 4, "owner": "white", "type": "兵"}]})
    assert r.status_code == 400
    r = tutorial([{"row": 7, "col": 7, "owner": "black", "type": "帥"}])
    assert r.status_code == 400


def test_rejects_stack_over_nyumon_limit_and_piece_on_sui():
    three = [{"row": 5, "col": 4, "owner": "black", "type": "兵"}] * 3
    assert tutorial(three).status_code == 400
    on_sui = [{"row": 8, "col": 4, "owner": "black", "type": "兵"}]
    assert tutorial(on_sui).status_code == 400


def test_rejects_bad_coordinates_and_piece_types():
    assert tutorial([{"row": 9, "col": 0, "owner": "black", "type": "兵"}]).status_code == 422
    assert tutorial([{"row": 5, "col": 0, "owner": "black", "type": "王"}]).status_code == 422
    assert tutorial([], hand_black=["王"]).status_code == 422
