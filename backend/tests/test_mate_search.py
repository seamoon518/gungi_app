"""指す手を決めたあと、その手で相手に王手だけで帥を取り切られないかを確かめる設定（mate=9、hard で使う）の確認

- 詰み探索（core.mate_search）が「詰み」と言った局面は、攻める側も受ける側も手を絞らずに全部の手で読み直しても
  詰みであること（受けの手を落としていない。ランダムに進めた局面、全ルール）
- 詰みを実際に見つけていること（確かめが空回りしていない）
- 詰む手を最善としても、確かめで詰まない手に替えること
- 最善手だけは多めに読んで確かめ、読み切れないだけで別の手に替えないこと（実戦の局面）
- 探索が合法手を返すこと、hard だけが mate を使うこと
"""

import numpy as np
import pytest

from logic.ai import fast
from logic.ai.fast import core
from logic.ai.fast.tables import state_to_arrays, N_TYPES
from logic.ai.search import get_all_game_moves
from logic.ai.weights import load_weights
from logic.ai import engine as eng
from tests.test_fast_engine import _positions
from tests._mate_positions import BEST_NEEDS_MORE
from models.game_state import RULES_BY_LEVEL

LEVELS = ["nyumon", "shokyuu", "chukyuu", "joukyuu"]

pytestmark = pytest.mark.skipif(not fast.available(), reason="numba が使えない環境")

W5 = load_weights("tier5")
if fast.available():
    fast.warmup()   # コンパイルを先に済ませる（詰み探索もここでコンパイルされる）


def _from_record(rec):
    """tests/_mate_positions.py の局面を配列にする。"""
    board = np.zeros((9, 9, 3), np.int64)
    for r, c, layer, code in rec["cells"]:
        board[r, c, layer] = code
    heights = (board > 0).sum(axis=2).astype(np.int64)
    hands = np.array(rec["hands"], np.int64)
    rules = RULES_BY_LEVEL[LEVELS[rec["level"]]]
    return board, heights, hands, rec["side"], rules.max_stack, 1 if rules.sui_can_tsuke else 0


def _arrays(s):
    board, heights, hands, side = state_to_arrays(s)
    return board.astype(np.int64), heights.astype(np.int64), hands.astype(np.int64), int(side)


def _mate_d(board, heights, hands, attacker, maxd, ms, sct, lim=200000):
    n_ply = maxd + 2
    MB = np.zeros((n_ply, 9, 9, 3), np.int64)
    MH = np.zeros((n_ply, 9, 9), np.int64)
    MHD = np.zeros((n_ply, 2, N_TYPES), np.int64)
    MB[0], MH[0], MHD[0] = board, heights, hands
    cnt = np.array([0, lim], np.int64)
    first = np.zeros(1, np.int64)
    d = core.mate_search(MB, MH, MHD, attacker, maxd, ms, sct, np.zeros((n_ply, core.MAX_MOVES_GEN), np.int64),
                         np.zeros(64, np.int64), np.zeros(64, np.int64), np.zeros(64, np.int64), np.zeros(81, np.int64),
                         np.zeros(core.MAX_MOVES_GEN, np.int64), cnt, first)
    return d, int(first[0])


def _ref_mate(b, h, hd, side, attacker, d, ms, sct):
    """手を絞らない詰み探索（攻める側は指してから王手かを全部の手で調べ、受ける側も全部の手を指して確かめる）"""
    defender = 1 - attacker
    buf = np.empty(1024, np.int64)
    if side == attacker:
        if core.sui_attacked(b, h, hd, defender, ms, sct, buf):
            return True
        if d < 3:
            return False
    elif core.sui_attacked(b, h, hd, attacker, ms, sct, buf):
        return False
    moves = np.empty(1024, np.int64)
    n = core.gen_moves(b, h, hd, side, ms, sct, moves, 0)
    for i in range(n):
        b2, h2, hd2 = b.copy(), h.copy(), hd.copy()
        if core.make_move(b2, h2, hd2, side, moves[i]) == 1:
            return side == attacker
        check = core.sui_attacked(b2, h2, hd2, defender, ms, sct, buf)
        if side == attacker:
            if check and _ref_mate(b2, h2, hd2, defender, attacker, d - 1, ms, sct):
                return True
        elif not check and not _ref_mate(b2, h2, hd2, attacker, attacker, d - 1, ms, sct):
            return False
    return side != attacker


@pytest.mark.parametrize("seed", [1, 2])
def test_mate_search_is_sound(seed):
    found = 0
    for s in _positions(seed, 80):
        board, heights, hands, side = _arrays(s)
        ms = s.rules.max_stack
        sct = 1 if s.rules.sui_can_tsuke else 0
        d, first = _mate_d(board, heights, hands, side, 5, ms, sct)
        if d >= 3:
            found += 1
            assert _ref_mate(board, heights, hands, side, side, d, ms, sct), f"詰みでない局面を詰みと言った（{s.level}）"
            # 最初の手は合法手で、指したあとは d - 1 手で詰む（受ける側の手番）
            b2, h2, hd2 = board.copy(), heights.copy(), hands.copy()
            assert core.make_move(b2, h2, hd2, side, first) == 0
            assert _ref_mate(b2, h2, hd2, 1 - side, side, d - 1, ms, sct)
    assert found > 0   # 詰みを実際に見つけている


def test_guard_replaces_a_move_that_allows_mate():
    replaced = 0
    for s in _positions(3, 120):
        board, heights, hands, side = _arrays(s)
        ms = s.rules.max_stack
        sct = 1 if s.rules.sui_can_tsuke else 0
        moves = np.empty(1024, np.int64)
        n = core.gen_moves(board, heights, hands, side, ms, sct, moves, 0)
        mated, safe = [], []
        for i in range(n):
            b2, h2, hd2 = board.copy(), heights.copy(), hands.copy()
            if core.make_move(b2, h2, hd2, side, moves[i]) == 1:
                continue
            (mated if _mate_d(b2, h2, hd2, 1 - side, 5, ms, sct)[0] > 0 else safe).append(int(moves[i]))
        if not mated or not safe:
            continue
        # 詰む手を最善、詰まない手を 2 番目以降として確かめると、詰まない手に替える
        scored = [(10.0, mated[0])] + [(5.0, m) for m in mated[1:3]] + [(1.0, safe[0])]
        mv, k = fast._mate_guard(board, heights, hands, side, ms, sct, mated[0], scored, 5, 20000, 60000)
        assert mv == safe[0] and k == len(scored) - 1
        replaced += 1
        if replaced >= 5:
            break
    assert replaced > 0


def test_guard_gives_the_best_move_a_larger_budget():
    # 最善手は 2 万局面では詰まないと確かめきれない（10 万局面なら確かめられる）。最善手だけ多めに読むと最善手のまま、
    # 多めに読まないと、詰まないと確かめられた別の手（評価の低い手）に替えてしまう
    board, heights, hands, side, ms, sct = _from_record(BEST_NEEDS_MORE)
    best = BEST_NEEDS_MORE["move"]
    moves = np.empty(1024, np.int64)
    n = core.gen_moves(board, heights, hands, side, ms, sct, moves, 0)
    scored = [(0.0, int(moves[i])) for i in range(n)]
    assert best in [m for _, m in scored]
    mv, k = fast._mate_guard(board, heights, hands, side, ms, sct, best, scored, 9,
                             fast._MATE_NODES, fast._MATE_TOTAL, lim0=fast._MATE_NODES0)
    assert (mv, k) == (best, 0)
    mv2, k2 = fast._mate_guard(board, heights, hands, side, ms, sct, best, scored, 9,
                               fast._MATE_NODES, fast._MATE_TOTAL)
    assert k2 >= 1 and mv2 != best


@pytest.mark.parametrize("idx", [0, 1, 2])
def test_mate_guard_search_returns_legal_move(idx):
    s = _positions(9, 60)[idx * 19]
    hard = eng._DIFFICULTY_PARAMS["hard"]
    info = {}
    mv = fast.find_best_move_fast(s, s.current_player, max_depth=30, time_limit=0.5, noise=0, max_moves=15,
                                  weights=W5, info=info, nn=hard["nn"], rfp=60, evf=2, chkx=2, rcapx=10, mate=9)
    legal = [tuple(m) for m in get_all_game_moves(s, s.current_player)]
    assert tuple(mv) in legal
    assert "mate_k" in info


def test_only_hard_uses_mate():
    assert eng._DIFFICULTY_PARAMS["hard"].get("mate") == 9
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("mate")
