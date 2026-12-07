"""零窓の浅い局面で、静的評価に余裕を足しても窓に届かなければ静止探索で確かめて打ち切る設定（Razoring、razor=150、hard で使う）の確認

- 使っても合法手を返すこと
- 深さを決めた探索で読む局面数が極端に増えも減りもしないこと（探索が壊れていない。局面によっては読む順番が変わって少し増える）
- razor=0 なら使わないときと同じ読みになること
- hard だけが Razoring を使うこと
"""

import pytest

from logic.ai import fast
from logic.ai.search import get_all_game_moves
from logic.ai.weights import load_weights
from logic.ai import engine as eng
from tests.test_fast_engine import _positions

pytestmark = pytest.mark.skipif(not fast.available(), reason="numba が使えない環境")

W5 = load_weights("tier5")
if fast.available():
    fast.warmup()   # コンパイルを先に済ませる（探索の制限時間にコンパイルの時間が入らないように）


def _search(s, **kw):
    hard = eng._DIFFICULTY_PARAMS["hard"]
    info = {}
    mv, sc = fast.find_best_move_fast(s, s.current_player, max_depth=5, time_limit=600.0, noise=0, max_moves=15,
                                      weights=W5, info=info, return_score=True, nn=hard["nn"],
                                      rfp=60, evf=2, chkx=2, rcapx=10, **kw)
    return mv, sc, info["nodes"]


@pytest.mark.parametrize("idx", [0, 1, 2])
def test_razor_search_returns_legal_move(idx):
    s = _positions(17, 40)[idx * 37]
    mv0, _, n0 = _search(s)
    mv1, _, n1 = _search(s, razor=150)
    legal = {tuple(m) for m in get_all_game_moves(s, s.current_player)}
    assert tuple(mv0) in legal and tuple(mv1) in legal
    assert n0 * 0.3 <= n1 <= n0 * 1.5


def test_razor_zero_is_same_as_default():
    s = _positions(17, 40)[37]
    assert _search(s) == _search(s, razor=0)


def test_only_hard_uses_razor():
    assert eng._DIFFICULTY_PARAMS["hard"].get("razor") == 150
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("razor")
