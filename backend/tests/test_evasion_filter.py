"""王手の局面で受けになり得ない手を読まない設定（EVF=2、hard で使う）の確認

- 盤の形による判定（core._evasion_mask）が、本当の受け（指したあと帥が取られない手）と相手の帥を取る手を
  1 手も落とさないこと（ランダムに進めた局面のうち王手の局面すべて、全ルール）
- 深さを決めた探索で、EVF=2 と使わない場合の選ぶ手・評価値が同じこと（速くなるだけ）
- hard だけが EVF を使うこと
"""

import numpy as np
import pytest

from logic.ai import fast
from logic.ai.fast import core
from logic.ai.fast.tables import state_to_arrays, KIND_ARATA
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
def test_evasion_mask_keeps_every_evasion(seed):
    buf = np.empty(1024, np.int64)
    moves = np.empty(1024, np.int64)
    vr = np.empty(64, np.int64)
    vc = np.empty(64, np.int64)
    ve = np.empty(64, np.int64)
    mask = np.zeros(81, np.int64)
    n_check = 0
    n_dropped = 0
    for s in _positions(seed, 80):
        board, heights, hands, side = _arrays(s)
        ms = s.rules.max_stack
        sct = 1 if s.rules.sui_can_tsuke else 0
        if not core.sui_attacked(board, heights, hands, side, ms, sct, buf):
            continue
        n_check += 1
        sr, sc = core._find_sui(board, heights, side)
        xr, xc = core._find_sui(board, heights, 1 - side)
        assert core._evasion_mask(board, heights, side, sr, sc, ms, sct, vr, vc, ve, mask) > 0
        n = core.gen_moves(board, heights, hands, side, ms, sct, moves, 0)
        for i in range(n):
            m = moves[i]
            tr = (m >> 12) & 0xF
            tc = (m >> 8) & 0xF
            keep = mask[tr * 9 + tc] == 1 or (tr == xr and tc == xc)
            if not keep and ((m >> 24) & 0xF) != KIND_ARATA:
                keep = ((m >> 20) & 0xF) == sr and ((m >> 16) & 0xF) == sc
            b2, h2, hd2 = board.copy(), heights.copy(), hands.copy()
            over = core.make_move(b2, h2, hd2, side, m)
            evasion = over == 1 or not core.sui_attacked(b2, h2, hd2, side, ms, sct, buf)
            assert keep or not evasion, f"受けの手 {m} を落とした（{s.level}）"
            n_dropped += 0 if keep else 1
    assert n_check > 0
    assert n_dropped > 0   # 実際に手を減らしている


@pytest.mark.parametrize("idx", [0, 1, 2, 3])
def test_evf_gives_same_result_at_fixed_depth(idx):
    s = _positions(7, 40)[idx * 37]
    out = []
    for evf in (0, 2):
        info = {}
        mv, sc = fast.find_best_move_fast(s, s.current_player, max_depth=4, time_limit=600.0, noise=0, max_moves=15,
                                          weights=W5, return_score=True, info=info,
                                          nn=eng._DIFFICULTY_PARAMS["hard"]["nn"], rfp=60, evf=evf)
        out.append((mv, round(sc, 3)))
    assert out[0] == out[1]


def test_only_hard_uses_evf():
    assert eng._DIFFICULTY_PARAMS["hard"].get("evf") == 2
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("evf")
