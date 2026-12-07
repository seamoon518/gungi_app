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
# 利きの特徴（att を渡したとき、N_FEAT（と帥の周りの特徴）の後ろに置く）。手作り評価が数える「各マスへ動ける手の数」
# （logic.ai.fast.core._count_attacks）を 0 / 1 / 2 以上に丸めて使う:
#   盤上の一番上の駒ごとに（持ち主・種類・自分の利き・相手の利き）   2*14*3*3 = 252
#   自分の帥・相手の帥の周り (2r+1)×(2r+1) マスごとに（位置・自分の利き・相手の利き） r=1 なら 2*9*3*3 = 162
#   occ=True なら帥の周りのマスの「空き・手番側の駒・相手の駒」も区別する（×3）
# att_mode=2 ならレベルごとに別の重み（4 * n_att(r) 行）を使う


def n_att(radius=1, occ=False):
    """利きの特徴の数（帥の周りの広さ radius。1 なら 3×3 で 414、2 なら 5×5 で 702、5×5 で occ なら 1602）。"""
    return 2 * N_T * 3 * 3 + 2 * (2 * radius + 1) ** 2 * (3 if occ else 1) * 3 * 3


N_ATT = n_att(1)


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


def att_to_stm(att, side):
    """盤の向きのままの利き (N,2,9,9)（[0]=先手、[1]=後手）を、to_stm と同じ手番側から見た向き
    （[0]=手番側、[1]=相手、後手番なら 180 度回す）にする。"""
    a = att.copy()
    w = side == 1
    if w.any():
        a[w] = att[w][:, ::-1, ::-1, ::-1]
    return a


def att_features(b, heights, att, radius=1, occ=False):
    """利きの特徴。b: 手番側から見た盤（N,9,9,3, int64）、heights: (N,9,9)、att: 手番側から見た利き (N,2,9,9)、
    radius: 帥の周りの広さ、occ: 帥の周りのマスの持ち主も区別するか。
    返り値: (0 始まりの特徴番号 0..n_att(radius, occ)-1, 局面番号)。置き場所の分は呼ぶ側でずらす。"""
    S = (2 * radius + 1) ** 2
    O = 3 if occ else 1
    N = b.shape[0]
    a = np.minimum(att.astype(np.int64), 2)
    hidx = np.clip(heights - 1, 0, 2)
    top = np.take_along_axis(b, hidx[..., None], axis=3)[..., 0]
    n, r, c = np.nonzero(heights > 0)
    code = top[n, r, c]
    t = (code - 1) >> 1
    o = (code - 1) & 1
    F = [((o * N_T + t) * 3 + a[n, 0, r, c]) * 3 + a[n, 1, r, c]]
    NN = [n]
    t_all = (b - 1) >> 1
    o_all = (b - 1) & 1
    is_sui = (b > 0) & (t_all == T_SUI)
    for q in range(2):
        m = (is_sui & (o_all == q)).any(-1).reshape(N, 81)
        has = m.any(1)
        pos = m.argmax(1)
        sr, sc = pos // 9, pos % 9
        k = 0
        for dr in range(-radius, radius + 1):
            for dc in range(-radius, radius + 1):
                rr, cc = sr + dr, sc + dc
                ok = has & (rr >= 0) & (rr < 9) & (cc >= 0) & (cc < 9)
                idx = np.nonzero(ok)[0]
                bu = a[idx, 0, rr[idx], cc[idx]]
                bt = a[idx, 1, rr[idx], cc[idx]]
                oc = 0
                if occ:   # 0: 空き、1: 手番側の駒、2: 相手の駒（一番上の駒の持ち主）
                    tp = top[idx, rr[idx], cc[idx]]
                    oc = np.where(heights[idx, rr[idx], cc[idx]] == 0, 0, 1 + ((tp - 1) & 1))
                F.append(2 * N_T * 9 + (((q * S + k) * O + oc) * 3 + bu) * 3 + bt)
                NN.append(idx)
                k += 1
    return np.concatenate(F), np.concatenate(NN)


def build(board, hands, level, sw=False, att=None, att_mode=1, att_r=1, att_occ=False):
    """board (N,9,9,3) codes in stm perspective, hands (N,2,14) (us, them), level (N,)
    -> flat feature indices + offsets (for EmbeddingBag). sw=True で帥の周りの特徴も足す。
    att（手番側から見た利き (N,2,9,9)）を渡すと利きの特徴も足す（att_mode=2 ならレベルごとの行、att_r は帥の周りの広さ）。"""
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
    if att is not None:
        fa, na = att_features(b, heights, att, att_r, att_occ)
        base = N_FEAT + (N_SW if sw else 0)
        if att_mode == 2:
            fa = fa + level.astype(np.int64)[na] * n_att(att_r, att_occ)
        parts_f.append(base + fa)
        parts_n.append(na)
    allf = np.concatenate(parts_f)
    alln = np.concatenate(parts_n)
    order = np.argsort(alln, kind="stable")
    allf = allf[order]; alln = alln[order]
    counts = np.bincount(alln, minlength=N)
    offsets = np.concatenate([[0], np.cumsum(counts)[:-1]])
    return allf, offsets
