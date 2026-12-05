"""
自己対戦データ（gen_selfplay_data.py の出力）から、小さな学習型評価（NNUE 型）を学習する。

ネット: 入力（駒の持ち主×種類×段の組み合わせ×マス ＋ 手駒 ＋ レベル、約 1.4 万通りの 0/1）→ H → 32 → 1
教師: その局面を読んだ評価値（勝率に変換）と対局結果の混合。RESIDUAL=1 なら「手作り評価＋補正」を学習する。

使い方（backend/ で実行。PyTorch の CPU 版が必要: pip install torch）:
    python -m scripts.ml.train_nn_eval 'data/sp*_*.npz' net.npz [H=64] [LAMBDA=1.0] [EPOCHS=8] [RESIDUAL=1]
環境変数:
    KSCALE   評価値→勝率の換算の幅（既定 500）
    TARGET   sym にすると、手番側と次の手番側の評価値の平均を教師にする（探索の手番側への偏りを打ち消す）
    NT       PyTorch のスレッド数（既定 2）
    LR / WD  学習率（既定 1e-3）/ 重みの減衰（既定 0。53 万局面では WD=0.1 が最良。2 周目が最良で、3 周目から過学習した）
出力の net.npz は、環境変数 GUNGI_NN=net.npz を付けてエンジンを動かすと評価に使われる
（エンジン側の組み込みは scripts/ml/fast_engine_experiments.patch。本体には未反映）。
"""
import glob
import os
import sys
import time

import numpy as np
import torch
import torch.nn as nn

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.ml.nn_features import to_stm, mirror, build, N_FEAT  # noqa: E402
from logic.ai.fast import core  # noqa: E402
from logic.ai.fast.tables import weights_to_arrays  # noqa: E402
from logic.ai.weights import load_weights  # noqa: E402

torch.set_num_threads(int(os.environ.get("NT", "2")))
RULES = {0: (2, 0), 1: (2, 0), 2: (2, 1), 3: (3, 1)}   # level -> (max_stack, sui_can_tsuke)


def main():
    files = sorted(glob.glob(sys.argv[1]))
    out = sys.argv[2]
    H = int(sys.argv[3]) if len(sys.argv) > 3 else 64
    LAM = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
    EPOCHS = int(sys.argv[5]) if len(sys.argv) > 5 else 8
    RESID = int(sys.argv[6]) if len(sys.argv) > 6 else 1
    K = float(os.environ.get("KSCALE", "500"))

    keys = ("board", "hands", "side", "level", "score", "result", "game", "ply")
    D = {k: [] for k in keys}
    for f in files:
        z = np.load(f)
        for k in keys:
            D[k].append(z[k])
    D = {k: np.concatenate(v) for k, v in D.items()}
    # 「勝ち確定/負け確定」と出た局面は偽の判定が多いので学習から外す
    keep = np.abs(D["score"]) < 50000
    D = {k: v[keep] for k, v in D.items()}
    N = len(D["side"])
    side = D["side"].astype(np.int64)
    stm_sign = np.where(side == 0, 1.0, -1.0)
    score = np.clip(D["score"], -4000, 4000).astype(np.float64)     # 手番側から見た値
    if os.environ.get("TARGET", "") == "sym":
        o = np.lexsort((D["ply"], D["game"]))
        g, p, sc = D["game"][o], D["ply"][o], score[o]
        has = np.zeros(len(sc), bool)
        has[:-1] = (g[1:] == g[:-1]) & (p[1:] == p[:-1] + 1)
        nxt = np.zeros_like(sc)
        nxt[:-1] = -sc[1:]
        sym = np.where(has & (np.abs(sc) < 3000) & (np.abs(nxt) < 3000), (sc + nxt) / 2, sc)
        score = np.empty_like(score)
        score[o] = sym

    # 手作り評価（手番側から見た値）。残差学習の土台と、比較の基準に使う
    W, PV, HB, HR = weights_to_arrays(load_weights("tier5"))
    hce = np.empty(N)
    for i in range(N):
        bd = D["board"][i].astype(np.int64)
        ht = (bd > 0).sum(-1).astype(np.int64)
        ms, st = RULES[int(D["level"][i])]
        hce[i] = core.evaluate(bd, ht, D["hands"][i].astype(np.int64), int(side[i]), ms, st, W, PV, HB, HR)

    y_out = (D["result"] * stm_sign + 1) / 2
    sig = lambda x: 1 / (1 + np.exp(-x / K))  # noqa: E731
    y = LAM * sig(score) + (1 - LAM) * y_out
    games = np.unique(D["game"])
    rng = np.random.default_rng(0)
    rng.shuffle(games)
    val_games = set(games[: max(1, len(games) // 10)].tolist())
    is_val = np.array([gg in val_games for gg in D["game"]])
    print(f"positions={N} games={len(games)} K={K} lambda={LAM} H={H} residual={RESID}", flush=True)

    def bce(pp, t):
        pp = np.clip(pp, 1e-4, 1 - 1e-4)
        return float(-np.mean(t * np.log(pp) + (1 - t) * np.log(1 - pp)))

    v = is_val
    dec = v & (D["result"] != 0)
    print("基準（検証用の対局）: 手作り評価 target-MSE=%.5f, 決着局の勝敗予測 LL=%.4f（定数なら 0.6931）"
          % (float(np.mean((sig(hce[v]) - y[v]) ** 2)), bce(sig(hce[dec]), y_out[dec])), flush=True)

    b_stm, h_stm = to_stm(D["board"], D["hands"], side)
    level = D["level"]

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.emb = nn.EmbeddingBag(N_FEAT, H, mode="sum")
            self.b0 = nn.Parameter(torch.zeros(H))
            self.l1 = nn.Linear(H, 32)
            self.l2 = nn.Linear(32, 1)
            nn.init.normal_(self.emb.weight, 0, 0.01)

        def forward(self, idx, off, base=None):
            x = torch.clamp(self.emb(idx, off) + self.b0, 0, 1)
            x = torch.clamp(self.l1(x), 0, 1)
            o = self.l2(x).squeeze(-1) * 600.0
            return o + base if base is not None else o

    net = Net()
    lr = float(os.environ.get("LR", "1e-3"))
    wd = float(os.environ.get("WD", "0"))   # 重みの減衰（データが少ないときの過学習対策）
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=wd)
    tr_idx = np.nonzero(~is_val)[0]
    va_idx = np.nonzero(is_val)[0]

    def tensors(ids, mir=False):
        bb = b_stm[ids]
        if mir:
            bb = mirror(bb)
        f, o = build(bb, h_stm[ids], level[ids])
        return torch.from_numpy(f), torch.from_numpy(o)

    def evaluate_val():
        net.eval()
        ps = []
        with torch.no_grad():
            for s in range(0, len(va_idx), 8192):
                ids = va_idx[s:s + 8192]
                f, o = tensors(ids)
                base = torch.from_numpy(hce[ids]).float() if RESID else None
                ps.append(torch.sigmoid(net(f, o, base) / K).numpy())
        net.train()
        pp = np.concatenate(ps)
        dv = D["result"][va_idx] != 0
        return float(np.mean((pp - y[va_idx]) ** 2)), bce(pp[dv], y_out[va_idx][dv])

    yt = torch.from_numpy(y).float()
    best = (9.0, None)
    for ep in range(EPOCHS):
        t0 = time.time()
        rng.shuffle(tr_idx)
        for s in range(0, len(tr_idx), 1024):
            ids = tr_idx[s:s + 1024]
            f, o = tensors(ids, mir=bool(rng.integers(2)))
            base = torch.from_numpy(hce[ids]).float() if RESID else None
            pp = torch.sigmoid(net(f, o, base) / K)
            loss = ((pp - yt[ids]) ** 2).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
        for gr in opt.param_groups:
            gr["lr"] *= 0.7
        mse, lld = evaluate_val()
        print(f"epoch {ep}: target-MSE={mse:.5f} 決着局 LL={lld:.4f} ({time.time() - t0:.0f}s)", flush=True)
        if mse < best[0]:
            best = (mse, {k: t.detach().numpy().copy() for k, t in net.state_dict().items()})
    sd = best[1]
    np.savez(out, emb=sd["emb.weight"].astype(np.float32), b0=sd["b0"].astype(np.float32),
             w1=sd["l1.weight"].astype(np.float32), b1=sd["l1.bias"].astype(np.float32),
             w2=sd["l2.weight"].astype(np.float32), b2=sd["l2.bias"].astype(np.float32),
             K=np.float32(K), H=np.int64(H), resid=np.int64(RESID))
    print("saved", out, "best target-MSE", best[0])


if __name__ == "__main__":
    main()
