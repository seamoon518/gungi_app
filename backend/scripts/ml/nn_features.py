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


def build(board, hands, level):
    """board (N,9,9,3) codes in stm perspective, hands (N,2,14) (us, them), level (N,)
    -> flat feature indices + offsets (for EmbeddingBag)."""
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
    allf = np.concatenate([fb, fh, fl])
    alln = np.concatenate([n, hn2, nl])
    order = np.argsort(alln, kind="stable")
    allf = allf[order]; alln = alln[order]
    counts = np.bincount(alln, minlength=N)
    offsets = np.concatenate([[0], np.cumsum(counts)[:-1]])
    return allf, offsets
