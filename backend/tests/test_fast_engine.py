"""Numba 版エンジンが Python 版と同じ合法手・指し手結果・ハッシュ・評価値を出すことの確認"""

import random

import numpy as np
import pytest

from logic.ai import fast
from logic.ai.fast import core
from logic.ai.fast.tables import state_to_arrays, weights_to_arrays, decode_move, PT_INDEX
from logic.ai.search import get_all_game_moves, _make_search_copy, _apply_move_inplace
from logic.ai.evaluate import evaluate
from logic.ai.weights import load_weights
from logic.game_engine import create_initial_state
from logic.ai.engine import get_ai_move_and_apply
from logic.zobrist import HASHER

pytestmark = pytest.mark.skipif(not fast.available(), reason="numba が使えない環境")

W2 = load_weights("tier2")


def _positions(seed: int, n_plies: int = 60):
    """ランダムな手で進めた局面を集める（全ルール）。"""
    rng = random.Random(seed)
    out = []
    for level in ("nyumon", "shokyuu", "chukyuu", "joukyuu"):
        s = create_initial_state(level, "ai_vs_ai", None, "easy", "easy")
        while s.phase == "setup":
            get_ai_move_and_apply(s)
        for _ in range(n_plies):
            moves = get_all_game_moves(s, s.current_player)
            if not moves or s.game_over:
                break
            ns = _make_search_copy(s)
            _apply_move_inplace(ns, rng.choice(moves))
            if ns.game_over:
                break
            s.board, s.hand_pieces, s.current_player = ns.board, ns.hand_pieces, ns.current_player
            out.append(_make_search_copy(s))
    return out


def _to_py(board, heights, hands):
    bd = [[[(PT_INDEX_INV[(int(board[r, c, k]) - 1) >> 1], "black" if (int(board[r, c, k]) - 1) & 1 == 0 else "white")
            for k in range(int(heights[r, c]))] for c in range(9)] for r in range(9)]
    hd = {o: sorted(PT_INDEX_INV[t].value for t in range(14) for _ in range(int(hands[i, t])))
          for i, o in enumerate(("black", "white"))}
    return bd, hd


PT_INDEX_INV = {i: pt for pt, i in PT_INDEX.items()}


def _py_board(state):
    bd = [[[(p.type, p.owner) for p in st] for st in row] for row in state.board]
    hd = {o: sorted(p.type.value for p in state.hand_pieces[o]) for o in ("black", "white")}
    return bd, hd


@pytest.mark.parametrize("seed", range(6))
def test_moves_make_hash_eval_match_python(seed):
    W, PV, HB, HR = weights_to_arrays(W2)
    buf = np.zeros(core.MAX_MOVES_GEN, np.int64)
    for s in _positions(seed):
        board, heights, hands, side = state_to_arrays(s)
        ms, mc = s.rules.max_stack, 1 if s.rules.sui_can_tsuke else 0
        # ハッシュ
        assert int(core.compute_hash(board, heights, hands, side)) == HASHER.hash_state(s)
        # 評価値（両陣営視点）
        for ai, name in ((0, "black"), (1, "white")):
            v = core.evaluate(board, heights, hands, ai, ms, mc, W, PV, HB, HR)
            assert abs(v - evaluate(s, name, W2)) < 1e-6
        # 合法手
        n = core.gen_moves(board, heights, hands, side, ms, mc, buf, 0)
        fast_moves = [decode_move(m) for m in buf[:n]]
        assert sorted(fast_moves) == sorted(get_all_game_moves(s, s.current_player))
        # 指し手の適用
        for m_int, m in zip(buf[:n], fast_moves):
            b2, h2, hd2 = board.copy(), heights.copy(), hands.copy()
            core.make_move(b2, h2, hd2, side, m_int)
            ns = _make_search_copy(s)
            _apply_move_inplace(ns, m)
            assert _to_py(b2, h2, hd2) == _py_board(ns)


def test_fast_search_finds_sui_capture():
    from tests.test_ai import _tactic_state
    s = _tactic_state()
    for d in (1, 3, 5):
        best = fast.find_best_move_fast(s, "black", max_depth=d, time_limit=20, max_moves=15, weights=W2)
        assert best[:5] == ("board", 5, 4, 4, 4)


def test_fast_search_same_depth_matches_python_score(monkeypatch):
    """同じ深さでの最善評価値が Python 版と一致する（探索アルゴリズムの移植確認）。
    高速エンジンだけの改良（静止探索4手・両手番の Null Move・QFIX・INCHECK・KINGORD・ESCAPE・LORD・
    TTSTD・PARTIAL・PVCAP）は切って比べる。"""
    monkeypatch.setenv("GUNGI_QDEPTH", "2")
    monkeypatch.setenv("GUNGI_NULLBOTH", "0")
    monkeypatch.setenv("GUNGI_QFIX", "0")
    monkeypatch.setenv("GUNGI_INCHECK", "0")
    monkeypatch.setenv("GUNGI_KINGORD", "0")
    monkeypatch.setenv("GUNGI_ESCAPE", "0")
    monkeypatch.setenv("GUNGI_LORD", "0")
    monkeypatch.setenv("GUNGI_TTSTD", "0")
    monkeypatch.setenv("GUNGI_PARTIAL", "0")
    monkeypatch.setenv("GUNGI_PVCAP", "0")
    from logic.ai.search import find_best_move
    for s in _positions(99, 12)[::4]:
        pi, fi = {}, {}
        find_best_move(s, s.current_player, max_depth=2, time_limit=1e9, max_moves=15, weights=W2, info=pi)
        fast.find_best_move_fast(s, s.current_player, max_depth=2, time_limit=1e9, max_moves=15,
                                 weights=W2, info=fi)
        assert abs(pi["score"] - fi["score"]) < 1e-6


# ── 偽の「勝ち確定」の回帰テスト ─────────────────────────────────────────────
# 自己対戦（1 手 0.08 秒）で、手番側が「帥を取り切れる（評価値 9 万以上）」と誤判定していた局面。
# 実際には受け（多くは帥が逃げる手）があり、候補手の上限・Null Move・LMR を外した深さ 5〜6 の探索でも勝ち確定ではない。
# 原因は (1) 王手の局面で受けが上位 15 手に入らない・Null Move/LMR で読み落とす、(2) 静止探索で帥取りを見落とす、の 2 つ。
# 盤は各マスを下から順に「駒の字＋持ち主（b=黒, w=白）」で表す。
FALSE_MATE_POSITIONS = [
    {
        "level": "joukyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["砲w", "", "兵w弓w弓b", "", "", "弓b", "", "筒w", ""],
            ["", "馬w", "", "帥w", "", "", "", "", ""],
            ["", "", "", "砦w", "兵w謀w", "", "砦w忍w", "", "兵w忍w"],
            ["兵w侍b", "", "", "", "", "", "馬b", "", ""],
            ["", "", "", "", "兵b", "槍w", "", "", ""],
            ["", "", "兵b馬b", "", "槍w帥b", "", "", "", ""],
            ["兵b忍b", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "", "兵b"],
            ["砦b", "筒b", "", "", "", "", "", "砲b", ""],
        ],
    },
    {
        "level": "joukyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "馬w", "砲w中w", "", "", "", "", "筒w", ""],
            ["", "", "弓w忍w", "謀w侍w", "", "砦w侍w", "弓w兵w馬w", "", ""],
            ["兵w", "", "砦w槍w", "", "兵w槍w中b", "", "", "", "兵w忍w小w"],
            ["", "", "", "", "", "", "大w", "", ""],
            ["", "", "", "馬b侍b弓b", "", "槍w帥w", "", "", ""],
            ["", "", "", "大b槍b", "槍b", "", "", "", ""],
            ["兵b", "", "", "", "兵b忍b帥b", "", "", "", "兵b"],
            ["", "忍b", "弓b", "", "槍b砦b小b", "謀b砦b", "", "馬b", ""],
            ["", "筒b小b", "", "", "", "", "", "砲b兵b", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "大b", "", ""],
            ["兵w馬w", "帥w", "", "", "中b", "", "", "", "馬w忍w"],
            ["兵w小w", "", "槍w", "槍w中w", "", "", "", "", "砦w"],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "砦b忍b", "", ""],
            ["", "", "", "", "兵b", "", "", "", ""],
            ["", "", "馬b", "砦b侍b", "", "", "", "兵b", "兵b馬b"],
            ["", "小w", "", "", "", "帥b", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "帥w", "", "", "大w", "", ""],
            ["", "侍b大b", "馬w", "", "", "小w忍w", "", "", "槍b"],
            ["", "", "", "侍w小w", "兵w槍w", "", "砦w", "", ""],
            ["", "", "", "弓w槍w", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "砦b槍b", "槍b弓b", "兵b"],
            ["", "", "砦b忍b", "", "兵b小b", "", "", "", ""],
            ["兵b", "", "", "帥b", "", "", "", "馬b馬b", ""],
            ["", "兵b", "", "", "", "", "忍b", "", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "white",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "兵w", "", ""],
            ["", "馬w", "", "", "帥w", "", "", "砦w", "馬w"],
            ["兵w砦w", "", "", "侍w小w", "", "", "", "", "兵w"],
            ["", "", "", "", "", "槍b", "", "", ""],
            ["", "", "", "", "砦b兵w", "", "", "", ""],
            ["", "", "", "侍b", "", "", "中b大w", "", ""],
            ["兵b砦b", "", "", "", "", "", "", "忍b", "兵b"],
            ["", "", "", "", "", "", "", "帥b", ""],
            ["", "", "", "", "", "", "", "兵b小b", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "中w", "", "", "帥w", "", ""],
            ["兵w", "", "弓w砦w", "", "", "", "", "", ""],
            ["", "小b", "", "", "兵w", "小w槍b", "砦w忍w", "", "兵w"],
            ["", "", "弓b馬w", "兵w", "", "", "", "忍w", ""],
            ["", "", "", "", "侍w", "馬b", "", "", ""],
            ["", "", "", "", "侍b", "", "砦b", "", ""],
            ["兵b", "槍b砦b", "", "", "", "", "", "", ""],
            ["", "", "", "", "帥b", "", "", "", "兵b"],
            ["", "", "忍b馬b", "", "", "", "兵b", "", "忍b"],
        ],
    },
    # ↓ 置換表の値で探索の窓を狭めていたことによる誤判定（2026-12-05 修正、GUNGI_TTSTD）。
    # 自己対戦で「勝ち確定」と判断したが、候補手の上限・Null Move・LMR を外し置換表を正しく使う深さ 5 の探索では勝ち確定ではない
    {
        "level": "nyumon", "side": "white",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", ""],
            ["", "兵w", "", "", "", "", "", "帥w", ""],
            ["", "", "", "", "", "侍w", "砦w小w", "", "兵w槍w"],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "馬w", "", "", ""],
            ["兵b槍b", "", "", "", "", "", "忍w小b", "", ""],
            ["", "忍b槍b", "", "", "", "", "", "", "帥b"],
            ["", "", "", "", "", "中w", "", "", "兵b兵b"],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", "帥w"],
            ["", "", "", "", "兵w", "", "", "", "兵w"],
            ["", "", "", "砦w侍b", "", "弓b小b", "", "小w", ""],
            ["兵b", "", "", "忍b", "", "", "", "", ""],
            ["", "", "", "", "", "", "兵w忍w", "", ""],
            ["侍w", "", "", "", "兵b砦b", "", "", "", "槍w"],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "帥b", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", ""],
            ["兵w弓w", "帥w", "", "", "", "", "", "", ""],
            ["", "", "", "大b", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["兵b", "", "", "", "", "", "", "砦w", "兵w小w"],
            ["", "馬b", "", "", "槍w小b", "", "", "", ""],
            ["", "", "", "", "", "兵b", "", "", ""],
            ["", "", "", "侍b", "", "", "帥b", "砦b忍b", ""],
            ["", "", "", "", "", "", "", "", ""],
        ],
    },
    {
        "level": "shokyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", "兵w"],
            ["", "", "", "", "", "", "", "", ""],
            ["兵w", "兵w", "", "", "", "帥w", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "弓b砦b", "", "侍b忍b", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["兵b", "", "帥b", "", "兵b", "", "", "", "兵b"],
            ["", "", "", "", "", "小b", "", "", "小w小w"],
            ["", "", "兵b", "", "", "", "", "", ""],
        ],
    },
]

# 本当に勝ち確定の局面（候補手の上限・Null Move・LMR を外した深さ 5 の探索でも帥を取り切れる）。
# 偽の「勝ち確定」を直したときに、本物の詰みまで見落とすようになっていないかを確かめる
REAL_MATE_POSITIONS = [
    {
        "level": "chukyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", "小b"],
            ["", "忍b", "", "帥w", "小b侍b", "", "", "", ""],
            ["槍w", "", "", "謀w", "", "", "", "", ""],
            ["砲w", "", "忍b", "", "", "", "", "", "兵w"],
            ["", "", "", "帥b", "", "", "", "", ""],
            ["兵w", "", "", "", "", "", "", "", "兵b槍w"],
            ["", "兵b筒b", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "謀b砦b", "", "", ""],
            ["", "小w", "", "", "", "", "", "", ""],
        ],
    },
    {
        "level": "chukyuu", "side": "black",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "槍b", "帥w", "兵b", "", "", ""],
            ["兵w馬w", "", "", "", "兵w謀b", "", "帥b", "筒w", ""],
            ["", "砦w小w", "兵w", "", "", "", "", "", "兵w槍w"],
            ["", "", "", "", "忍b", "謀w", "侍b", "", ""],
            ["", "", "", "", "侍w中w", "", "", "", ""],
            ["槍b小b", "筒b", "", "", "兵b忍w", "", "", "", ""],
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "", "弓w", ""],
        ],
    },
    {
        "level": "joukyuu", "side": "white",
        "hands": {"black": "", "white": ""},
        "board": [
            ["", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "砦w", "", "", ""],
            ["", "", "", "", "", "", "", "", "兵w砲b"],
            ["兵w", "", "", "", "兵w帥w", "", "", "", ""],
            ["弓w砲w", "大b", "", "", "", "砦w", "", "", ""],
            ["", "", "", "", "忍b槍w", "", "", "", ""],
            ["忍w", "", "", "", "", "", "", "", ""],
            ["兵b", "", "", "", "", "", "", "兵b", "兵b砦b"],
            ["", "帥b", "", "", "", "", "", "", ""],
        ],
    },
]


def _state_from(p):
    from models.piece import Piece, PieceType

    def stack(cell):
        return [Piece(PieceType(cell[k]), "black" if cell[k + 1] == "b" else "white") for k in range(0, len(cell), 2)]

    s = create_initial_state(p["level"], "ai_vs_ai", None, "hard", "hard")
    s.phase = "play"
    s.board = [[stack(cell) for cell in row] for row in p["board"]]
    s.hand_pieces = {o: [Piece(PieceType(ch), o) for ch in p["hands"][o]] for o in ("black", "white")}
    s.current_player = p["side"]
    s.position_history = []
    return s


@pytest.mark.parametrize("idx", range(len(FALSE_MATE_POSITIONS)))
def test_no_false_forced_win(idx):
    s = _state_from(FALSE_MATE_POSITIONS[idx])
    _, score = fast.find_best_move_fast(s, s.current_player, max_depth=5, time_limit=120, max_moves=15,
                                        weights=load_weights("tier5"), return_score=True)
    assert score < 90000


@pytest.mark.parametrize("idx", range(len(REAL_MATE_POSITIONS)))
def test_finds_real_forced_win(idx):
    s = _state_from(REAL_MATE_POSITIONS[idx])
    _, score = fast.find_best_move_fast(s, s.current_player, max_depth=5, time_limit=120, max_moves=15,
                                        weights=load_weights("tier5"), return_score=True)
    assert score >= 90000
