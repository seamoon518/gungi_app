"""相手の応手の局面で、候補手の上限より後ろの手も浅く読む設定（RCAPX=10、hard で使う）の確認

- 追加で読んでも合法手を返すこと
- 追加した手を読む分、深さを決めた探索で読む局面数が極端に減らないこと（探索が壊れていない）
- hard だけが RCAPX を使うこと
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


@pytest.mark.parametrize("idx", [0, 1, 2])
def test_rcapx_search_returns_legal_move(idx):
    s = _positions(17, 40)[idx * 37]
    hard = eng._DIFFICULTY_PARAMS["hard"]
    nodes = []
    for rcapx in (0, 10):
        info = {}
        mv = fast.find_best_move_fast(s, s.current_player, max_depth=4, time_limit=600.0, noise=0, max_moves=15,
                                      weights=W5, info=info, nn=hard["nn"], rfp=60, evf=2, chkx=2, rcapx=rcapx)
        legal = {tuple(m) for m in get_all_game_moves(s, s.current_player)}
        assert tuple(mv) in legal
        nodes.append(info["nodes"])
    assert nodes[1] >= nodes[0] * 0.5


def test_only_hard_uses_rcapx():
    assert eng._DIFFICULTY_PARAMS["hard"].get("rcapx") == 10
    for d in ("easy", "normal"):
        assert not eng._DIFFICULTY_PARAMS[d].get("rcapx")
