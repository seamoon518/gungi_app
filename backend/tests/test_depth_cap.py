"""根元に近い局面（残り深さが dcapd を超える局面）で候補手の上限を広げる設定（dcapd=5、hard で使う）の確認

- 使っても合法手を返すこと
- 深さを決めた探索で読む局面数が極端に増えも減りもしないこと（根元に近い局面だけ広げるので、ふつうは数 % 増える）
- dcapd=0 なら使わないときと同じ読みになること
- 残り深さが dcapd を超える局面がない浅い探索では、使っても同じ読みになること
- hard だけが使うこと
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


def _search(s, depth, **kw):
    hard = eng._DIFFICULTY_PARAMS["hard"]
    info = {}
    mv, sc = fast.find_best_move_fast(s, s.current_player, max_depth=depth, time_limit=600.0, noise=0, max_moves=15,
                                      weights=W5, info=info, return_score=True, nn=hard["nn"],
                                      rfp=60, evf=2, chkx=2, rcapx=10, razor=150, **kw)
    return mv, sc, info["nodes"]


@pytest.mark.parametrize("idx", [0, 1, 2])
def test_depth_cap_returns_legal_move(idx):
    s = _positions(17, 40)[idx * 37]
    mv0, _, n0 = _search(s, 7)
    mv1, _, n1 = _search(s, 7, dcapd=5)
    legal = {tuple(m) for m in get_all_game_moves(s, s.current_player)}
    assert tuple(mv0) in legal and tuple(mv1) in legal
    assert n0 * 0.8 <= n1 <= n0 * 2.0


def test_depth_cap_zero_is_same_as_default():
    s = _positions(17, 40)[37]
    assert _search(s, 7) == _search(s, 7, dcapd=0)


def test_depth_cap_does_nothing_in_shallow_search():
    # 深さ 5 までの探索では残り深さが 5 を超える局面がないので、候補手の上限は変わらない
    s = _positions(17, 40)[37]
    assert _search(s, 5) == _search(s, 5, dcapd=5)


def test_only_hard_uses_depth_cap():
    assert eng._DIFFICULTY_PARAMS["hard"].get("dcapd") == 5
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("dcapd")
