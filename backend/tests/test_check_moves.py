"""候補手の上限で切られる王手の手も追加で読む設定（CHKX=2、hard で使う）の確認

- 王手になるかの判定（core._gives_check）が、実際に指したあと動かした駒が相手の帥のマスに利くかと一致し、
  調べたあと盤を元どおりに戻すこと（ランダムに進めた局面の取らない手すべて、全ルール）
- 追加で読んでも合法手を返すこと
- hard だけが CHKX を使うこと
"""

import numpy as np
import pytest

from logic.ai import fast
from logic.ai.fast import core
from logic.ai.fast.tables import state_to_arrays, KIND_AUTO, KIND_TSUKE_ENEMY, KIND_ARATA
from logic.ai.search import get_all_game_moves
from logic.ai.weights import load_weights
from logic.ai import engine as eng
from tests.test_fast_engine import _positions

pytestmark = pytest.mark.skipif(not fast.available(), reason="numba が使えない環境")

W5 = load_weights("tier5")
if fast.available():
    fast.warmup()   # コンパイルを先に済ませる（探索の制限時間にコンパイルの時間が入らないように）


def _arrays(s):
    board, heights, hands, side = state_to_arrays(s)
    return board.astype(np.int64), heights.astype(np.int64), hands.astype(np.int64), int(side)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_gives_check_matches_actual_move(seed):
    moves = np.empty(1024, np.int64)
    vr = np.empty(64, np.int64)
    vc = np.empty(64, np.int64)
    ve = np.empty(64, np.int64)
    n_moves = 0
    n_checks = 0
    for s in _positions(seed, 60):
        board, heights, hands, side = _arrays(s)
        ms = s.rules.max_stack
        sct = 1 if s.rules.sui_can_tsuke else 0
        er, ec = core._find_sui(board, heights, 1 - side)
        if er < 0:
            continue
        n = core.gen_moves(board, heights, hands, side, ms, sct, moves, 0)
        for i in range(n):
            m = moves[i]
            if ((m >> 24) & 0xF) not in (KIND_AUTO, KIND_TSUKE_ENEMY, KIND_ARATA):
                continue
            b0, h0 = board.copy(), heights.copy()
            got = core._gives_check(board, heights, side, m, er, ec, ms, sct, vr, vc, ve)
            assert (board == b0).all() and (heights == h0).all(), "盤を元に戻していない"
            b2, h2, hd2 = board.copy(), heights.copy(), hands.copy()
            core.make_move(b2, h2, hd2, side, m)
            tr = (m >> 12) & 0xF
            tc = (m >> 8) & 0xF
            k = core.valid_moves(b2, h2, tr, tc, ms, sct, vr, vc, ve)
            want = any(vr[j] == er and vc[j] == ec for j in range(k))
            assert got == want, f"手 {m} の王手の判定が違う（{s.level}）"
            n_moves += 1
            n_checks += 1 if want else 0
    assert n_moves > 0 and n_checks > 0


@pytest.mark.parametrize("idx", [0, 1, 2])
def test_chkx_search_returns_legal_move(idx):
    s = _positions(11, 40)[idx * 41]
    info = {}
    mv = fast.find_best_move_fast(s, s.current_player, max_depth=5, time_limit=600.0, noise=0, max_moves=15,
                                  weights=W5, info=info, nn=eng._DIFFICULTY_PARAMS["hard"]["nn"], rfp=60, evf=2, chkx=2)
    legal = {tuple(m) for m in get_all_game_moves(s, s.current_player)}
    assert tuple(mv) in legal


def test_only_hard_uses_chkx():
    assert eng._DIFFICULTY_PARAMS["hard"].get("chkx") == 2
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("chkx")
