"""学習型評価の入力特徴（手番側から見た向きにそろえる）。Numba 側の nn_eval_stm と同じ並び。"""
import numpy as np

N_T = 14
# (layer, height) -> combo index
COMBO = -np.ones((3, 4), np.int64)
for k, (l, h) in enumerate([(0, 1), (0, 2), (1, 2), (0, 3), (1, 3), (2, 3)]):
    COMBO[l, h] = k
N_BOARD = 2 * N_T * 6 * 81          # 13608
N_HAND = 2 * N_T * 4                # 112
N_LEVEL = 4
N_FEAT = N_BOARD + N_HAND + N_LEVEL  # 13724
# 帥の周りの特徴（sw=True のとき N_FEAT の後ろに置く）: 自分の帥・相手の帥それぞれの周り 5×5 マスの、
# 一番上の駒の（持ち主・種類・段数・帥から見た位置）。帥の守りと寄せを学習させるために足した
N_SW = 2 * 2 * N_T * 3 * 25          # (帥の持ち主 q, 駒の持ち主 o, 種類 t, 段数 h, 位置) = 4200
T_SUI = 0                            # logic.game_engine の PieceType の並びで帥は 0 番（tables.T_SUI と同じ）


def to_stm(board, hands, side):
    """Rotate/swap so that the side to move is owner 0 moving toward row 0."""
    board = board.copy(); hands = hands.copy()
    w = side == 1
    if w.any():
        b = board[w][:, ::-1, ::-1, :]
        nz = b > 0
        t = (b.astype(np.int64) - 1) >> 1
        o = (b.astype(np.int64) - 1) & 1
        nb = np.where(nz, t * 2 + (1 - o) + 1, 0).astype(board.dtype)
        board[w] = nb
        hands[w] = hands[w][:, ::-1, :]
    return board, hands


def mirror(board):
    return board[:, :, ::-1, :].copy()


def sw_features(b, heights):
    """帥の周りの特徴。b: 手番側から見た盤（N,9,9,3, int64）、heights: (N,9,9)。
    返り値: (特徴番号, 局面番号, 種類×段数の共有特徴の番号, 位置の共有特徴の番号)。
    共有特徴の番号は 0 始まり（学習用。呼ぶ側でずらす）。"""
    N = b.shape[0]
    t_all = (b - 1) >> 1
    o_all = (b - 1) & 1
    is_sui = (b > 0) & (t_all == T_SUI)
    hidx = np.clip(heights - 1, 0, 2)
    top = np.take_along_axis(b, hidx[..., None], axis=3)[..., 0]
    top = np.where(heights > 0, top, 0)
    F, NN, FT, FO = [], [], [], []
    for q in range(2):
        m = (is_sui & (o_all == q)).any(-1).reshape(N, 81)
        has = m.any(1)
        pos = m.argmax(1)
        sr, sc = pos // 9, pos % 9
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                rr, cc = sr + dr, sc + dc
                ok = has & (rr >= 0) & (rr < 9) & (cc >= 0) & (cc < 9)
                idx = np.nonzero(ok)[0]
                code = top[idx, rr[idx], cc[idx]]
                idx, code = idx[code > 0], code[code > 0]
                h = heights[idx, rr[idx], cc[idx]]
                t = (code - 1) >> 1
                o = (code - 1) & 1
                off = (dr + 2) * 5 + (dc + 2)
                F.append(N_FEAT + ((((q * 2 + o) * N_T + t) * 3 + (h - 1)) * 25 + off))
                FT.append(((q * 2 + o) * N_T + t) * 3 + (h - 1))
                FO.append((q * 2 + o) * 25 + off + 0 * t)
                NN.append(idx)
    return np.concatenate(F), np.concatenate(NN), np.concatenate(FT), np.concatenate(FO)


def build(board, hands, level, sw=False):
    """board (N,9,9,3) codes in stm perspective, hands (N,2,14) (us, them), level (N,)
    -> flat feature indices + offsets (for EmbeddingBag). sw=True で帥の周りの特徴も足す。"""
    N = board.shape[0]
    b = board.astype(np.int64)
    heights = (b > 0).sum(-1)                       # (N,9,9)
    n, r, c, l = np.nonzero(b)
    code = b[n, r, c, l]
    t = (code - 1) >> 1
    o = (code - 1) & 1
    h = heights[n, r, c]
    combo = COMBO[l, h]
    fb = ((o * N_T + t) * 6 + combo) * 81 + r * 9 + c
    # hands
    hd = hands.astype(np.int64)
    hn, ho, ht = np.nonzero(hd)
    cnt = hd[hn, ho, ht]
    reps = np.minimum(cnt, 4)
    hn2 = np.repeat(hn, reps); ho2 = np.repeat(ho, reps); ht2 = np.repeat(ht, reps)
    k = np.concatenate([np.arange(x) for x in reps]) if len(reps) else np.zeros(0, np.int64)
    fh = N_BOARD + (ho2 * N_T + ht2) * 4 + k
    fl = N_BOARD + N_HAND + level.astype(np.int64)
    nl = np.arange(N)
    parts_f, parts_n = [fb, fh, fl], [n, hn2, nl]
    if sw:
        fs, ns, _, _ = sw_features(b, heights)
        parts_f.append(fs)
        parts_n.append(ns)
    allf = np.concatenate(parts_f)
    alln = np.concatenate(parts_n)
    order = np.argsort(alln, kind="stable")
    allf = allf[order]; alln = alln[order]
    counts = np.bincount(alln, minlength=N)
    offsets = np.concatenate([[0], np.cumsum(counts)[:-1]])
    return allf, offsets
