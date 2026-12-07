"""
自己対戦データで「勝ち確定」（評価値 9 万以上）の的中率を調べる。

手番側が帥を取り切れると判断した局面（直前の相手はそう思っていなかった局面）について、
実際に 12 手以内に勝ったかを数える。的中率が低いほど、探索が存在しない勝ち筋を読んでいる。

使い方（backend/ で実行）:
    python -m scripts.ml.analyze_mate_claims 'data/sp*_*.npz'
2026-12-04〜05 の測定（1 手 0.08 秒）:
    修正前 1,421 局: 3,923 回中、12 手以内に勝ち 575（15%）、後で勝ち 520、引分 2,267、負け 561
    修正後 2,029 局: 3,853 回中、12 手以内に勝ち 554（14%）、後で勝ち 583、引分 2,245、負け 471
    （修正後のうち静止探索で帥取りを見つけた 94 回は 98% 的中。外れるのは通常の探索の末端で帥を取れると読んだもの）
"""
import collections
import glob
import sys

import numpy as np


def main():
    Z = [np.load(f) for f in sorted(glob.glob(sys.argv[1]))]
    if not Z:
        sys.exit(f"ファイルがありません: {sys.argv[1]}")
    cat = lambda k: np.concatenate([z[k] for z in Z])  # noqa: E731
    game, ply, score, side, res = cat("game"), cat("ply"), cat("score"), cat("side"), cat("result")
    o = np.lexsort((ply, game))
    game, ply, score, side, res = [a[o] for a in (game, ply, score, side, res)]
    last = {}
    for g, p in zip(game, ply):
        last[g] = max(last.get(g, -1), p)
    nxt = np.zeros(len(game), bool)
    nxt[:-1] = (game[1:] == game[:-1]) & (ply[1:] == ply[:-1] + 1)
    ev = [i for i in range(len(game) - 1) if nxt[i] and score[i] > -1000 and score[i + 1] >= 90000]
    c = collections.Counter()
    for i in ev:
        claimer = side[i + 1]
        r = res[i]
        won = (r == 1 and claimer == 0) or (r == -1 and claimer == 1)
        if won and last[game[i]] - ply[i] <= 12:
            c["12手以内に勝ち"] += 1
        elif won:
            c["後で勝ち"] += 1
        elif r == 0:
            c["引き分け"] += 1
        else:
            c["負け"] += 1
    n = len(ev)
    print(f"対局 {len(last)}、局面 {len(game)}、勝ち確定の判断 {n} 回")
    for k in ("12手以内に勝ち", "後で勝ち", "引き分け", "負け"):
        print(f"  {k}: {c[k]}（{c[k] / max(1, n) * 100:.0f}%）")


if __name__ == "__main__":
    main()
