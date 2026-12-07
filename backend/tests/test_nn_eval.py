"""学習型評価（hard で使う「手作り評価＋補正」）の確認

- Numba 版の補正（core.nn_eval_stm）が、学習スクリプトと同じ特徴（scripts/ml/nn_features.py）で
  NumPy で計算した値と一致すること
- 利きを数える版の手作り評価（core.evaluate_att）が、元の手作り評価と同じ値を返すこと
- hard だけが学習型評価を使い、環境変数 GUNGI_NN=0 で止められること
"""

import numpy as np
import pytest

from logic.ai import fast
from logic.ai.fast import core
from logic.ai.fast.tables import state_to_arrays, weights_to_arrays, W_NN, W_LEVEL
from logic.ai.weights import load_weights
from logic.ai import engine as eng
from scripts.ml.nn_features import to_stm, att_to_stm, build
from tests.test_fast_engine import _positions

pytestmark = pytest.mark.skipif(not fast.available(), reason="numba が使えない環境")

W5 = load_weights("tier5")
NN = eng._DIFFICULTY_PARAMS["hard"]["nn"]
LEVELS = {"nyumon": 0, "shokyuu": 1, "chukyuu": 2, "joukyuu": 3}


def _reference(z, board, hands, side, level, att):
    """学習スクリプトの Net と同じ計算（NumPy）。手番側から見た補正の値。"""
    b, h = to_stm(board[None], hands[None], np.array([side]))
    a = att_to_stm(att[None], np.array([side]))
    attv = str(z["attv"]) if "attv" in z.files else ""
    att_r = int(z["att_r"]) if "att_r" in z.files else (3 if "r3" in attv else 2 if "r2" in attv else 1)
    att_occ = bool(int(z["att_occ"])) if "att_occ" in z.files else "occ" in attv
    f, _ = build(b, h, np.array([level]), att=a, att_mode=int(z["att"]), att_r=att_r, att_occ=att_occ)
    x = np.clip(z["emb"].astype(np.float64)[f].sum(0) + z["b0"], 0, 1)
    x = np.clip(z["w1"].astype(np.float64) @ x + z["b1"], 0, 1)
    return float((z["w2"].astype(np.float64) @ x + z["b2"])[0] * 600.0)


@pytest.mark.parametrize("seed", [1, 2])
def test_nn_matches_numpy_reference(seed, monkeypatch):
    monkeypatch.delenv("GUNGI_NN", raising=False)
    from logic.ai.fast.tables import _load_nn, _WEIGHTS_DIR
    import os
    z = np.load(os.path.join(_WEIGHTS_DIR, NN))
    _load_nn(NN)
    W0, PV, HB, HR = weights_to_arrays(W5)
    n = 0
    for s in _positions(seed, n_plies=40):
        board, heights, hands, side = state_to_arrays(s)
        lv = LEVELS[s.level]
        ms, st = s.rules.max_stack, 1 if s.rules.sui_can_tsuke else 0
        W, _, _, _ = weights_to_arrays(W5, NN, lv)
        assert W[W_NN] == 1 and W[W_LEVEL] == lv
        att = np.zeros((2, 9, 9), np.int64)
        hce = core.evaluate_att(board, heights, hands, side, ms, st, W, PV, HB, HR, att)
        assert hce == core.evaluate(board, heights, hands, side, ms, st, W0, PV, HB, HR)
        got = core.nn_eval_stm(board, heights, hands, side, W, att)
        ref = _reference(z, board, hands, side, lv, att)
        assert abs(got - ref) < 1e-3, (s.level, got, ref)   # 重みは float32 で計算する
        n += 1
    assert n > 50


def test_only_hard_uses_nn(monkeypatch):
    monkeypatch.delenv("GUNGI_NN", raising=False)
    assert "nn" not in eng._DIFFICULTY_PARAMS["easy"] and "nn" not in eng._DIFFICULTY_PARAMS["normal"]
    W, _, _, _ = weights_to_arrays(W5, NN, 2)
    assert W[W_NN] == 1
    W, _, _, _ = weights_to_arrays(W5)
    assert W[W_NN] == 0
    monkeypatch.setenv("GUNGI_NN", "0")   # 緊急停止用
    W, _, _, _ = weights_to_arrays(W5, NN, 2)
    assert W[W_NN] == 0


def test_cached_weights_are_per_level(monkeypatch):
    """レベルごとに別の配列を返す（同時に動く対局どうしで書き換え合わない）。"""
    monkeypatch.delenv("GUNGI_NN", raising=False)
    a, _, _, _ = weights_to_arrays(W5, NN, 0)
    b, _, _, _ = weights_to_arrays(W5, NN, 3)
    a2, _, _, _ = weights_to_arrays(W5, NN, 0)
    assert a[W_LEVEL] == 0 and b[W_LEVEL] == 3 and a2[W_LEVEL] == 0


@pytest.mark.slow
def test_search_with_nn_returns_legal_move(monkeypatch):
    monkeypatch.delenv("GUNGI_NN", raising=False)
    from logic.ai.search import get_all_game_moves
    for s in _positions(3, n_plies=30)[::40]:
        mv = fast.find_best_move_fast(s, s.current_player, max_depth=3, time_limit=10.0, max_moves=15,
                                      weights=W5, nn=NN)
        assert mv is not None
        legal = {tuple(m) for m in get_all_game_moves(s, s.current_player)}
        assert tuple(mv) in legal
