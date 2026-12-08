"""初期配置で AI が盤に置く枚数のテスト。
hard の中級・上級は陣形の先頭の何枚かだけ置き、それ以外は陣形の 18 枚全部を置く。
後手の AI は、先手がまだ配置中なら全部置く（後手が済を宣言するとその場で対局が始まり、先手の配置を打ち切ってしまうため）。"""
import pytest

from logic.ai.engine import get_ai_move_and_apply, _FORMATION, _DIFFICULTY_PARAMS
from logic.game_engine import apply_setup_place, apply_setup_done, create_initial_state
from logic.setup import has_placed_sui, get_valid_setup_positions

SETUP_N = _DIFFICULTY_PARAMS["hard"].get("setup_n", {})


def _placed(s, player):
    return [st[i] for row in s.board for st in row for i in range(len(st)) if st[i].owner == player]


def _run_setup(level: str, difficulty: str, human: str = "black", human_pieces=None):
    """人は帥から順に、置ける最初のマスへ駒を置く。human_pieces 枚置いたら（None なら手駒がなくなったら）済を宣言する。
    対局が始まるまで進める。"""
    s = create_initial_state(level, "ai", difficulty, human_player=human)
    for _ in range(300):
        if s.phase == "play":
            break
        if s.current_player == s.ai_player:
            ok, err = get_ai_move_and_apply(s)
        elif not has_placed_sui(s.board, human):
            ok, err = apply_setup_place(s, "帥", 8 if human == "black" else 0, 4)
        elif s.hand_pieces[human] and (human_pieces is None or len(_placed(s, human)) < human_pieces):
            valid = get_valid_setup_positions(s.board, human, s.rules.max_stack)
            empty = [p for p in valid if not s.board[p[0]][p[1]]]
            ok, err = apply_setup_place(s, s.hand_pieces[human][0].type.value, *(empty or valid)[0])
        else:
            ok, err = apply_setup_done(s)
        assert ok, err
    assert s.phase == "play"
    return s


def _assert_first_n(s, player, n):
    """盤上の駒が陣形の先頭 n 枚と同じ種類の組み合わせで、残りの陣形の駒は手駒に残っている"""
    on_board = _placed(s, player)
    assert len(on_board) == n
    assert sorted(p.type.value for p in on_board) == sorted(pt.value for _, _, pt in _FORMATION[:n])
    kept = sorted(p.type.value for p in s.hand_pieces[player])
    for pt in (pt.value for _, _, pt in _FORMATION[n:]):
        assert pt in kept


def test_setup_n_is_hard_only_and_reduces_pieces():
    assert SETUP_N, "hard should keep some pieces in hand at 中級・上級"
    assert set(SETUP_N) <= {"chukyuu", "joukyuu"}
    assert all(1 <= n < len(_FORMATION) for n in SETUP_N.values())
    assert "setup_n" not in _DIFFICULTY_PARAMS["easy"]
    assert "setup_n" not in _DIFFICULTY_PARAMS["normal"]


@pytest.mark.parametrize("level", sorted(SETUP_N))
def test_hard_first_player_places_first_n(level):
    """先手の AI は n 枚置いたら済を宣言する（後手の人はそのあとも手駒を全部置ける）"""
    s = _run_setup(level, "hard", human="white")
    _assert_first_n(s, "black", SETUP_N[level])
    assert not s.hand_pieces["white"]


@pytest.mark.parametrize("level", sorted(SETUP_N))
def test_hard_second_player_places_first_n_after_human_done(level):
    """先手の人が先に済を宣言したら、後手の AI は n 枚置いて済を宣言する"""
    s = _run_setup(level, "hard", human="black", human_pieces=1)
    _assert_first_n(s, "white", SETUP_N[level])


@pytest.mark.parametrize("level", sorted(SETUP_N))
def test_hard_second_player_does_not_cut_human_setup(level):
    """先手の人が配置を続けている間、後手の AI は陣形の 18 枚を置き終えるまで済を宣言しない"""
    s = _run_setup(level, "hard", human="black")
    assert len(_placed(s, "white")) == len(_FORMATION) == 18
    assert len(_placed(s, "black")) >= 18


@pytest.mark.parametrize("level", sorted(SETUP_N))
def test_hard_second_player_stops_when_human_declares(level):
    """先手の人が途中で済を宣言したら、後手の AI はそれ以上置かない（既に n 枚以上置いていれば、その場で済）"""
    k = SETUP_N[level] + 2
    s = _run_setup(level, "hard", human="black", human_pieces=k)
    assert len(_placed(s, "black")) == k
    assert len(_placed(s, "white")) == k


@pytest.mark.parametrize("level", sorted(SETUP_N))
def test_ai_vs_ai_hard_both_place_first_n(level):
    """AI 同士（両方 hard）: 先手が n 枚で済を宣言し、後手も n 枚で済を宣言する"""
    s = create_initial_state(level, "ai_vs_ai", None, "hard", "hard")
    for _ in range(100):
        if s.phase == "play":
            break
        ok, err = get_ai_move_and_apply(s)
        assert ok, err
    assert s.phase == "play"
    for player in ("black", "white"):
        _assert_first_n(s, player, SETUP_N[level])


@pytest.mark.parametrize("human", ["black", "white"])
@pytest.mark.parametrize("level,difficulty", [(lv, "hard") for lv in ("chukyuu", "joukyuu") if lv not in SETUP_N]
                         + [("chukyuu", "normal"), ("chukyuu", "easy"), ("joukyuu", "normal")])
def test_other_settings_place_all_18(level, difficulty, human):
    # 人が先手なら 1 枚で済を宣言し（後手の AI が自分だけで置く場面）、人が後手なら手駒を全部置く
    s = _run_setup(level, difficulty, human, human_pieces=1 if human == "black" else None)
    assert len(_placed(s, s.ai_player)) == len(_FORMATION) == 18
