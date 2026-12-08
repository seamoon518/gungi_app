"""
Numba による高速探索エンジン。

find_best_move_fast() は logic.ai.search.find_best_move と同じ引数・戻り値で、
探索の中身（合法手生成・評価・PVS）をコンパイル済みコードで実行する。
numba が使えない環境では available() が False になり、呼び出し側は Python 版を使う。
"""

import os
import random
import threading
import time
from collections import Counter
from math import inf
from typing import Optional

import numpy as np

# GUNGI_FAST_ENGINE=0 で無効化できる（問題が起きたときに Python 版へ戻すため）
_ENABLED = os.getenv("GUNGI_FAST_ENGINE", "1") != "0"

try:
    if not _ENABLED:
        raise ImportError("disabled by GUNGI_FAST_ENGINE=0")
    from logic.ai.fast import core
    from logic.ai.fast.tables import (
        state_to_arrays, weights_to_arrays, decode_move, N_TYPES,
    )
    _AVAILABLE = True
except Exception:  # numba が入っていない・コンパイルできない環境
    _AVAILABLE = False

_ASP_DELTA = 50


def _knob(name: str, default):
    """探索の調整用パラメータ（実験用。環境変数 GUNGI_<name> で上書きできる）。"""
    v = os.getenv("GUNGI_" + name)
    return type(default)(v) if v is not None else default
_KILLER_ROWS = 18   # search.py の MAX_KILLER_DEPTH + 2 と同じ


# コンパイル（初回のみ約 45 秒、2 回目以降はキャッシュから数秒）が終わるまでは Python 版を使う
_READY = False
# 置換表などの配列は探索ごとに 1 組使う。複数の対局が同時に AI を呼んでも並行して探索できるよう、
# 配列を最大 GUNGI_FAST_POOL 組（既定 2）まで用意して使い回す（1 組あたり約 45MB）。
_POOL_SIZE = max(1, int(os.getenv("GUNGI_FAST_POOL", "2")))
_POOL_SEM = threading.Semaphore(_POOL_SIZE)
_POOL_LOCK = threading.Lock()
_POOL_FREE: list = []


def available() -> bool:
    return _AVAILABLE


def ready() -> bool:
    return _AVAILABLE and _READY


class _Buffers:
    """置換表などの大きな配列は使い回す（毎手確保すると遅い）。"""

    def __init__(self):
        self.B = np.zeros((core.MAX_PLY, 9, 9, 3), np.int64)
        self.H = np.zeros((core.MAX_PLY, 9, 9), np.int64)
        self.HD = np.zeros((core.MAX_PLY, 2, N_TYPES), np.int64)
        self.SIDE = np.zeros(core.MAX_PLY, np.int64)
        self.OVER = np.zeros(core.MAX_PLY, np.int64)
        self.mbuf = np.zeros((core.MAX_PLY, core.MAX_MOVES_GEN), np.int64)
        self.path = np.zeros(core.MAX_PLY, np.uint64)
        self.tt_k = np.zeros(core.TT_SIZE, np.uint64)
        self.tt_i = np.zeros((core.TT_SIZE, 3), np.int64)
        self.tt_s = np.zeros(core.TT_SIZE, np.float64)
        self.ev_key = np.zeros(core.EV_SIZE, np.uint64)
        self.ev_val = np.zeros(core.EV_SIZE, np.float64)
        self.killers = np.zeros((_KILLER_ROWS, 2), np.int64)
        self.hist = np.zeros((9, 9, 9, 9), np.int64)
        self.key = None   # 前回の探索の評価の設定（同じなら置換表を引き継げる）

    def reset(self, keep: bool = False):
        """keep=True: 置換表・評価のキャッシュを前回の探索から引き継ぐ（局面のハッシュで引くので、
        評価の設定が同じなら前回の値もそのまま使える）。履歴は 1/4 に減らして残す。"""
        if not keep:
            self.tt_i[:, 0] = -1
            self.ev_val[:] = -1e18
            self.hist[:] = 0
        else:
            self.hist //= 4
        self.killers[:] = -1


def _acquire_buffers() -> "_Buffers":
    _POOL_SEM.acquire()
    with _POOL_LOCK:
        b = _POOL_FREE.pop() if _POOL_FREE else None
    if b is None:
        b = _Buffers()
    return b


def _release_buffers(b: "_Buffers") -> None:
    with _POOL_LOCK:
        _POOL_FREE.append(b)
    _POOL_SEM.release()


def status() -> str:
    """ヘルスチェック用: ready / warming / unavailable"""
    if not _AVAILABLE:
        return "unavailable"
    return "ready" if _READY else "warming"


_LEVEL_INDEX = {"nyumon": 0, "shokyuu": 1, "chukyuu": 2, "joukyuu": 3}


def find_best_move_fast(
    state, ai_player: str, max_depth: int, time_limit: float,
    noise: int = 0, max_moves: int = 25, weights: Optional[dict] = None,
    return_score: bool = False, info: Optional[dict] = None, nn: Optional[str] = None,
    rfp: int = 0, evf: int = 0, chkx: int = 0, rcapx: int = 0, mate: int = 0, razor: int = 0,
    dcapd: int = 0,
):
    """nn: 学習型評価の重みファイル（logic/ai/weights/ からの名前。None なら手作り評価だけ）。
    rfp: Reverse Futility Pruning の幅（0 なら使わない。環境変数 GUNGI_RFP で上書きできる）。
    evf: 2 なら王手の局面で受けになり得ない手を読まない（読みの結果は同じで速くなる。環境変数 GUNGI_EVF で上書きできる）。
    chkx: 1 以上なら、残り深さがこれ以上の局面で、候補手の上限で切られる王手の手も追加で読む（環境変数 GUNGI_CHKX で上書きできる）。
    rcapx: k なら、ルートの手への相手の応手の局面で候補手の上限より後ろの手を k 手追加して、まず 2 段浅く読む（環境変数 GUNGI_RCAPX で上書きできる）。
    mate: d なら、指す手を決めたあと、その手で相手に王手だけで d 手以内に帥を取り切られないかを確かめ、
    取り切られるなら評価値の高い順に次の手を確かめて、取り切られない最初の手に替える（環境変数 GUNGI_MATED で上書きできる）。
    razor: 0 より大きければ、零窓の局面で残り深さ 2 以下、静的評価に「razor×残り深さ」を足しても窓に届かないとき、
    静止探索で確かめ、それでも届かなければ読まずに打ち切る（Razoring。環境変数 GUNGI_RAZOR で上書きできる）。
    dcapd: 0 より大きければ、残り深さが dcapd を超える局面で候補手の上限を 1 段ごとに 2 手増やす
    （根元に近い局面ほど広く読む。環境変数 GUNGI_DCAPD・GUNGI_DCAPS で上書きできる）。"""
    b = _acquire_buffers()
    try:
        return _find_best_move_locked(b, state, ai_player, max_depth, time_limit, noise,
                                      max_moves, weights, return_score, info, nn, rfp, evf, chkx, rcapx, mate, razor, dcapd)
    finally:
        _release_buffers(b)


def _find_best_move_locked(b, state, ai_player, max_depth, time_limit, noise, max_moves,
                           weights, return_score, info, nn=None, rfp=0, evf=0, chkx=0, rcapx=0, mate=0, razor=0, dcapd=0):
    start = time.time()
    board, heights, hands, side = state_to_arrays(state)
    b.B[0], b.H[0], b.HD[0], b.SIDE[0], b.OVER[0] = board, heights, hands, side, 0
    ai = 0 if ai_player == "black" else 1
    # ルートの零窓探索・途中で時間切れになった反復の利用は、手をランダムに選ばない（noise=0）ときだけ使う
    # （ランダムに選ぶときは、最善以外の手にも正確な評価値が必要なため）
    exact_root = noise == 0
    use_partial = exact_root and _knob("PARTIAL", 1) == 1
    root_sort = _knob("ROOTSORT", 0) == 1
    P = np.array([state.rules.max_stack, 1 if state.rules.sui_can_tsuke else 0, _knob("QDEPTH", 4),
                  _knob("NULLBOTH", 1), _knob("LMR", 0), _knob("NMR", 0), _knob("CHECKEXT", 0),
                  _knob("QFIX", 1), _knob("INCHECK", 1), _knob("KINGORD", 1),
                  _knob("ROOTPVS", 0) if exact_root else 0, _knob("ESCAPE", 1), _knob("HANGMODE", 0),
                  _knob("LORD", 1), _knob("THREAT", 0), _knob("TTSTD", 3),
                  _knob("RFP", rfp), _knob("FUT", 0), _knob("LATT", 0), _knob("LORDMIN", 0),
                  _knob("PVCAP", 20), _knob("EVF", evf),
                  _knob("CHKX", chkx), _knob("RCAPX", rcapx), _knob("RCAPR", 2),
                  _knob("RAZOR", razor), _knob("DCAPD", dcapd), _knob("DCAPS", 2)], np.int64)
    W, PV, HB, HR = weights_to_arrays(weights or {}, nn, _LEVEL_INDEX.get(state.level, 0))
    # GUNGI_TTKEEP=1: 評価の設定（重み・ルール・探索の設定）が前回と同じなら置換表を引き継ぐ（実験用）。
    # 置換表・評価のキャッシュの値は AI 側から見た値なので、AI の色が違う探索には引き継がない
    key = (W.tobytes(), PV.tobytes(), HB.tobytes(), HR.tobytes(), P.tobytes(), ai)
    b.reset(keep=_knob("TTKEEP", 0) == 1 and b.key == key)
    b.key = key

    gen = np.zeros(core.MAX_MOVES_GEN, np.int64)
    n = core.gen_moves(board, heights, hands, ai, P[0], P[1], gen, 0)
    if n == 0:
        return None
    # ルートは「取る駒の価値が高い順」に並べる（search._order_moves と同じ）
    moves = list(gen[:n])
    moves.sort(key=lambda m: -(core.ORDER_PV[(int(board[(m >> 12) & 0xF, (m >> 8) & 0xF,
                                                       heights[(m >> 12) & 0xF, (m >> 8) & 0xF] - 1]) - 1) >> 1]
                                if ((m >> 24) & 0xF) == 1 else 0))

    cnt = Counter(state.position_history)
    hist_keys = np.array(sorted(cnt), dtype=np.uint64)
    hist_cnt = np.array([cnt[k] for k in sorted(cnt)], dtype=np.int64)
    stats = np.zeros(3, np.int64)   # [ノード数, 時間切れ, 読み終えたルートの手の数]
    deadline = 0.0   # 未使用（時間切れはタイマーで stats[1] を立てて知らせる）
    timer = threading.Timer(max(0.0, start + time_limit - time.time()), stats.__setitem__, (1, 1))
    timer.daemon = True
    timer.start()

    best_move = moves[0]
    prev_score = 0.0
    completed = 0
    last_scored = None   # 最後に読み終えた深さの (評価値, 手) の一覧（評価値の高い順）
    partial = 0   # 途中で時間切れになった反復の結果で最善手を変えたら 1
    asp0 = _knob("ASP", float(_ASP_DELTA))   # ルートの窓の初期の幅（実験用）
    for depth in range(1, max_depth + 1):
        asp = asp0
        lo = -inf if depth == 1 else prev_score - asp
        hi = inf if depth == 1 else prev_score + asp
        scored = None
        fh_move = None   # この深さで窓の上限を超えた（前の最善より良いとわかった）手
        for attempt in range(4):
            if attempt == 3:
                lo, hi = -inf, inf
            root = np.array(moves, np.int64)
            scores = np.full(len(moves), -inf, np.float64)
            stats[2] = 0
            ok = core.search_root(b.B, b.H, b.HD, b.SIDE, ai, depth, lo, hi, root, len(moves), scores, b.OVER, P, W, PV, HB, HR,
                                  b.tt_k, b.tt_i, b.tt_s, b.killers, b.hist, b.ev_key, b.ev_val,
                                  b.path, hist_keys, hist_cnt, stats, deadline, b.mbuf, max_moves)
            if not ok:
                if use_partial:
                    # 読み終えた手の中に、1 手目（前の反復の最善手）より確かに良い手があれば採用する
                    k = int(stats[2])
                    cand = None
                    if k >= 2 and scores[0] < hi:
                        j = int(np.argmax(scores[:k]))
                        if j > 0 and scores[j] > max(scores[0], lo):
                            cand = moves[j]
                    if cand is None:
                        cand = fh_move
                    if cand is not None and cand != best_move:
                        best_move = cand
                        partial = 1
                break
            best_s = float(scores.max())
            if depth > 1 and attempt < 3:
                if best_s <= lo:
                    asp *= 2
                    lo = prev_score - asp
                    continue
                if best_s >= hi:
                    asp *= 2
                    hi = prev_score + asp
                    jb = int(np.argmax(scores))
                    fh_move = moves[jb]
                    if root_sort and jb > 0:
                        moves = [moves[jb]] + moves[:jb] + moves[jb + 1:]
                    continue
            scored = list(zip(scores.tolist(), moves))
            prev_score = best_s
            break
        if scored is None:
            break
        completed = depth
        partial = 0
        scored.sort(key=lambda x: x[0], reverse=True)
        last_scored = scored
        top = scored[0][0]
        if noise > 0 and top < 90_000:
            best_move = random.choice([m for s, m in scored if s >= top - noise])
        else:
            best_move = scored[0][1]
        if root_sort:
            # 次の反復は、今回の評価値の高い順に読む（最善手を先頭に）
            moves = [best_move] + [m for s, m in scored if m != best_move]
        else:
            moves = [best_move] + [m for m in moves if m != best_move]

    timer.cancel()
    mated = _knob("MATED", mate)
    mate_k = 0
    if mated > 0 and last_scored is not None and noise == 0 and abs(prev_score) < 90_000:
        # 勝ち・負けが読み切れているときは確かめない（読み切れた手順は探索の方が正しい）
        best_move, mate_k = _mate_guard(board, heights, hands, ai, int(P[0]), int(P[1]), best_move, last_scored,
                                        mated, _knob("MATEN", _MATE_NODES), _knob("MATET", _MATE_TOTAL),
                                        lim0=_knob("MATEN0", _MATE_NODES0))
    if info is not None:
        info["mate_k"] = mate_k   # 0: 最善手のまま、1 以上: 何番目の候補に替えたか、-1: どの手も取り切られる
        info["depth"] = completed
        info["partial"] = partial
        info["root_moves"] = n
        info["score"] = prev_score
        info["nodes"] = int(stats[0])
    move = decode_move(best_move)
    if return_score:
        return move, prev_score
    return move


_MATE_NODES = 20000    # 詰みの確かめで 1 手あたりに読む局面の上限
_MATE_NODES0 = 100000  # 最善手（1 番目の候補）だけは多めに読む（2 万局面で読み切れない手の 9 割は詰まないので、替えすぎないように）
_MATE_TOTAL = 160000   # 全部の手で読む局面の上限（1 局面およそ 5 マイクロ秒）


def _mate_guard(board, heights, hands, ai, ms, sct, best_move, scored, maxd, lim, total, lim0=0):
    """best_move から順に（次は評価値の高い順）、指したあと相手に王手だけで帥を取り切られない手を探す。
    1 手あたり lim 局面（最善手だけは lim0 > 0 なら lim0 局面）、全部で total 局面まで読む。上限に達して確かめきれなかった手は、
    詰まないと確かめた手がほかになければ採る（詰むと確かめた手よりはよい）。
    返り値: (選んだ手, 何番目の候補か（どの手も取り切られるなら -1 で best_move のまま）)"""
    n_ply = maxd + 2
    MB = np.zeros((n_ply, 9, 9, 3), np.int64)
    MH = np.zeros((n_ply, 9, 9), np.int64)
    MHD = np.zeros((n_ply, 2, N_TYPES), np.int64)
    mv = np.zeros((n_ply, core.MAX_MOVES_GEN), np.int64)
    vr = np.zeros(64, np.int64)
    vc = np.zeros(64, np.int64)
    ve = np.zeros(64, np.int64)
    emask = np.zeros(81, np.int64)
    cbuf = np.zeros(core.MAX_MOVES_GEN, np.int64)
    first = np.zeros(1, np.int64)
    cands = [best_move] + [m for s, m in scored if m != best_move and s > -90_000]
    nodes = 0
    unknown = None   # 上限に達して確かめきれなかった最初の手
    for k, m in enumerate(cands):
        lim_k = lim0 if (k == 0 and lim0 > 0) else lim
        if total - nodes < lim_k // 10:
            break
        MB[0], MH[0], MHD[0] = board, heights, hands
        if core.make_move(MB[0], MH[0], MHD[0], ai, m) == 1:
            return m, k   # 相手の帥を取る手
        cnt = np.array([0, min(lim_k, total - nodes)], np.int64)
        d = core.mate_search(MB, MH, MHD, 1 - ai, maxd, ms, sct, mv, vr, vc, ve, emask, cbuf, cnt, first)
        nodes += int(cnt[0])
        if d == 0:
            if cnt[0] <= cnt[1]:
                return m, k   # 詰まないと確かめた
            if unknown is None:
                unknown = (m, k)
    if unknown is not None:
        return unknown[0], unknown[1]
    return best_move, -1


def warmup() -> None:
    """コンパイルを済ませて使える状態にする（約 45 秒）。"""
    global _READY
    if not _AVAILABLE or _READY:
        return
    from logic.game_engine import create_initial_state
    from logic.ai.weights import load_weights
    s = create_initial_state("nyumon", "ai_vs_ai", None, "easy", "easy")
    find_best_move_fast(s, "black", max_depth=2, time_limit=300.0, max_moves=15,
                        weights=load_weights("tier2"), mate=3)   # mate: 詰みの確かめもコンパイルしておく
    _READY = True


def start_background_warmup() -> None:
    """サーバー起動時に呼ぶ。コンパイル中のリクエストは Python 版で処理される。"""
    if _AVAILABLE and not _READY:
        threading.Thread(target=_safe_warmup, daemon=True).start()


def _safe_warmup() -> None:
    """コンパイルは別プロセスで行い、成功したらキャッシュを読み込む。
    コンパイル中はメモリを 400MB 以上使うため、メモリ不足で落ちても
    サーバー本体は巻き込まれず Python 版の AI で動き続けるようにする。"""
    global _AVAILABLE
    import subprocess
    import sys
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    try:
        r = subprocess.run(
            [sys.executable, "-c", "from logic.ai import fast; fast.warmup()"],
            cwd=backend_dir, timeout=900,
        )
        if r.returncode != 0:
            _AVAILABLE = False
            return
        warmup()   # キャッシュから読み込むだけなので数秒で終わる
    except Exception:
        _AVAILABLE = False   # コンパイルできなかったら以後は Python 版を使う
