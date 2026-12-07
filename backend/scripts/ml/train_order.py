"""
学習した手の並べ替え（GUNGI_LORD）の重みを作る。

自己対戦データ（gen_selfplay_data.py の npz）の各局面で、実際に指した「取らない手」（新を含む）を、
その局面の取らない手すべての中から当てるように、特徴（logic/ai/fast/core.py の _qfeat）ごとの点数を学習する
（線形の softmax、Adam、L2 正則化）。探索では「1000 + 250 × 点数 + 履歴」を手の優先度にする。

使い方（backend/ で実行）:
    # 1. 学習データ（局面ごとに、取らない手すべての特徴と「指した手か」）を取り出す
    python -m scripts.ml.train_order extract data/ord_sp1.npz data/sp1_000.npz data/sp1_001.npz
    # 2. 学習（最初のファイルは検証用。当て方の成績を、今の固定の並べ方と比べて表示する）
    python -m scripts.ml.train_order train data/ordw.npy data/ord_val.npz data/ord_sp1.npz data/ord_sp2.npz
    # 3. 対局で確認: arena の大文字キーで ORDW=data/ordw.npy を渡す。
    #    既定にするには logic/ai/fast/tables.py の _DEFAULT_ORDW をこの重みに置き換える
環境変数: L2（既定 1e-4）、LR（0.05）、ITERS（200）、MINPLY（この手数より前の局面を使わない。既定 0）
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from numba import njit  # noqa: E402
from logic.ai.fast import core  # noqa: E402
from logic.ai.fast.tables import (  # noqa: E402
    PT_INDEX, N_QFEAT, KIND_AUTO, KIND_CAPTURE, KIND_TSUKE_ENEMY, KIND_ARATA, KIND_BOUSHOU,
)
from logic.game_engine import PieceType  # noqa: E402

RULES = {0: (2, 0), 1: (2, 0), 2: (2, 1), 3: (3, 1)}   # レベル番号 → (max_stack, sui_can_tsuke)
TYPE_OF = {pt.value: PT_INDEX[pt] for pt in PieceType}
ACT = {"auto": KIND_AUTO, "capture": KIND_CAPTURE, "tsuke_enemy": KIND_TSUKE_ENEMY}
MAXF = 16   # 1 手あたりの特徴の数の上限


def _encode(mv):
    """gen_selfplay_data が保存した手（JSON）を、エンジンの手の整数表現にする。"""
    if mv[0] == "arata":
        return (KIND_ARATA << 24) | (mv[2] << 12) | (mv[3] << 8) | TYPE_OF[mv[1]]
    if mv[0] == "boushou":
        return (KIND_BOUSHOU << 24) | (mv[1] << 20) | (mv[2] << 16) | (mv[3] << 12) | (mv[4] << 8) | mv[5]
    return (ACT[mv[5]] << 24) | (mv[1] << 20) | (mv[2] << 16) | (mv[3] << 12) | (mv[4] << 8)


@njit(cache=False)
def _extract(board, heights, hands, side, ms, st, chosen, gen, buf, thr, adjb, att, fbuf, out_f, out_y):
    n = core.gen_moves(board, heights, hands, side, ms, st, gen, 0)
    found = False
    for i in range(n):
        if gen[i] == chosen:
            found = True
    if not found:
        return -1
    core._threats(board, heights, hands, side, ms, st, buf, thr)
    core._adj_counts(board, heights, side, adjb[0], adjb[1])
    att[:] = 0
    core._count_attacks(board, heights, ms, st, att, 1 - side)
    er = -1
    ec = -1
    osr = -1
    osc = -1
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h > 0:
                cd = board[r, c, h - 1]
                if core.ptype(cd) == core.T_SUI:
                    if core.powner(cd) != side:
                        er = r
                        ec = c
                    else:
                        osr = r
                        osc = c
    hn = 0
    for t in range(hands.shape[1]):
        hn += hands[side, t]
    k = 0
    for i in range(n):
        m = gen[i]
        if ((m >> 24) & 0xF) == KIND_CAPTURE:
            continue
        nf = core._qfeat(board, heights, side, m, er, ec, osr, osc, thr, hn, adjb[0], adjb[1], att, fbuf)
        for j in range(MAXF):
            out_f[k, j] = fbuf[j] if j < nf else -1
        out_y[k] = 1 if m == chosen else 0
        k += 1
    return k


def extract(out_path, shard_paths):
    F, Y, POS, G, P, L = [], [], [], [], [], []
    gen = np.zeros(core.MAX_MOVES_GEN, np.int64)
    buf = np.zeros(core.MAX_MOVES_GEN, np.int64)
    thr = np.zeros(81)
    adjb = np.zeros((2, 81), np.int64)
    att = np.zeros((2, 9, 9), np.int64)
    fbuf = np.zeros(MAXF, np.int64)
    of = np.zeros((core.MAX_MOVES_GEN, MAXF), np.int64)
    oy = np.zeros(core.MAX_MOVES_GEN, np.int64)
    npos = skipped = nomatch = 0
    for f in shard_paths:
        D = np.load(f)
        for i in range(len(D["side"])):
            mv = json.loads(str(D["move"][i]))
            if mv[0] == "board" and mv[5] == "capture":
                skipped += 1   # 取る手は MVV-LVA で並べるので学習しない
                continue
            bd = D["board"][i].astype(np.int64)
            ht = (bd > 0).sum(-1).astype(np.int64)
            ms, st = RULES[int(D["level"][i])]
            k = _extract(bd, ht, D["hands"][i].astype(np.int64), int(D["side"][i]), ms, st, _encode(mv),
                         gen, buf, thr, adjb, att, fbuf, of, oy)
            if k <= 0:
                nomatch += 1
                continue
            F.append(of[:k].astype(np.int16))
            Y.append(oy[:k].astype(np.int8))
            POS.append(np.full(k, npos, np.int32))
            G.append(int(D["game"][i]))
            P.append(int(D["ply"][i]))
            L.append(int(D["level"][i]))
            npos += 1
    np.savez_compressed(out_path, feats=np.concatenate(F), y=np.concatenate(Y), pos=np.concatenate(POS),
                        game=np.array(G), ply=np.array(P), level=np.array(L))
    print(f"positions={npos} cands={sum(len(y) for y in Y)} skipped_capture={skipped} nomatch={nomatch}")


def _load(files, minply):
    F, Y, POS, off = [], [], [], 0
    for f in files:
        z = np.load(f)
        keep = np.where(z["ply"] >= minply)[0]
        m = np.isin(z["pos"], keep)
        F.append(z["feats"][m])
        Y.append(z["y"][m])
        _, inv = np.unique(z["pos"][m], return_inverse=True)   # 局面番号を通し番号に振り直す
        POS.append(inv + off)
        off += inv.max() + 1
    return np.concatenate(F).astype(np.int64), np.concatenate(Y).astype(np.float64), np.concatenate(POS)


def _starts(P):
    return np.r_[0, np.where(np.diff(P) != 0)[0] + 1]


def _scores(w, F):
    return np.r_[w, 0.0][F].sum(1)   # 特徴番号 -1（空き）は 0 点


def _loss_grad(w, F, Y, P, starts, rows, cols, l2):
    s = _scores(w, F)
    mx = np.maximum.reduceat(s, starts)
    e = np.exp(s - mx[P])
    z = np.add.reduceat(e, starts)
    p = e / z[P]
    n = len(starts)
    ll = (np.log(z) + mx - np.add.reduceat(s * Y, starts)).sum()
    g = np.bincount(cols, weights=(p - Y)[rows], minlength=len(w))
    return ll / n + l2 * (w @ w), g / n + 2 * l2 * w


def _ranks(s, Y, starts):
    """指した手の順位（0 始まり。同点は先に生成された手を上にする＝エンジンの安定ソートと同じ）。"""
    out = []
    ends = np.r_[starts[1:], len(s)]
    for a, b in zip(starts, ends):
        seg = s[a:b]
        ch = int(np.argmax(Y[a:b]))
        out.append(int((seg > seg[ch]).sum() + (seg[:ch] == seg[ch]).sum()))
    return np.array(out)


def train(out_path, val_path, train_paths):
    l2 = float(os.environ.get("L2", "1e-4"))
    lr = float(os.environ.get("LR", "0.05"))
    iters = int(os.environ.get("ITERS", "200"))
    minply = int(os.environ.get("MINPLY", "0"))
    F, Y, P = _load(train_paths, minply)
    starts = _starts(P)
    valid = F >= 0
    rows = np.repeat(np.arange(len(F)), valid.sum(1))
    cols = F[valid]
    print(f"train positions={len(starts)} cands={len(F)}", flush=True)
    w = np.zeros(N_QFEAT)
    m1 = np.zeros(N_QFEAT)
    m2 = np.zeros(N_QFEAT)
    loss = 0.0
    for it in range(1, iters + 1):
        loss, g = _loss_grad(w, F, Y, P, starts, rows, cols, l2)
        m1 = 0.9 * m1 + 0.1 * g
        m2 = 0.999 * m2 + 0.001 * g * g
        w -= lr * (m1 / (1 - 0.9 ** it)) / (np.sqrt(m2 / (1 - 0.999 ** it)) + 1e-8)
        if it % 50 == 0 or it == 1:
            print(f"  it {it} loss {loss:.4f}", flush=True)
    np.save(out_path, w)
    Fv, Yv, Pv = _load([val_path], minply)
    sv = _starts(Pv)
    r = _ranks(_scores(w, Fv), Yv, sv)
    nc = np.diff(np.r_[sv, len(Fv)])
    print(f"val positions={len(sv)} mean quiet cands={nc.mean():.1f}")
    print(f"  learned: top1={np.mean(r == 0):.1%} top5={np.mean(r < 5):.1%} top10={np.mean(r < 10):.1%} "
          f"top15={np.mean(r < 15):.1%} median_rank={np.median(r):.0f}")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "extract":
        extract(sys.argv[2], sys.argv[3:])
    elif len(sys.argv) >= 5 and sys.argv[1] == "train":
        train(sys.argv[2], sys.argv[3], sys.argv[4:])
    else:
        print(__doc__)
        sys.exit(1)
