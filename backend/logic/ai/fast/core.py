"""
高速エンジン本体（Numba でコンパイルする）。

logic/movement.py・logic/ai/evaluate.py・logic/ai/search.py と同じ判定・評価・探索を
配列上で行う。Python 版との一致は tests/test_fast_engine.py で確認する。
"""

import numpy as np
from numba import njit

from logic.ai.fast.tables import (
    OFF_N, OFF_DR, OFF_DC, OFF_JUMP, OFF_PLEN, OFF_PATH, SLIDE_KIND, SLIDE_DIRS,
    IS_JUMP_PIECE, MOB, FIX_N, FIX_DX, FIX_DY, JMP_N, JMP_DX, JMP_DY,
    Z_BOARD, Z_HAND, Z_TURN, CENTER, N_TYPES, T_SUI, T_TAI, T_CHU, T_BOU,
    W_CENTER, W_STACK_RATIO, W_FORWARD, W_MOBILITY, W_THREAT, W_SUI_THREAT, W_FORTRESS,
    W_SAFETY_RADIUS, W_SAFETY_PENALTY, W_ISOLATED, W_BOU, W_SUI_MOB, W_RAY, W_HANGING,
    W_FRONTLINE, W_ARATA, W_PHASE_OPEN, W_PHASE_END, W_HAS_HB,
    W_KZ_ATTACK, W_SUI_CHECK, W_SUI_ESCAPE, W_ORD_BASE,
    W_NN, W_NN_H, W_NN_ATT, W_LEVEL, W_NN_ATTR, W_NN_ATTO, W_NN_BASE,
    KIND_AUTO, KIND_CAPTURE, KIND_TSUKE_ENEMY, KIND_ARATA, KIND_BOUSHOU,
)

# 手の並べ替えに使う駒価値（search.py の PIECE_VALUES と同じ Tier0 定数）
from logic.ai.evaluate import PIECE_VALUES as _PV0
from logic.ai.fast.tables import PT_INDEX as _PTI
ORDER_PV = np.zeros(N_TYPES, np.float64)
for _pt, _v in _PV0.items():
    ORDER_PV[_PTI[_pt]] = _v

MAX_PLY = 48
MAX_MOVES_GEN = 1024
TT_BITS = 20
TT_SIZE = 1 << TT_BITS
EV_BITS = 18
EV_SIZE = 1 << EV_BITS
TT_EXACT, TT_LOWER, TT_UPPER = 0, 1, 2
INF = 1e18


@njit(cache=True, inline="always")
def ptype(code):
    return (code - 1) >> 1


@njit(cache=True, inline="always")
def powner(code):
    return (code - 1) & 1


@njit(cache=True, inline="always")
def encode(kind, fr, fc, tr, tc, extra):
    return (kind << 24) | (fr << 20) | (fc << 16) | (tr << 12) | (tc << 8) | extra


# ── 合法手（movement.get_valid_moves と同じ順序・判定） ─────────────────────────

@njit(cache=True)
def valid_moves(board, heights, r, c, max_stack, sui_can_tsuke, out_r, out_c, out_et):
    """(r,c) の最上段の駒の移動先を out_* に書き、件数を返す。out_et[i]=1 は敵駒へのツケ可。"""
    h = heights[r, c]
    if h == 0:
        return 0
    code = board[r, c, h - 1]
    t = ptype(code)
    player = powner(code)
    no_tsuke = (t == T_SUI) and (sui_can_tsuke == 0)
    n = 0
    sk = SLIDE_KIND[t]
    if sk != 0:
        for d in range(4):
            dr = SLIDE_DIRS[sk, d, 0]
            dc = SLIDE_DIRS[sk, d, 1]
            r2 = r + dr
            c2 = c + dc
            while 0 <= r2 < 9 and 0 <= c2 < 9:
                h2 = heights[r2, c2]
                if h2 == 0:
                    out_r[n] = r2; out_c[n] = c2; out_et[n] = 0; n += 1
                else:
                    top2 = board[r2, c2, h2 - 1]
                    tsuke_ok = (not no_tsuke) and h2 < max_stack and h2 <= h and ptype(top2) != T_SUI
                    if powner(top2) == player:
                        if tsuke_ok:
                            out_r[n] = r2; out_c[n] = c2; out_et[n] = 0; n += 1
                    else:
                        if tsuke_ok or h2 <= h:
                            out_r[n] = r2; out_c[n] = c2; out_et[n] = 1 if tsuke_ok else 0; n += 1
                    break
                r2 += dr
                c2 += dc
    hh = h if h <= 3 else 3
    for k in range(OFF_N[t, hh, player]):
        r2 = r + OFF_DR[t, hh, player, k]
        c2 = c + OFF_DC[t, hh, player, k]
        if not (0 <= r2 < 9 and 0 <= c2 < 9):
            continue
        is_jump = OFF_JUMP[t, hh, player, k]
        blocked = False
        for j in range(OFF_PLEN[t, hh, player, k]):
            mh = heights[r + OFF_PATH[t, hh, player, k, j, 0], c + OFF_PATH[t, hh, player, k, j, 1]]
            if mh > 0 and (is_jump == 0 or mh > h):
                blocked = True
                break
        if blocked:
            continue
        h2 = heights[r2, c2]
        if h2 == 0:
            out_r[n] = r2; out_c[n] = c2; out_et[n] = 0; n += 1
            continue
        top2 = board[r2, c2, h2 - 1]
        tsuke_ok = (not no_tsuke) and h2 < max_stack and h2 <= h and ptype(top2) != T_SUI
        if powner(top2) == player:
            if tsuke_ok:
                out_r[n] = r2; out_c[n] = c2; out_et[n] = 0; n += 1
        else:
            if tsuke_ok or h2 <= h:
                out_r[n] = r2; out_c[n] = c2; out_et[n] = 1 if tsuke_ok else 0; n += 1
    return n


@njit(cache=True)
def arata_positions(board, heights, side, max_stack, out_r, out_c):
    front = -1
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h > 0 and powner(board[r, c, h - 1]) == side:
                if side == 0:
                    if front < 0 or r < front:
                        front = r
                else:
                    if front < 0 or r > front:
                        front = r
    if front < 0:
        return 0
    n = 0
    for r in range(9):
        if side == 0 and r < front:
            continue
        if side == 1 and r > front:
            continue
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                out_r[n] = r; out_c[n] = c; n += 1
            else:
                top = board[r, c, h - 1]
                if powner(top) == side and h < max_stack and ptype(top) != T_SUI:
                    out_r[n] = r; out_c[n] = c; n += 1
    return n


@njit(cache=True)
def gen_moves(board, heights, hands, side, max_stack, sui_can_tsuke, out, captures_only):
    """search.get_all_game_moves（captures_only=1 なら _get_capture_moves）と同じ手を out に書く。"""
    vr = np.empty(64, np.int64)
    vc = np.empty(64, np.int64)
    ve = np.empty(64, np.int64)
    n = 0
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0 or powner(board[r, c, h - 1]) != side:
                continue
            t = ptype(board[r, c, h - 1])
            k = valid_moves(board, heights, r, c, max_stack, sui_can_tsuke, vr, vc, ve)
            for i in range(k):
                tr = vr[i]
                tc = vc[i]
                h2 = heights[tr, tc]
                if h2 > 0 and powner(board[tr, tc, h2 - 1]) != side:
                    out[n] = encode(KIND_CAPTURE, r, c, tr, tc, 0); n += 1
                    if captures_only == 0 and ve[i] == 1:
                        out[n] = encode(KIND_TSUKE_ENEMY, r, c, tr, tc, 0); n += 1
                        if t == T_BOU:
                            for idx in range(h2):
                                pc = board[tr, tc, idx]
                                if powner(pc) != side and hands[side, ptype(pc)] > 0:
                                    out[n] = encode(KIND_BOUSHOU, r, c, tr, tc, idx); n += 1
                elif captures_only == 0:
                    out[n] = encode(KIND_AUTO, r, c, tr, tc, 0); n += 1
    if captures_only == 0:
        ar = np.empty(81, np.int64)
        ac = np.empty(81, np.int64)
        na = -1
        for t in range(N_TYPES):
            if hands[side, t] == 0:
                continue
            if na < 0:
                na = arata_positions(board, heights, side, max_stack, ar, ac)
            for i in range(na):
                out[n] = encode(KIND_ARATA, 0, 0, ar[i], ac[i], t); n += 1
    return n


# ── 指し手の適用（search._apply_move_inplace と同じ） ──────────────────────────

@njit(cache=True)
def make_move(board, heights, hands, side, m):
    """手を適用する。帥が取られて終局したら 1 を返す。"""
    kind = (m >> 24) & 0xF
    fr = (m >> 20) & 0xF
    fc = (m >> 16) & 0xF
    tr = (m >> 12) & 0xF
    tc = (m >> 8) & 0xF
    extra = m & 0xFF
    sui_taken = 0
    if kind == KIND_ARATA:
        hands[side, extra] -= 1
        board[tr, tc, heights[tr, tc]] = extra * 2 + side + 1
        heights[tr, tc] += 1
        return 0
    piece = board[fr, fc, heights[fr, fc] - 1]
    heights[fr, fc] -= 1
    board[fr, fc, heights[fr, fc]] = 0
    if kind == KIND_BOUSHOU:
        hands[side, ptype(board[tr, tc, extra])] -= 1
        board[tr, tc, extra] = ptype(board[tr, tc, extra]) * 2 + side + 1
        board[tr, tc, heights[tr, tc]] = piece
        heights[tr, tc] += 1
        return 0
    if kind == KIND_CAPTURE:
        while heights[tr, tc] > 0 and powner(board[tr, tc, heights[tr, tc] - 1]) != side:
            if ptype(board[tr, tc, heights[tr, tc] - 1]) == T_SUI:
                sui_taken = 1
            heights[tr, tc] -= 1
            board[tr, tc, heights[tr, tc]] = 0
    board[tr, tc, heights[tr, tc]] = piece
    heights[tr, tc] += 1
    return sui_taken


@njit(cache=True)
def compute_hash(board, heights, hands, side):
    hsh = np.uint64(0)
    for r in range(9):
        for c in range(9):
            for layer in range(heights[r, c]):
                code = board[r, c, layer]
                hsh ^= Z_BOARD[r, c, layer, ptype(code), powner(code)]
    for o in range(2):
        for t in range(N_TYPES):
            cnt = hands[o, t]
            if cnt > 0:
                hsh ^= Z_HAND[t, o, cnt if cnt <= 10 else 10]
    if side == 0:
        hsh ^= Z_TURN
    return hsh


# ── 評価関数（evaluate.evaluate と同じ） ──────────────────────────────────────

@njit(cache=True)
def _find_sui(board, heights, player):
    sr = -1
    sc = -1
    for r in range(9):
        for c in range(9):
            for layer in range(heights[r, c]):
                code = board[r, c, layer]
                if ptype(code) == T_SUI and powner(code) == player:
                    sr = r
                    sc = c
    return sr, sc


@njit(cache=True)
def evaluate(board, heights, hands, ai, max_stack, sui_can_tsuke, W, PV, HB, HR):
    return evaluate_ex(board, heights, hands, ai, ai, 0, max_stack, sui_can_tsuke, W, PV, HB, HR)


@njit(cache=True)
def evaluate_ex(board, heights, hands, ai, stm, hmode, max_stack, sui_can_tsuke, W, PV, HB, HR):
    att = np.zeros((2, 9, 9), np.int64)
    return _evaluate_body(board, heights, hands, ai, stm, hmode, max_stack, sui_can_tsuke, W, PV, HB, HR, att, False)


@njit(cache=True)
def evaluate_att(board, heights, hands, ai, max_stack, sui_can_tsuke, W, PV, HB, HR, att):
    """evaluate と同じ値を返し、att[pl, r, c]（両者の各マスへ動ける手の数）も埋める（学習型評価の入力に使う）。"""
    att[:] = 0
    return _evaluate_body(board, heights, hands, ai, ai, 0, max_stack, sui_can_tsuke, W, PV, HB, HR, att, True)


@njit(cache=True)
def _evaluate_body(board, heights, hands, ai, stm, hmode, max_stack, sui_can_tsuke, W, PV, HB, HR, att, full_att):
    """evaluate に手番 stm と浮き駒の数え方 hmode を足したもの。

    hmode=0: AI 側の駒だけを数える（従来どおり。手番は見ない）
    hmode=1: 手番側の駒だけを数える（手番でない側の取られそうな駒は静止探索が取る手として読むので数えない）
    hmode=2: 両方の駒を数える
    """
    human = 1 - ai
    score = 0.0

    # 駒得（フェーズ別の手駒比率）
    count = 0
    for r in range(9):
        for c in range(9):
            count += heights[r, c]
    if count >= W[W_PHASE_OPEN]:
        hand_ratio = HR[0]
    elif count <= W[W_PHASE_END]:
        hand_ratio = HR[2]
    else:
        hand_ratio = HR[1]
    for r in range(9):
        for c in range(9):
            for layer in range(heights[r, c]):
                code = board[r, c, layer]
                t = ptype(code)
                if t == T_SUI:
                    continue
                if powner(code) == ai:
                    score += PV[t]
                else:
                    score -= PV[t]
    for t in range(N_TYPES):
        for _ in range(hands[ai, t]):
            score += float(int(PV[t] * hand_ratio))
        for _ in range(hands[human, t]):
            score -= float(int(PV[t] * hand_ratio))

    # 位置・スタック構造・機動力・跳び駒・孤立・射線
    mob_ai = 0
    mob_hu = 0
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                continue
            top = board[r, c, h - 1]
            t = ptype(top)
            owner = powner(top)
            sign = 1.0 if owner == ai else -1.0
            hh = h if h <= 3 else 3
            if owner == ai:
                mob_ai += MOB[t, hh]
            else:
                mob_hu += MOB[t, hh]
            if t != T_SUI:
                center = CENTER[r, c] * W[W_CENTER]
                stack_bonus = float(int(PV[t] * W[W_STACK_RATIO] * (h - 1)))
                if owner == 0:
                    fwd = max(0, 6 - r) * W[W_FORWARD]
                else:
                    fwd = max(0, r - 2) * W[W_FORWARD]
                score += sign * (center + stack_bonus + fwd)
                if W[W_ISOLATED] != 0:
                    has_nb = False
                    for dr in range(-1, 2):
                        for dc in range(-1, 2):
                            if dr == 0 and dc == 0:
                                continue
                            nr = r + dr
                            nc = c + dc
                            if 0 <= nr < 9 and 0 <= nc < 9 and heights[nr, nc] > 0 \
                                    and powner(board[nr, nc, heights[nr, nc] - 1]) == owner:
                                has_nb = True
                    if not has_nb:
                        score -= sign * float(int(PV[t] * W[W_ISOLATED]))
            if W[W_HAS_HB] != 0 and h >= 2 and t != T_SUI and t != T_TAI and t != T_CHU:
                score += sign * float(int(PV[t] * (HB[hh - 1] - 1.0)))
            if IS_JUMP_PIECE[t] == 1 and (W[W_THREAT] != 0 or W[W_SUI_THREAT] != 0):
                rm = -1 if owner == 0 else 1
                for k in range(JMP_N[t, hh]):
                    tr = r + rm * JMP_DY[t, hh, k]
                    tc = c + JMP_DX[t, hh, k]
                    if not (0 <= tr < 9 and 0 <= tc < 9):
                        continue
                    h2 = heights[tr, tc]
                    if h2 == 0 or powner(board[tr, tc, h2 - 1]) == owner:
                        continue
                    if ptype(board[tr, tc, h2 - 1]) == T_SUI:
                        score += sign * W[W_SUI_THREAT]
                    else:
                        score += sign * W[W_THREAT]
            if W[W_RAY] != 0 and (t == T_TAI or t == T_CHU):
                sk = SLIDE_KIND[t]
                for d in range(4):
                    dr = SLIDE_DIRS[sk, d, 0]
                    dc = SLIDE_DIRS[sk, d, 1]
                    nr = r + dr
                    nc = c + dc
                    while 0 <= nr < 9 and 0 <= nc < 9:
                        if heights[nr, nc] > 0:
                            if powner(board[nr, nc, heights[nr, nc] - 1]) == owner:
                                score -= sign * W[W_RAY]
                            break
                        nr += dr
                        nc += dc
    if W[W_MOBILITY] != 0:
        score += (mob_ai - mob_hu) * W[W_MOBILITY]

    # 帥の囲い・帥の安全度・帥の逃げ場
    for pl in range(2):
        sign = 1.0 if pl == ai else -1.0
        sr, sc = _find_sui(board, heights, pl)
        if sr < 0:
            continue
        if W[W_FORTRESS] != 0:
            thick = 0
            for dr in range(-1, 2):
                for dc in range(-1, 2):
                    if dr == 0 and dc == 0:
                        continue
                    nr = sr + dr
                    nc = sc + dc
                    if 0 <= nr < 9 and 0 <= nc < 9 and heights[nr, nc] > 0 \
                            and powner(board[nr, nc, heights[nr, nc] - 1]) == pl:
                        thick += heights[nr, nc]
            score += sign * thick * W[W_FORTRESS]
        rad = int(W[W_SAFETY_RADIUS])
        danger = 0.0
        for dr in range(-rad, rad + 1):
            for dc in range(-rad, rad + 1):
                nr = sr + dr
                nc = sc + dc
                if not (0 <= nr < 9 and 0 <= nc < 9):
                    continue
                if heights[nr, nc] > 0 and powner(board[nr, nc, heights[nr, nc] - 1]) != pl:
                    dist = abs(dr) + abs(dc)
                    if dist <= 2:
                        danger -= (3 - dist) * W[W_SAFETY_PENALTY]
        score += sign * danger
    if W[W_SUI_MOB] != 0:
        sm = 0.0
        for pl in range(2):
            sign = 1.0 if pl == ai else -1.0
            rm = -1 if pl == 0 else 1
            for r in range(9):
                for c in range(9):
                    h = heights[r, c]
                    if h == 0:
                        continue
                    top = board[r, c, h - 1]
                    if ptype(top) != T_SUI or powner(top) != pl:
                        continue
                    hh = h if h <= 3 else 3
                    reach = 0
                    for k in range(FIX_N[T_SUI, hh]):
                        tr = r + rm * FIX_DY[T_SUI, hh, k]
                        tc = c + FIX_DX[T_SUI, hh, k]
                        if not (0 <= tr < 9 and 0 <= tc < 9):
                            continue
                        if heights[tr, tc] == 0 or powner(board[tr, tc, heights[tr, tc] - 1]) != pl:
                            reach += 1
                    sm += sign * reach
        score += W[W_SUI_MOB] * sm

    # 謀の寝返り（経路判定なしの近似、check_boushou_defection と同じ）
    if W[W_BOU] != 0:
        for pl in range(2):
            sign = 1.0 if pl == ai else -1.0
            rm = -1 if pl == 0 else 1
            for r in range(9):
                for c in range(9):
                    h = heights[r, c]
                    if h == 0:
                        continue
                    top = board[r, c, h - 1]
                    if ptype(top) != T_BOU or powner(top) != pl:
                        continue
                    hh = h if h <= 3 else 3
                    for k in range(FIX_N[T_BOU, hh]):
                        tr = r + rm * FIX_DY[T_BOU, hh, k]
                        tc = c + FIX_DX[T_BOU, hh, k]
                        if not (0 <= tr < 9 and 0 <= tc < 9):
                            continue
                        for layer in range(heights[tr, tc]):
                            pc = board[tr, tc, layer]
                            if powner(pc) != pl and hands[pl, ptype(pc)] > 0:
                                score += sign * float(int(PV[ptype(pc)] * W[W_BOU]))

    # 各マスへ動ける手の数（浮き駒と帥の周りへの攻めの両方で使う。合法手生成が評価の時間の大半を
    # 占めるので 1 回だけ数える。以前は相手の駒の分を 2 回生成していた）
    need_sui = W[W_KZ_ATTACK] != 0 or W[W_SUI_CHECK] != 0 or W[W_SUI_ESCAPE] != 0
    if need_sui or W[W_HANGING] != 0 or full_att:
        _count_attacks(board, heights, max_stack, sui_can_tsuke, att,
                       -1 if (need_sui or hmode != 0 or full_att) else human)

    # 浮き駒（相手の次の手で取られる自駒）
    if W[W_HANGING] != 0:
        for r in range(9):
            for c in range(9):
                h = heights[r, c]
                if h == 0:
                    continue
                top = board[r, c, h - 1]
                own = powner(top)
                if ptype(top) == T_SUI or att[1 - own, r, c] == 0:
                    continue
                if hmode == 0:
                    if own != ai:
                        continue
                elif hmode == 1:
                    if own != stm:
                        continue
                pen = float(int(PV[ptype(top)] * W[W_HANGING]))
                if own == ai:
                    score -= pen
                else:
                    score += pen

    # 前線・新の支配
    for pl in range(2):
        sign = 1.0 if pl == ai else -1.0
        has_hand = False
        for t in range(N_TYPES):
            if hands[pl, t] > 0:
                has_hand = True
        if W[W_FRONTLINE] != 0 and has_hand:
            front = -1
            for r in range(9):
                for c in range(9):
                    h = heights[r, c]
                    if h > 0 and powner(board[r, c, h - 1]) == pl:
                        if pl == 0:
                            if front < 0 or r < front:
                                front = r
                        else:
                            if front < 0 or r > front:
                                front = r
            if front >= 0:
                adv = (8 - front) if pl == 0 else front
                score += sign * adv * W[W_FRONTLINE]
    if W[W_ARATA] != 0:
        ar = np.empty(81, np.int64)
        ac = np.empty(81, np.int64)
        tot = 0.0
        for pl in range(2):
            sign = 1.0 if pl == ai else -1.0
            na = arata_positions(board, heights, pl, max_stack, ar, ac)
            for i in range(na):
                fwd = (8 - ar[i]) / 8.0 if pl == 0 else ar[i] / 8.0
                tot += sign * (1.0 + fwd)
        score += float(int(W[W_ARATA] * tot))

    # 帥の周りへの攻め: 相手の駒が帥の周り 8 マスに何手で届くか・帥を取れるか（王手）・安全な逃げ場の数
    if need_sui:
        score += _sui_attack_from(board, heights, ai, att, W)
    return score


@njit(cache=True, nogil=True)
def _count_attacks(board, heights, max_stack, sui_can_tsuke, att, only):
    """att[pl, r, c] += pl の駒が (r, c) へ動ける手の数（only >= 0 ならその手番の駒だけ数える）。"""
    vr = np.empty(64, np.int64)
    vc = np.empty(64, np.int64)
    ve = np.empty(64, np.int64)
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                continue
            pl = powner(board[r, c, h - 1])
            if only >= 0 and pl != only:
                continue
            k = valid_moves(board, heights, r, c, max_stack, sui_can_tsuke, vr, vc, ve)
            for i in range(k):
                att[pl, vr[i], vc[i]] += 1


@njit(cache=True, nogil=True)
def _sui_attack_terms(board, heights, ai, max_stack, sui_can_tsuke, W):
    att = np.zeros((2, 9, 9), np.int64)   # att[pl, r, c] = pl の駒が (r, c) へ動ける手の数
    _count_attacks(board, heights, max_stack, sui_can_tsuke, att, -1)
    return _sui_attack_from(board, heights, ai, att, W)


@njit(cache=True, nogil=True)
def _sui_attack_from(board, heights, ai, att, W):
    score = 0.0
    for pl in range(2):
        sign = 1.0 if pl == ai else -1.0
        en = 1 - pl
        sr, sc = _find_sui(board, heights, pl)
        if sr < 0:
            continue
        zone = 0
        for dr in range(-1, 2):
            for dc in range(-1, 2):
                if dr == 0 and dc == 0:
                    continue
                nr = sr + dr
                nc = sc + dc
                if 0 <= nr < 9 and 0 <= nc < 9:
                    zone += att[en, nr, nc]
        score -= sign * zone * W[W_KZ_ATTACK]
        if att[en, sr, sc] > 0:
            score -= sign * W[W_SUI_CHECK]
        if W[W_SUI_ESCAPE] != 0:
            hh = heights[sr, sc] if heights[sr, sc] <= 3 else 3
            rm = -1 if pl == 0 else 1
            esc = 0
            for k in range(FIX_N[T_SUI, hh]):
                tr = sr + rm * FIX_DY[T_SUI, hh, k]
                tc = sc + FIX_DX[T_SUI, hh, k]
                if not (0 <= tr < 9 and 0 <= tc < 9):
                    continue
                if heights[tr, tc] > 0 and powner(board[tr, tc, heights[tr, tc] - 1]) == pl:
                    continue
                if att[en, tr, tc] == 0:
                    esc += 1
            score += sign * esc * W[W_SUI_ESCAPE]
    return score


@njit(cache=True)
def has_sui(board, heights, player):
    sr, sc = _find_sui(board, heights, player)
    return sr >= 0


# ── 探索（search.pvs / quiescence と同じアルゴリズム） ──────────────────────────

@njit(cache=True)
def _is_quiet(m):
    kind = (m >> 24) & 0xF
    return kind == KIND_AUTO or kind == KIND_ARATA


NN_COMBO = np.full((3, 4), -1, np.int64)
for _k, (_l, _h) in enumerate([(0, 1), (0, 2), (1, 2), (0, 3), (1, 3), (2, 3)]):
    NN_COMBO[_l, _h] = _k
NN_NBOARD = 2 * N_TYPES * 6 * 81
NN_NHAND = 2 * N_TYPES * 4
NN_NFEAT = NN_NBOARD + NN_NHAND + 4


@njit(cache=True, nogil=True, fastmath=True)
def nn_eval_stm(board, heights, hands, side, W, att):
    """学習した評価の補正（手番側から見た値。scripts/ml/train_nn_eval.py の Net と同じ計算。手作り評価に足して使う）。
    att: 手作り評価が数えた両者の各マスへ動ける手の数（盤の向き・実際の手番のまま）。
    重みは W[W_NN_BASE:] に float32 で詰めてある。fastmath: 足し算の順番を入れ替えて SIMD でまとめて計算させる
    （結果の差は丸め誤差だけ）。"""
    Wf = W[W_NN_BASE:].view(np.float32)
    nh = int(W[W_NN_H])
    att_mode = int(W[W_NN_ATT])        # 1: 全レベル共通、2: レベルごとに別の重み
    att_r = int(W[W_NN_ATTR])          # 帥の周りの広さ（1: 3×3、2: 5×5）
    att_s = (2 * att_r + 1) * (2 * att_r + 1)
    att_o = 3 if W[W_NN_ATTO] != 0 else 1     # 帥の周りのマスの持ち主（空き/手番側/相手）も見るなら 3
    n_att = 2 * N_TYPES * 9 + 2 * att_s * att_o * 9   # 利きの特徴の数（一番上の駒の分＋帥の周りの分）
    att_base = NN_NFEAT + (int(W[W_LEVEL]) * n_att if att_mode == 2 else 0)
    o_b0 = (NN_NFEAT + (4 * n_att if att_mode == 2 else n_att)) * nh
    o_w1 = o_b0 + nh
    o_b1 = o_w1 + 32 * nh
    o_w2 = o_b1 + 32
    o_b2 = o_w2 + 32
    acc = np.empty(nh, np.float32)
    row = (NN_NBOARD + NN_NHAND + int(W[W_LEVEL])) * nh
    for j in range(nh):
        acc[j] = Wf[o_b0 + j] + Wf[row + j]
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                continue
            # 盤上の駒（持ち主・種類・段の組み合わせ・マス。手番側から見た向き）
            sq = (8 - r) * 9 + (8 - c) if side == 1 else r * 9 + c
            for l in range(h):
                code = board[r, c, l]
                o = powner(code)
                if side == 1:
                    o = 1 - o
                row = (((o * N_TYPES + ptype(code)) * 6 + NN_COMBO[l, h]) * 81 + sq) * nh
                for j in range(nh):
                    acc[j] += Wf[row + j]
            # 利き: 一番上の駒ごとに（持ち主・種類・自分の利き・相手の利き）
            code = board[r, c, h - 1]
            o = powner(code)
            if side == 1:
                o = 1 - o
            au = att[side, r, c] if att[side, r, c] < 2 else 2
            at = att[1 - side, r, c] if att[1 - side, r, c] < 2 else 2
            row = (att_base + ((o * N_TYPES + ptype(code)) * 3 + au) * 3 + at) * nh
            for j in range(nh):
                acc[j] += Wf[row + j]
    for oo in range(2):
        rel = 0 if oo == side else 1
        for t in range(N_TYPES):
            cnt = hands[oo, t]
            if cnt > 4:
                cnt = 4
            for k in range(cnt):
                row = (NN_NBOARD + (rel * N_TYPES + t) * 4 + k) * nh
                for j in range(nh):
                    acc[j] += Wf[row + j]
    # 利き: 自分の帥・相手の帥の周りのマスごとに（位置・（マスの持ち主）・自分の利き・相手の利き）
    for q in range(2):
        pl = side if q == 0 else 1 - side
        sr, sc = _find_sui(board, heights, pl)
        if sr < 0:
            continue
        vr0 = 8 - sr if side == 1 else sr
        vc0 = 8 - sc if side == 1 else sc
        k = 0
        for dr in range(-att_r, att_r + 1):
            for dc in range(-att_r, att_r + 1):
                vr = vr0 + dr
                vc = vc0 + dc
                if 0 <= vr <= 8 and 0 <= vc <= 8:
                    r = 8 - vr if side == 1 else vr
                    c = 8 - vc if side == 1 else vc
                    au = att[side, r, c] if att[side, r, c] < 2 else 2
                    at = att[1 - side, r, c] if att[1 - side, r, c] < 2 else 2
                    oc = 0   # 0: 空き、1: 手番側の駒、2: 相手の駒（一番上の駒の持ち主）
                    if att_o == 3 and heights[r, c] > 0:
                        oc = 1 if powner(board[r, c, heights[r, c] - 1]) == side else 2
                    row = (att_base + 2 * N_TYPES * 9 + (((q * att_s + k) * att_o + oc) * 3 + au) * 3 + at) * nh
                    for j in range(nh):
                        acc[j] += Wf[row + j]
                k += 1
    for j in range(nh):
        a = acc[j]
        acc[j] = 0.0 if a < 0.0 else (1.0 if a > 1.0 else a)
    out = np.float32(Wf[o_b2])
    for i in range(32):
        sm = Wf[o_b1 + i]
        rw = o_w1 + i * nh
        for j in range(nh):
            sm += Wf[rw + j] * acc[j]
        sm = 0.0 if sm < 0.0 else (1.0 if sm > 1.0 else sm)
        out += Wf[o_w2 + i] * sm
    return float(out) * 600.0


@njit(cache=True)
def _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val):
    key = compute_hash(B[ply], H[ply], HD[ply], SIDE[ply])
    idx = np.int64(key & np.uint64(EV_SIZE - 1))
    if ev_key[idx] == key and ev_val[idx] > -1e17:
        return ev_val[idx]
    if W[W_NN] != 0:
        # 学習型評価: 手番側から見た「手作り評価＋補正」を出して AI 側から見た値に直す（学習と同じく手作り評価は手番側を ai にして計算）
        side = SIDE[ply]
        att = np.zeros((2, 9, 9), np.int64)
        vs = evaluate_att(B[ply], H[ply], HD[ply], side, P[0], P[1], W, PV, HB, HR, att)
        vs += nn_eval_stm(B[ply], H[ply], HD[ply], side, W, att)
        v = vs if side == ai else -vs
    else:
        # P[12]: 浮き駒の数え方（evaluate_ex の hmode。既定 0 = 従来どおり）
        v = evaluate_ex(B[ply], H[ply], HD[ply], ai, SIDE[ply], P[12] if P.shape[0] > 12 else 0, P[0], P[1], W, PV, HB, HR)
    ev_key[idx] = key
    ev_val[idx] = v
    return v


@njit(cache=True)
def _child(B, H, HD, SIDE, ply, m):
    """ply の局面をコピーして手 m を指した局面を ply+1 に作る。帥を取ったら 1。"""
    B[ply + 1][:] = B[ply]
    H[ply + 1][:] = H[ply]
    HD[ply + 1][:] = HD[ply]
    over = make_move(B[ply + 1], H[ply + 1], HD[ply + 1], SIDE[ply], m)
    SIDE[ply + 1] = 1 - SIDE[ply]
    return over


@njit(cache=True, nogil=True)
def _tick(stats, deadline):
    # 時間切れは Python 側のタイマーが stats[1] = 1 を書き込んで知らせる
    # （Numba 内で時計を読むとキャッシュできなくなるため。探索中は GIL を解放している）
    stats[0] += 1
    return stats[1] == 1


# 静止探索（取る手だけを qdepth 手先（最大 6）まで読む。既定は 2）。search.quiescence と同じ判定。
# 再帰関数を別の再帰関数（pvs）から呼ぶと Numba のキャッシュ読み込みで落ちるため、
# 深さごとに関数を分けて再帰をなくしている（quiescence → _q5 → … → _q1 → _q0）。
@njit(cache=True, nogil=True)
def _q0(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
        stats, deadline, mbuf):
    """静止探索の末端（静的評価のみ）。"""
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    if SIDE[ply] == ai:
        if stand >= beta:
            return beta
    else:
        if stand <= alpha:
            return alpha
    return stand


@njit(cache=True, nogil=True)
def _q1(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q0(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


@njit(cache=True, nogil=True)
def _q2(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q1(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


@njit(cache=True, nogil=True)
def _q3(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q2(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


@njit(cache=True, nogil=True)
def _q4(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q3(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


@njit(cache=True, nogil=True)
def _q5(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q4(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


@njit(cache=True, nogil=True)
def quiescence(B, H, HD, SIDE, ply, ai, alpha, beta, qdepth, OVER, P, W, PV, HB, HR, ev_key, ev_val,
               stats, deadline, mbuf):
    if _tick(stats, deadline):
        return 0.0
    # P[7]=1: 帥を取った直後なら、静的評価で打ち切る前に勝ち負けを返す（以前は見落としていた）
    if P[7] == 1 and OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    stand = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
    maximizing = SIDE[ply] == ai
    if maximizing:
        if stand >= beta:
            return beta
        alpha = max(alpha, stand)
    else:
        if stand <= alpha:
            return alpha
        beta = min(beta, stand)
    if qdepth == 0:
        return stand
    if OVER[ply] != 0:
        return 90000.0 if OVER[ply] - 1 == ai else -90000.0
    moves = mbuf[ply]
    n = gen_moves(B[ply], H[ply], HD[ply], SIDE[ply], P[0], P[1], moves, 1)
    # 取る駒の価値が高い順（安定ソート）
    keys = np.empty(n, np.float64)
    for i in range(n):
        tr = (moves[i] >> 12) & 0xF
        tc = (moves[i] >> 8) & 0xF
        keys[i] = -ORDER_PV[ptype(B[ply][tr, tc, H[ply][tr, tc] - 1])]
    order = np.argsort(keys, kind="mergesort")
    ordered = moves[:n][order].copy()
    for i in range(n):
        over = _child(B, H, HD, SIDE, ply, ordered[i])
        OVER[ply + 1] = (SIDE[ply] + 1) if over == 1 else 0
        v = _q5(B, H, HD, SIDE, ply + 1, ai, alpha, beta, qdepth - 1, OVER, P, W, PV, HB, HR,
                  ev_key, ev_val, stats, deadline, mbuf)
        if stats[1] == 1:
            return 0.0
        if maximizing:
            if v >= beta:
                return beta
            alpha = max(alpha, v)
        else:
            if v <= alpha:
                return alpha
            beta = min(beta, v)
    return alpha if maximizing else beta


# ── PVS（search.pvs と同じアルゴリズムを、再帰を使わず明示的なスタックで実行する） ────────
# Numba は再帰関数をキャッシュから読み込むと落ちるため、各深さの状態を配列（フレーム）に持ち、
# 「子局面を探索する」「子の結果を受け取る」をループで処理する。
# ステージ: 子の探索を終えたあとにどこから再開するかを表す。
LOSS_SCORE = 90000.0   # これ以上（以下）は勝ち（負け）が確定した評価値

ST_ENTER, ST_AFTER_NULL, ST_GEN, ST_NEXT, ST_AFTER_S1, ST_AFTER_S2, ST_AFTER_S3, ST_FINISH = 0, 1, 2, 3, 4, 5, 6, 7


# 取らない手の特徴（学習した並べ替え用）。番号の範囲:
# 0 種類(6) / 6 動かす駒(14) / 20 打つ駒(14) / 34 移動先の段・動かす(9) / 43 移動先の段・打つ(9) /
# 52 前進量(6) / 58 中央からの列の距離(5) / 63 相手の帥までの距離・動かす(5) / 68 同・打つ(5) /
# 73 自分の帥までの距離(3) / 76 取られそうな駒を動かす(3, 駒の価値別) / 79 移動先の隣の敵駒の数(3) /
# 82 移動先の隣の自駒の数(3) / 85 移動後の高さ(3) / 88 手駒の数・動かす(4) / 92 同・打つ(4) / 96 動かす前の高さ(3) /
# 100 相手が動ける（取られうる）マスへ動かす(3, 駒の価値別) / 103 同・打つ(3)
QF_KIND, QF_TYPE_B, QF_TYPE_D, QF_ROW_B, QF_ROW_D, QF_ADV, QF_COL, QF_KD_B, QF_KD_D, QF_OD, QF_THR, \
    QF_ENADJ, QF_OWNADJ, QF_HAFT, QF_HAND_B, QF_HAND_D, QF_FROMH, QF_DATT_B, QF_DATT_D = \
    0, 6, 20, 34, 43, 52, 58, 63, 68, 73, 76, 79, 82, 85, 88, 92, 96, 100, 103


@njit(cache=True, nogil=True)
def _adj_counts(board, heights, side, own_adj, en_adj):
    """各マスの隣（8 方向）にある自駒・敵駒（最上段）の数。"""
    for k in range(81):
        own_adj[k] = 0
        en_adj[k] = 0
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                continue
            mine = powner(board[r, c, h - 1]) == side
            for dr in range(-1, 2):
                for dc in range(-1, 2):
                    if dr == 0 and dc == 0:
                        continue
                    nr = r + dr
                    nc = c + dc
                    if 0 <= nr < 9 and 0 <= nc < 9:
                        if mine:
                            own_adj[nr * 9 + nc] += 1
                        else:
                            en_adj[nr * 9 + nc] += 1


@njit(cache=True, nogil=True)
def _qfeat(board, heights, side, m, er, ec, osr, osc, thr, hand_n, own_adj, en_adj, att, out):
    """取らない手 m の特徴番号を out に書き、個数を返す（er,ec / osr,osc は相手 / 自分の帥の位置、なければ -1）。
    att[pl, r, c] は pl の駒が (r, c) へ動ける手の数（相手側 1-side の分だけ使う。すべて 0 なら特徴 100〜105 は出ない）。"""
    kind = (m >> 24) & 0xF
    fr = (m >> 20) & 0xF
    fc = (m >> 16) & 0xF
    tr = (m >> 12) & 0xF
    tc = (m >> 8) & 0xF
    h2 = heights[tr, tc]
    drop = kind == KIND_ARATA
    if drop:
        t = m & 0xFF
        kf = 3 if h2 == 0 else 4
    else:
        t = ptype(board[fr, fc, heights[fr, fc] - 1])
        if kind == KIND_AUTO:
            kf = 0 if h2 == 0 else 1
        elif kind == KIND_TSUKE_ENEMY:
            kf = 2
        else:
            kf = 5
    k = 0
    out[k] = QF_KIND + kf
    k += 1
    out[k] = (QF_TYPE_D if drop else QF_TYPE_B) + t
    k += 1
    rel_to = (8 - tr) if side == 0 else tr
    out[k] = (QF_ROW_D if drop else QF_ROW_B) + rel_to
    k += 1
    if not drop:
        rel_fr = (8 - fr) if side == 0 else fr
        adv = rel_to - rel_fr
        if adv < -2:
            adv = -2
        elif adv > 3:
            adv = 3
        out[k] = QF_ADV + adv + 2
        k += 1
        fh = heights[fr, fc]
        out[k] = QF_FROMH + (fh if fh <= 3 else 3) - 1
        k += 1
        tv = thr[fr * 9 + fc]
        if tv > 0:
            out[k] = QF_THR + (0 if tv < 350.0 else (1 if tv < 550.0 else 2))
            k += 1
    out[k] = QF_COL + abs(tc - 4)
    k += 1
    if er >= 0:
        dd = max(abs(tr - er), abs(tc - ec))
        if dd < 1:
            dd = 1
        out[k] = (QF_KD_D if drop else QF_KD_B) + (dd if dd <= 5 else 5) - 1
        k += 1
    if osr >= 0:
        od = max(abs(tr - osr), abs(tc - osc))
        out[k] = QF_OD + (0 if od <= 1 else (1 if od == 2 else 2))
        k += 1
    ea = en_adj[tr * 9 + tc]
    out[k] = QF_ENADJ + (ea if ea <= 2 else 2)
    k += 1
    oa = own_adj[tr * 9 + tc]
    if (not drop) and max(abs(tr - fr), abs(tc - fc)) <= 1:
        oa -= 1   # 動かす駒自身は数えない
    if oa < 0:
        oa = 0
    out[k] = QF_OWNADJ + (oa if oa <= 2 else 2)
    k += 1
    ha = h2 + 1
    out[k] = QF_HAFT + (ha if ha <= 3 else 3) - 1
    k += 1
    hb = 0 if hand_n == 0 else (1 if hand_n <= 3 else (2 if hand_n <= 8 else 3))
    out[k] = (QF_HAND_D if drop else QF_HAND_B) + hb
    k += 1
    if att[1 - side, tr, tc] > 0:
        v = ORDER_PV[t]
        out[k] = (QF_DATT_D if drop else QF_DATT_B) + (0 if v < 350.0 else (1 if v < 550.0 else 2))
        k += 1
    return k


@njit(cache=True, nogil=True)
def _lord_table(heights, side, er, ec, osr, osc, hand_n, W, adjb, tbl):
    """_qfeat の点数のうち移動先のマスだけで決まる部分を、マスごとに足しておく。
    tbl[0] = 動かす手（動かす駒が移動先の隣にいない）、tbl[1] = 同（隣にいる）、tbl[2] = 新。"""
    O = W_ORD_BASE
    hb = 0 if hand_n == 0 else (1 if hand_n <= 3 else (2 if hand_n <= 8 else 3))
    cb = W[O + QF_HAND_B + hb]
    cd = W[O + QF_HAND_D + hb]
    for r in range(9):
        rel = (8 - r) if side == 0 else r
        for c in range(9):
            sq = r * 9 + c
            base = W[O + QF_COL + abs(c - 4)]
            ea = adjb[1, sq]
            base += W[O + QF_ENADJ + (ea if ea <= 2 else 2)]
            if osr >= 0:
                od = max(abs(r - osr), abs(c - osc))
                base += W[O + QF_OD + (0 if od <= 1 else (1 if od == 2 else 2))]
            ha = heights[r, c] + 1
            base += W[O + QF_HAFT + (ha if ha <= 3 else 3) - 1]
            tb = base + cb + W[O + QF_ROW_B + rel]
            td = base + cd + W[O + QF_ROW_D + rel]
            if er >= 0:
                dd = max(abs(r - er), abs(c - ec))
                if dd < 1:
                    dd = 1
                kb = (dd if dd <= 5 else 5) - 1
                tb += W[O + QF_KD_B + kb]
                td += W[O + QF_KD_D + kb]
            oa = adjb[0, sq]
            oa1 = oa - 1 if oa > 0 else 0
            tbl[0, sq] = tb + W[O + QF_OWNADJ + (oa if oa <= 2 else 2)]
            tbl[1, sq] = tb + W[O + QF_OWNADJ + (oa1 if oa1 <= 2 else 2)]
            tbl[2, sq] = td + W[O + QF_OWNADJ + (oa if oa <= 2 else 2)]


@njit(cache=True, nogil=True, inline="always")   # 1 局面で 100 回以上呼ばれるので、呼び出しの手間を省く
def _lord_score(board, heights, side, m, thr, W, tbl, att):
    """取らない手 m の学習した点数（_qfeat の特徴の重みの和と同じ値。_lord_table を先に呼ぶ）。"""
    O = W_ORD_BASE
    kind = (m >> 24) & 0xF
    tr = (m >> 12) & 0xF
    tc = (m >> 8) & 0xF
    sq = tr * 9 + tc
    h2 = heights[tr, tc]
    if kind == KIND_ARATA:
        sd = tbl[2, sq] + W[O + QF_KIND + (3 if h2 == 0 else 4)] + W[O + QF_TYPE_D + (m & 0xFF)]
        if att[1 - side, tr, tc] > 0:
            v = ORDER_PV[m & 0xFF]
            sd += W[O + QF_DATT_D + (0 if v < 350.0 else (1 if v < 550.0 else 2))]
        return sd
    fr = (m >> 20) & 0xF
    fc = (m >> 16) & 0xF
    fh = heights[fr, fc]
    t = ptype(board[fr, fc, fh - 1])
    if kind == KIND_AUTO:
        kf = 0 if h2 == 0 else 1
    elif kind == KIND_TSUKE_ENEMY:
        kf = 2
    else:
        kf = 5
    adj = max(abs(tr - fr), abs(tc - fc)) <= 1
    s = tbl[1 if adj else 0, sq] + W[O + QF_KIND + kf] + W[O + QF_TYPE_B + t]
    rel_to = (8 - tr) if side == 0 else tr
    rel_fr = (8 - fr) if side == 0 else fr
    adv = rel_to - rel_fr
    if adv < -2:
        adv = -2
    elif adv > 3:
        adv = 3
    s += W[O + QF_ADV + adv + 2] + W[O + QF_FROMH + (fh if fh <= 3 else 3) - 1]
    tv = thr[fr * 9 + fc]
    if tv > 0:
        s += W[O + QF_THR + (0 if tv < 350.0 else (1 if tv < 550.0 else 2))]
    if att[1 - side, tr, tc] > 0:
        v = ORDER_PV[t]
        s += W[O + QF_DATT_B + (0 if v < 350.0 else (1 if v < 550.0 else 2))]
    return s


@njit(cache=True, nogil=True)
def _gives_check(bp, hp, side, m, er, ec, ms, sct, vr, vc, ve):
    """取らない手 m（新・移動・敵へのツケ）を指したあと、動かした駒が相手の帥のマス (er, ec) に利くか。
    盤をその場で一時的に書き換えて調べ、元に戻す（空き王手＝ほかの駒の利きが通る場合は見ない）。"""
    kind = (m >> 24) & 0xF
    fr = (m >> 20) & 0xF
    fc = (m >> 16) & 0xF
    tr = (m >> 12) & 0xF
    tc = (m >> 8) & 0xF
    if kind == KIND_ARATA:
        code = (m & 0xFF) * 2 + side + 1
    else:
        code = bp[fr, fc, hp[fr, fc] - 1]
        hp[fr, fc] -= 1
    hd = hp[tr, tc]
    old = bp[tr, tc, hd]
    bp[tr, tc, hd] = code
    hp[tr, tc] = hd + 1
    k = valid_moves(bp, hp, tr, tc, ms, sct, vr, vc, ve)
    res = False
    for i in range(k):
        if vr[i] == er and vc[i] == ec:
            res = True
            break
    bp[tr, tc, hd] = old
    hp[tr, tc] = hd
    if kind != KIND_ARATA:
        hp[fr, fc] += 1
    return res


@njit(cache=True, nogil=True)
def _evasion_mask(board, heights, side, er, ec, ms, sct, vr, vc, ve, mask):
    """side の帥 (er, ec) に利いている相手の駒のマスと、そこから帥までの通り道のマスを mask に 1 で書き、利いている駒の数を返す。

    王手が外れるのは (1) 帥を動かす (2) 王手をかけている駒のマスへ指す（取る・上に重ねる・謀の寝返り）
    (3) その駒から帥までの通り道のマスへ指す（打つ・動かす）のどれかのときだけ
    （駒が元のマスから離れても、通り道が空くか高さが下がるだけなので王手は外れない）。"""
    for k in range(81):
        mask[k] = 0
    natt = 0
    for r in range(9):
        for c in range(9):
            h = heights[r, c]
            if h == 0:
                continue
            code = board[r, c, h - 1]
            if powner(code) == side:
                continue
            k = valid_moves(board, heights, r, c, ms, sct, vr, vc, ve)
            hit = False
            for i in range(k):
                if vr[i] == er and vc[i] == ec:
                    hit = True
                    break
            if not hit:
                continue
            natt += 1
            mask[r * 9 + c] = 1
            t = ptype(code)
            player = powner(code)
            sk = SLIDE_KIND[t]
            if sk != 0:
                for d in range(4):
                    dr = SLIDE_DIRS[sk, d, 0]
                    dc = SLIDE_DIRS[sk, d, 1]
                    r2 = r + dr
                    c2 = c + dc
                    steps = 0
                    while 0 <= r2 < 9 and 0 <= c2 < 9:
                        if r2 == er and c2 == ec:
                            rr = r + dr
                            cc = c + dc
                            for _ in range(steps):
                                mask[rr * 9 + cc] = 1
                                rr += dr
                                cc += dc
                            break
                        if heights[r2, c2] > 0:
                            break
                        steps += 1
                        r2 += dr
                        c2 += dc
            hh = h if h <= 3 else 3
            for k2 in range(OFF_N[t, hh, player]):
                if r + OFF_DR[t, hh, player, k2] == er and c + OFF_DC[t, hh, player, k2] == ec:
                    for j in range(OFF_PLEN[t, hh, player, k2]):
                        pr = r + OFF_PATH[t, hh, player, k2, j, 0]
                        pc = c + OFF_PATH[t, hh, player, k2, j, 1]
                        if 0 <= pr < 9 and 0 <= pc < 9:
                            mask[pr * 9 + pc] = 1
    return natt


@njit(cache=True, nogil=True)
def _order(B, H, ply, n, depth, killers, hist, moves, out, kingord, side, escape, thr, lord, W, hand_n, adjb, tbl, att):
    """手の並べ替え: 取る > キラー > 謀 > 敵へのツケ > 履歴 > 新 > その他（安定ソート）。

    kingord=1: 相手の帥の隣（距離 1）に行く取らない手を、新・謀・履歴より先に読む（距離 2 は新より先）。
    上位の候補手だけを読むので、これがないと帥を狙う手（王手）が候補から漏れやすい。
    escape=1: 相手に取られる位置にある自駒（thr[r*9+c] = その駒の価値）を動かす取らない手を、
    履歴より先に読む（価値の高い駒ほど先）。取られそうな駒を逃がす手が上位の候補から漏れないようにする。
    lord=1: 取らない手（新を含む）を、自己対戦の指し手から学習した点数（W[W_ORD_BASE:] と _qfeat）＋履歴で並べる。
    キラー手は新にも使う。hand_n は手番側の手駒の数。adjb (2, 81) と tbl (3, 81) は作業用の配列。
    att (2, 9, 9): 相手側の駒が動けるマスの数（P[18]=1 のときだけ数える。0 なら「取られうるマス」の特徴は使わない）。
    """
    keys = np.empty(n, np.float64)
    bp = B[ply]   # ループの中で毎回切り出すと遅い
    hp = H[ply]
    er = -1
    ec = -1
    osr = -1
    osc = -1
    if kingord == 1 or lord == 1:
        for r in range(9):
            for c in range(9):
                hh = hp[r, c]
                if hh > 0:
                    cd_ = bp[r, c, hh - 1]          # 帥の上には駒が乗らないので最上段だけ見ればよい
                    if ptype(cd_) == T_SUI:
                        if powner(cd_) != side:
                            er = r
                            ec = c
                        else:
                            osr = r
                            osc = c
    if lord == 1:
        _adj_counts(bp, hp, side, adjb[0], adjb[1])
        _lord_table(hp, side, er, ec, osr, osc, hand_n, W, adjb, tbl)
    for i in range(n):
        m = moves[i]
        kind = (m >> 24) & 0xF
        if kind == KIND_CAPTURE:
            fr = (m >> 20) & 0xF; fc = (m >> 16) & 0xF; tr = (m >> 12) & 0xF; tc = (m >> 8) & 0xF
            victim = ORDER_PV[ptype(bp[tr, tc, hp[tr, tc] - 1])]
            attacker = ORDER_PV[ptype(bp[fr, fc, hp[fr, fc] - 1])]
            pri = 20000.0 + victim * 10 - attacker
        elif lord == 1:
            if depth < killers.shape[0] and m == killers[depth, 0]:
                pri = 10000.0
            elif depth < killers.shape[0] and m == killers[depth, 1]:
                pri = 9000.0
            else:
                pri = 1000.0 + 250.0 * _lord_score(bp, hp, side, m, thr, W, tbl, att)
                if kind == KIND_AUTO:
                    pri += 0.25 * hist[(m >> 20) & 0xF, (m >> 16) & 0xF, (m >> 12) & 0xF, (m >> 8) & 0xF]
                if pri < 0.0:
                    pri = 0.0
                elif pri > 3900.0:
                    pri = 3900.0
        elif kind == KIND_AUTO or kind == KIND_TSUKE_ENEMY:
            if depth < killers.shape[0] and m == killers[depth, 0]:
                pri = 10000.0
            elif depth < killers.shape[0] and m == killers[depth, 1]:
                pri = 9000.0
            elif kind == KIND_TSUKE_ENEMY:
                pri = 1000.0
            else:
                pri = float(hist[(m >> 20) & 0xF, (m >> 16) & 0xF, (m >> 12) & 0xF, (m >> 8) & 0xF])
        elif kind == KIND_BOUSHOU:
            pri = 1500.0
        else:
            pri = 500.0
        if kingord == 1 and er >= 0 and kind != KIND_CAPTURE:
            tr = (m >> 12) & 0xF
            tc = (m >> 8) & 0xF
            dd = max(abs(tr - er), abs(tc - ec))
            if dd <= 1:
                pri = max(pri, 4000.0)
            elif dd == 2:
                pri = max(pri, 700.0)
        if escape == 1 and (kind == KIND_AUTO or kind == KIND_TSUKE_ENEMY):
            tv = thr[((m >> 20) & 0xF) * 9 + ((m >> 16) & 0xF)]
            if tv > 0:
                pri = max(pri, 3000.0 + min(tv, 900.0))
        keys[i] = -pri
    order = np.argsort(keys, kind="mergesort")
    for i in range(n):
        out[i] = moves[order[i]]


@njit(cache=True, nogil=True)
def sui_attacked(board, heights, hands, side, max_stack, sui_can_tsuke, buf):
    """side の帥が相手に取られる位置にあるか（帥の上には駒が乗らないので、常にスタックの最上段）。"""
    n = gen_moves(board, heights, hands, 1 - side, max_stack, sui_can_tsuke, buf, 1)
    for i in range(n):
        tr = (buf[i] >> 12) & 0xF
        tc = (buf[i] >> 8) & 0xF
        if ptype(board[tr, tc, heights[tr, tc] - 1]) == T_SUI:
            return True
    return False


@njit(cache=True, nogil=True)
def _threats(board, heights, hands, side, max_stack, sui_can_tsuke, buf, thr):
    """相手の取る手を 1 回だけ生成し、取られる位置にある side の駒の価値を thr[r*9+c] に書く。
    side の帥が取られる位置にある（王手）なら True（sui_attacked と同じ判定）。"""
    for k in range(81):
        thr[k] = 0.0
    n = gen_moves(board, heights, hands, 1 - side, max_stack, sui_can_tsuke, buf, 1)
    check = False
    for i in range(n):
        tr = (buf[i] >> 12) & 0xF
        tc = (buf[i] >> 8) & 0xF
        t = ptype(board[tr, tc, heights[tr, tc] - 1])
        if t == T_SUI:
            check = True
        v = ORDER_PV[t]
        if v > thr[tr * 9 + tc]:
            thr[tr * 9 + tc] = v
    return check


@njit(cache=True, nogil=True)
def pvs(B, H, HD, SIDE, root_ply, ai, depth, alpha, beta, null_ok, OVER, P, W, PV, HB, HR,
        tt_k, tt_i, tt_s, killers, hist, ev_key, ev_val, path, hist_keys, hist_cnt,
        stats, deadline, mbuf, max_moves):
    n_ply = B.shape[0]
    f_depth = np.zeros(n_ply, np.int64)
    f_alpha = np.zeros(n_ply, np.float64)
    f_beta = np.zeros(n_ply, np.float64)
    f_null = np.zeros(n_ply, np.bool_)
    f_stage = np.zeros(n_ply, np.int64)
    f_i = np.zeros(n_ply, np.int64)
    f_n = np.zeros(n_ply, np.int64)
    f_ntot = np.zeros(n_ply, np.int64)
    f_red = np.zeros(n_ply, np.int64)
    f_best = np.zeros(n_ply, np.float64)
    f_bmove = np.zeros(n_ply, np.int64)
    f_oalpha = np.zeros(n_ply, np.float64)
    f_obeta = np.zeros(n_ply, np.float64)
    f_ttmove = np.zeros(n_ply, np.int64)
    f_idx = np.zeros(n_ply, np.int64)
    f_key = np.zeros(n_ply, np.uint64)
    f_check = np.zeros(n_ply, np.bool_)
    obuf = np.zeros((n_ply, mbuf.shape[1]), np.int64)
    esc = 1 if (P.shape[0] > 11 and P[11] == 1) else 0
    lord = 1 if (P.shape[0] > 13 and P[13] == 1) else 0
    threat = 1 if (P.shape[0] > 14 and P[14] == 1) else 0
    tt_std = P[15] if P.shape[0] > 15 else 0
    rfp = P[16] if P.shape[0] > 16 else 0
    fut = P[17] if P.shape[0] > 17 else 0
    latt = 1 if (P.shape[0] > 18 and P[18] == 1 and lord == 1) else 0
    lord_min = P[19] if P.shape[0] > 19 else 0   # lord=1 でも、残り深さがこれ未満の局面では学習した並べ替えを使わない
    # P[20]>0: 窓の幅が 1 より大きい局面（PV ノード。ルートの各候補手への相手の応手もここに入る）では、
    # 候補手の上限を少なくともこの数にする（最善手の読み筋で受けや反撃を読み落とさないため）
    pvcap = P[20] if P.shape[0] > 20 else 0
    # P[21]=2: 王手の局面では、受けになり得ない手（帥を動かさず、王手をかけている駒のマスにもその通り道にも指さない手）を読まない
    evf = P[21] if P.shape[0] > 21 else 0
    # P[22]>0: 残り深さがこれ以上の局面では、候補手の上限で切られる手のうち王手になる取らない手を 8 手まで追加して読む
    # （上限より後ろにある相手の決め手の王手を読み落とさないため。追加した手は LMR で浅くしない）
    chkx = P[22] if P.shape[0] > 22 else 0
    f_ncap = np.zeros(n_ply, np.int64)   # 上限で切ったときの候補手の数（これより後ろは追加した王手の手）
    # P[23]=k: ルートの手への相手の応手の局面で、候補手の上限より後ろの手を k 手追加する（P[24] 段浅く読み、良ければ読み直す）
    rcapx = P[23] if P.shape[0] > 23 else 0
    rcapr = P[24] if P.shape[0] > 24 else 2
    # P[25]>0: Razoring の幅（零窓の局面で残り深さ 2 以下、静的評価に「P[25]×残り深さ」を足しても窓に届かなければ、
    # 静止探索で確かめ、それでも届かなければ読まずに打ち切る。0 なら使わない）
    razor = P[25] if P.shape[0] > 25 else 0
    # P[26]>0: 残り深さが P[26] を超える局面では、候補手の上限を「(残り深さ − P[26]) × P[27]」手増やす（根元に近い局面ほど広く読む。0 なら使わない）
    dcapd = P[26] if P.shape[0] > 26 else 0
    dcaps = P[27] if P.shape[0] > 27 else 2
    f_nx = np.zeros(n_ply, np.int64)   # 追加した手の始まり（これより後ろの手を浅く読む）
    emask = np.zeros(81, np.int64)
    evr = np.empty(64, np.int64)
    evc = np.empty(64, np.int64)
    eve = np.empty(64, np.int64)
    attb = np.zeros((2, 9, 9), np.int64)   # latt=1: 相手の駒が動けるマスの数（並べ替え用）
    f_se = np.zeros(n_ply, np.float64)   # fut>0: 残り深さ 1 の局面の静的評価
    adjb = np.zeros((2, 81), np.int64)   # lord=1: _order の作業用
    tblb = np.zeros((3, 81), np.float64)
    tbuf = np.zeros((n_ply, 81), np.float64)   # esc=1: 各局面で相手に取られる位置にある自駒の価値

    ply = root_ply
    f_depth[ply] = depth
    f_alpha[ply] = alpha
    f_beta[ply] = beta
    f_null[ply] = null_ok
    f_stage[ply] = ST_ENTER
    ret = 0.0
    returning = False   # True: この反復で ret を親へ返す

    while True:
        if returning:
            returning = False
            if ply == root_ply:
                return ret
            ply -= 1
            if stats[1] == 1:
                return 0.0
        st = f_stage[ply]
        d = f_depth[ply]
        side = SIDE[ply]
        maximizing = side == ai

        if st == ST_ENTER:
            if _tick(stats, deadline):
                return 0.0
            key = compute_hash(B[ply], H[ply], HD[ply], side)
            # 千日手回避: 実対局の出現回数 + 探索経路上の出現回数が 3 以上なら引き分け扱い
            gi = np.searchsorted(hist_keys, key)
            gc = hist_cnt[gi] if gi < hist_keys.shape[0] and hist_keys[gi] == key else 0
            pc = 0
            for k in range(1, ply):
                if path[k] == key:
                    pc += 1
            if gc + pc >= 3:
                ret = 0.0
                returning = True
                continue
            path[ply] = key
            # P[8]=1: 手番側の帥が取られる位置にある（王手）局面では、受けを読み落とさないよう
            # Null Move・候補手の上限・LMR を使わない（存在しない「勝ち確定」を読む原因だった）
            f_check[ply] = False
            if (esc == 1 or lord == 1) and d >= 1 and ply + 1 < n_ply:
                # P[11]=1: 王手の判定と同じ「相手の取る手」の生成で、取られそうな自駒も調べる
                chk = _threats(B[ply], H[ply], HD[ply], side, P[0], P[1], mbuf[ply + 1], tbuf[ply])
                f_check[ply] = chk and P[8] == 1
            elif P[8] == 1 and d >= 1 and ply + 1 < n_ply:
                f_check[ply] = sui_attacked(B[ply], H[ply], HD[ply], side, P[0], P[1], mbuf[ply + 1])
            # P[6]=1: 手番側の帥が取られる位置にあるときは 1 手深く読む（王手延長）
            if P[6] == 1 and d >= 1 and ply - root_ply < 16 and ply + 1 < n_ply and \
                    sui_attacked(B[ply], H[ply], HD[ply], side, P[0], P[1], mbuf[ply + 1]):
                d += 1
                f_depth[ply] = d
            idx = np.int64(key & np.uint64(TT_SIZE - 1))
            f_key[ply] = key
            f_idx[ply] = idx
            f_ttmove[ply] = -1
            a = f_alpha[ply]
            bt = f_beta[ply]
            if tt_k[idx] == key and tt_i[idx, 0] >= 0:
                f_ttmove[ply] = tt_i[idx, 2]
                if tt_i[idx, 0] >= d:
                    sc = tt_s[idx]
                    fl = tt_i[idx, 1]
                    if fl == TT_EXACT:
                        ret = sc
                        returning = True
                        continue
                    if (tt_std >= 1 and tt_std <= 2) or (tt_std == 3 and abs(sc) >= LOSS_SCORE):
                        # P[15]=1,2（3 は勝ち負けが確定した値のときだけ）: 保存した値が窓の外にあるときだけ打ち切る（窓は狭めない）。
                        # 窓を狭めると、狭めた窓で得た「下限・上限」を親が正確な値として扱い、
                        # 存在しない「勝ち確定」を読む原因になっていた
                        if (fl == TT_LOWER and sc >= bt) or (fl == TT_UPPER and sc <= a):
                            ret = sc
                            returning = True
                            continue
                    else:
                        if fl == TT_LOWER:
                            a = max(a, sc)
                        elif fl == TT_UPPER:
                            bt = min(bt, sc)
                        if a >= bt:
                            ret = sc
                            returning = True
                            continue
            f_alpha[ply] = a
            f_beta[ply] = bt
            if OVER[ply] != 0:
                ret = (100000.0 + d) if OVER[ply] - 1 == ai else (-100000.0 - d)
                returning = True
                continue
            if d == 0:
                ret = quiescence(B, H, HD, SIDE, ply, ai, a, bt, P[2], OVER, P, W, PV, HB, HR,
                                 ev_key, ev_val, stats, deadline, mbuf)
                returning = True
                continue
            # P[16]>0: 残り深さ 3 以下で、静的評価が窓から「P[16]×残り深さ」以上外れていれば読まずに打ち切る
            # （Reverse Futility Pruning。王手の局面と、勝ち負けが確定した値の窓では使わない）
            if rfp > 0 and d <= 3 and not f_check[ply]:
                se = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
                if maximizing and bt < LOSS_SCORE and se - rfp * d >= bt:
                    ret = bt
                    returning = True
                    continue
                if (not maximizing) and a > -LOSS_SCORE and se + rfp * d <= a:
                    ret = a
                    returning = True
                    continue
            # P[25]>0: Razoring（王手の局面と、勝ち負けが確定した値の窓では使わない）
            if razor > 0 and d <= 2 and not f_check[ply] and bt - a <= 1.5 and a > -LOSS_SCORE and bt < LOSS_SCORE:
                se = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
                if maximizing and se + razor * d <= a:
                    v = quiescence(B, H, HD, SIDE, ply, ai, a, bt, P[2], OVER, P, W, PV, HB, HR,
                                   ev_key, ev_val, stats, deadline, mbuf)
                    if v <= a:
                        ret = a
                        returning = True
                        continue
                if (not maximizing) and se - razor * d >= bt:
                    v = quiescence(B, H, HD, SIDE, ply, ai, a, bt, P[2], OVER, P, W, PV, HB, HR,
                                   ev_key, ev_val, stats, deadline, mbuf)
                    if v >= bt:
                        ret = bt
                        returning = True
                        continue
            # Null Move（P[3]=1 なら AI 側だけでなく相手側の手番でも行う）
            if f_null[ply] and d >= 3 and (maximizing or P[3] == 1) and not f_check[ply]:
                se = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
                if (maximizing and se >= bt) or ((not maximizing) and se <= a):
                    B[ply + 1][:] = B[ply]
                    H[ply + 1][:] = H[ply]
                    HD[ply + 1][:] = HD[ply]
                    SIDE[ply + 1] = 1 - side
                    OVER[ply + 1] = 0
                    f_stage[ply] = ST_AFTER_NULL
                    ply += 1
                    # P[5]=1: 残り深さが 6 以上なら Null Move をさらに 1 段浅く読む
                    f_depth[ply] = d - 4 if (P[5] == 1 and d >= 6) else d - 3
                    if maximizing:
                        f_alpha[ply] = bt - 1
                        f_beta[ply] = bt
                    else:
                        f_alpha[ply] = a
                        f_beta[ply] = a + 1
                    f_null[ply] = False
                    f_stage[ply] = ST_ENTER
                    continue
            f_stage[ply] = ST_GEN
            continue

        if st == ST_AFTER_NULL:
            if maximizing and ret >= f_beta[ply]:
                ret = f_beta[ply]
                returning = True
                continue
            if (not maximizing) and ret <= f_alpha[ply]:
                ret = f_alpha[ply]
                returning = True
                continue
            # P[14]=1: パスすると帥を取られる（王手ではない脅し＝詰めろがある）なら、
            # 王手の局面と同じく候補手の上限と LMR を外して受けを全部読む
            if threat == 1 and ((maximizing and ret <= -LOSS_SCORE) or ((not maximizing) and ret >= LOSS_SCORE)):
                f_check[ply] = True
            f_stage[ply] = ST_GEN
            continue

        if st == ST_GEN:
            n = gen_moves(B[ply], H[ply], HD[ply], side, P[0], P[1], mbuf[ply], 0)
            if n == 0:
                ret = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
                returning = True
                continue
            hn = 0
            if lord == 1:
                for t_ in range(HD.shape[2]):
                    hn += HD[ply][side, t_]
            lord_here = 1 if (lord == 1 and d >= lord_min) else 0
            if latt == 1 and lord_here == 1:
                attb[:] = 0
                _count_attacks(B[ply], H[ply], P[0], P[1], attb, 1 - side)
            _order(B, H, ply, n, d, killers, hist, mbuf[ply], obuf[ply], P[9], side, esc, tbuf[ply], lord_here, W, hn, adjb, tblb, attb)
            tm = f_ttmove[ply]
            if tm >= 0:
                for i in range(n):
                    if obuf[ply, i] == tm:
                        for j in range(i, 0, -1):
                            obuf[ply, j] = obuf[ply, j - 1]
                        obuf[ply, 0] = tm
                        break
            cap = max_moves
            if pvcap > cap and f_beta[ply] - f_alpha[ply] > 1.5:
                cap = pvcap
            if dcapd > 0 and d > dcapd:
                cap += (d - dcapd) * dcaps
            f_n[ply] = n if (n <= cap or f_check[ply]) else cap
            f_ntot[ply] = n
            f_ncap[ply] = f_n[ply]
            if chkx > 0 and d >= chkx and f_n[ply] < n:
                er_, ec_ = _find_sui(B[ply], H[ply], 1 - side)
                if er_ >= 0:
                    bp_ = B[ply]
                    hp_ = H[ply]
                    k_ = f_n[ply]
                    for i_ in range(f_n[ply], n):
                        m_ = obuf[ply, i_]
                        kd_ = (m_ >> 24) & 0xF
                        if kd_ != KIND_AUTO and kd_ != KIND_TSUKE_ENEMY and kd_ != KIND_ARATA:
                            continue
                        tr_ = (m_ >> 12) & 0xF
                        tc_ = (m_ >> 8) & 0xF
                        if kd_ == KIND_ARATA:
                            mt_ = m_ & 0xFF
                        else:
                            mt_ = ptype(bp_[(m_ >> 20) & 0xF, (m_ >> 16) & 0xF, hp_[(m_ >> 20) & 0xF, (m_ >> 16) & 0xF] - 1])
                        dr_ = abs(tr_ - er_)
                        dc_ = abs(tc_ - ec_)
                        near_ = max(dr_, dc_) <= 2
                        if not near_ and SLIDE_KIND[mt_] != 0:
                            near_ = dr_ == 0 or dc_ == 0 or dr_ == dc_
                        if near_ and _gives_check(bp_, hp_, side, m_, er_, ec_, P[0], P[1], evr, evc, eve):
                            obuf[ply, i_] = obuf[ply, k_]
                            obuf[ply, k_] = m_
                            k_ += 1
                            if k_ - f_ncap[ply] >= 8:
                                break
                    f_n[ply] = k_
            f_nx[ply] = n + 1
            if rcapx > 0 and ply == root_ply and not f_check[ply] and d >= 2 and f_n[ply] < n:
                f_nx[ply] = f_n[ply]
                f_n[ply] = f_n[ply] + rcapx if f_n[ply] + rcapx < n else n
            if evf == 2 and f_check[ply]:
                sr_, sc_ = _find_sui(B[ply], H[ply], side)
                xr_, xc_ = _find_sui(B[ply], H[ply], 1 - side)
                if sr_ >= 0 and _evasion_mask(B[ply], H[ply], side, sr_, sc_, P[0], P[1], evr, evc, eve, emask) > 0:
                    k_ = 0
                    for i_ in range(f_n[ply]):
                        m_ = obuf[ply, i_]
                        tr_ = (m_ >> 12) & 0xF
                        tc_ = (m_ >> 8) & 0xF
                        keep_ = emask[tr_ * 9 + tc_] == 1 or (tr_ == xr_ and tc_ == xc_)
                        if not keep_ and ((m_ >> 24) & 0xF) != KIND_ARATA:
                            keep_ = ((m_ >> 20) & 0xF) == sr_ and ((m_ >> 16) & 0xF) == sc_
                        if keep_:
                            obuf[ply, k_] = m_
                            k_ += 1
                    if k_ > 0:   # 受けが 1 つもない（詰み）ときは今までどおり全部読む
                        f_n[ply] = k_
                        f_ntot[ply] = k_
            if fut > 0 and d == 1:
                f_se[ply] = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
            f_i[ply] = 0
            f_best[ply] = -INF if maximizing else INF
            f_bmove[ply] = -1
            f_oalpha[ply] = f_alpha[ply]
            f_obeta[ply] = f_beta[ply]
            f_stage[ply] = ST_NEXT
            continue

        if st == ST_NEXT:
            i = f_i[ply]
            if i >= f_n[ply]:
                # 上位の候補手がすべて負け（詰み）なら、削った残りの手も読む（受けの見落としで偽の詰みを読まないため）
                if f_n[ply] < f_ntot[ply] and ((maximizing and f_best[ply] <= -LOSS_SCORE)
                                               or ((not maximizing) and f_best[ply] >= LOSS_SCORE)):
                    f_n[ply] = f_ntot[ply]
                else:
                    f_stage[ply] = ST_FINISH
                    continue
            m = obuf[ply, i]
            # P[17]>0: 残り深さ 1 で、静的評価に P[17] を足しても窓に届かないなら、取らない手は読まない
            # （Futility Pruning。すでに負けではない手が見つかっているときだけ。受けを読み落として偽の詰みを読まないため）
            if fut > 0 and d == 1 and i >= 1 and _is_quiet(m) and not f_check[ply]:
                if (maximizing and f_best[ply] > -LOSS_SCORE and f_se[ply] + fut <= f_alpha[ply]) or \
                        ((not maximizing) and f_best[ply] < LOSS_SCORE and f_se[ply] - fut >= f_beta[ply]):
                    f_i[ply] += 1
                    continue
            over = _child(B, H, HD, SIDE, ply, m)
            OVER[ply + 1] = (side + 1) if over == 1 else 0
            red = 1 if (d >= 3 and i >= 4 and _is_quiet(m) and not f_check[ply] and (chkx == 0 or i < f_ncap[ply])) else 0
            if rcapx > 0 and i >= f_nx[ply] and not f_check[ply]:
                red = rcapr if rcapr < d - 1 else (d - 1 if d > 1 else 0)   # 応手の局面で追加した手はまず浅く読む
            if red == 1 and P[4] == 1 and d >= 5 and i >= 8:
                red = 2   # P[4]=1: 深い局面のかなり後ろの静かな手はさらに浅く読む
            f_red[ply] = red
            a = f_alpha[ply]
            bt = f_beta[ply]
            if i == 0:
                cd, ca, cb = d - 1, a, bt
                f_stage[ply] = ST_AFTER_S3
            elif maximizing:
                cd, ca, cb = d - 1 - red, a, a + 1
                f_stage[ply] = ST_AFTER_S1
            else:
                cd, ca, cb = d - 1 - red, bt - 1, bt
                f_stage[ply] = ST_AFTER_S1
            ply += 1
            f_depth[ply] = cd
            f_alpha[ply] = ca
            f_beta[ply] = cb
            f_null[ply] = True
            f_stage[ply] = ST_ENTER
            continue

        if st == ST_AFTER_S1 or st == ST_AFTER_S2:
            v = ret
            a = f_alpha[ply]
            bt = f_beta[ply]
            m = obuf[ply, f_i[ply]]
            research = False
            if st == ST_AFTER_S1 and f_red[ply] > 0 and ((maximizing and v > a) or ((not maximizing) and v < bt)):
                # LMR で浅く読んだ手が良さそうなら、本来の深さで零窓探索し直す
                cd = d - 1
                ca, cb = (a, a + 1) if maximizing else (bt - 1, bt)
                f_stage[ply] = ST_AFTER_S2
                research = True
            elif v > a and v < bt:
                # 零窓探索が窓の内側に入ったら、全窓で探索し直す
                cd, ca, cb = d - 1, a, bt
                f_stage[ply] = ST_AFTER_S3
                research = True
            if research:
                over = _child(B, H, HD, SIDE, ply, m)
                OVER[ply + 1] = (side + 1) if over == 1 else 0
                ply += 1
                f_depth[ply] = cd
                f_alpha[ply] = ca
                f_beta[ply] = cb
                f_null[ply] = True
                f_stage[ply] = ST_ENTER
                continue
            f_stage[ply] = ST_AFTER_S3   # 再探索なし: この値で更新する
            continue

        if st == ST_AFTER_S3:
            v = ret
            m = obuf[ply, f_i[ply]]
            if maximizing:
                if v > f_best[ply]:
                    f_best[ply] = v
                    f_bmove[ply] = m
                f_alpha[ply] = max(f_alpha[ply], f_best[ply])
            else:
                if v < f_best[ply]:
                    f_best[ply] = v
                    f_bmove[ply] = m
                f_beta[ply] = min(f_beta[ply], f_best[ply])
            if f_alpha[ply] >= f_beta[ply]:
                if _is_quiet(m):
                    if d < killers.shape[0] and killers[d, 0] != m:
                        killers[d, 1] = killers[d, 0]
                        killers[d, 0] = m
                    if ((m >> 24) & 0xF) == KIND_AUTO:
                        fr = (m >> 20) & 0xF; fc = (m >> 16) & 0xF; tr = (m >> 12) & 0xF; tc = (m >> 8) & 0xF
                        hist[fr, fc, tr, tc] = min(hist[fr, fc, tr, tc] + d * d, 8000)
                f_stage[ply] = ST_FINISH
                continue
            f_i[ply] += 1
            f_stage[ply] = ST_NEXT
            continue

        # ST_FINISH: 置換表に保存して親へ返す
        if f_bmove[ply] >= 0:
            best = f_best[ply]
            # P[15]=2: 相手の手番の局面でも、窓の内側の値は正確な値として保存する
            # （探索中に下げた f_beta と比べると、正確な値も「下限」として保存されていた）
            if best <= f_oalpha[ply]:
                flag = TT_UPPER
            elif best >= (f_obeta[ply] if tt_std >= 2 else f_beta[ply]):
                flag = TT_LOWER
            else:
                flag = TT_EXACT
            idx = f_idx[ply]
            tt_k[idx] = f_key[ply]
            tt_i[idx, 0] = d
            tt_i[idx, 1] = flag
            tt_i[idx, 2] = f_bmove[ply]
            tt_s[idx] = best
            ret = best
        else:
            ret = _eval_cached(B, H, HD, SIDE, ply, ai, P, W, PV, HB, HR, ev_key, ev_val)
        returning = True


@njit(cache=True, nogil=True)
def search_root(B, H, HD, SIDE, ai, depth, lo, hi, root_moves, n_root, out_scores, OVER, P, W, PV, HB, HR,
                tt_k, tt_i, tt_s, killers, hist, ev_key, ev_val, path, hist_keys, hist_cnt,
                stats, deadline, mbuf, max_moves):
    """ルートの全候補手を深さ depth で評価する（search.find_best_move の 1 反復分）。完了なら 1。

    stats[2] には読み終えたルートの手の数を書く（時間切れのとき、途中までの結果を使うため）。
    P[10]=1: 2 手目以降は零窓で読み、良さそうなときだけ窓を広げて読み直す（ルートの PVS）。
    窓の上限を超えた手が出たら、残りは読まずに返す（呼び出し側が窓を広げて読み直す）。
    """
    root_pvs = P.shape[0] > 10 and P[10] == 1
    alpha_root = lo
    for i in range(n_root):
        over = _child(B, H, HD, SIDE, 0, root_moves[i])
        OVER[1] = (SIDE[0] + 1) if over == 1 else 0
        if root_pvs and i > 0 and alpha_root > -INF and alpha_root < hi:
            sc = pvs(B, H, HD, SIDE, 1, ai, depth - 1, alpha_root, alpha_root + 1, True, OVER, P, W, PV, HB, HR,
                     tt_k, tt_i, tt_s, killers, hist, ev_key, ev_val, path, hist_keys, hist_cnt,
                     stats, deadline, mbuf, max_moves)
            if stats[1] == 1:
                return 0
            if sc > alpha_root and sc < hi:
                over = _child(B, H, HD, SIDE, 0, root_moves[i])
                OVER[1] = (SIDE[0] + 1) if over == 1 else 0
                sc = pvs(B, H, HD, SIDE, 1, ai, depth - 1, alpha_root, hi, True, OVER, P, W, PV, HB, HR,
                         tt_k, tt_i, tt_s, killers, hist, ev_key, ev_val, path, hist_keys, hist_cnt,
                         stats, deadline, mbuf, max_moves)
        else:
            sc = pvs(B, H, HD, SIDE, 1, ai, depth - 1, alpha_root, hi, True, OVER, P, W, PV, HB, HR,
                     tt_k, tt_i, tt_s, killers, hist, ev_key, ev_val, path, hist_keys, hist_cnt,
                     stats, deadline, mbuf, max_moves)
        if stats[1] == 1:
            return 0
        out_scores[i] = sc
        if stats.shape[0] > 2:
            stats[2] = i + 1
        alpha_root = max(alpha_root, sc)
        if root_pvs and sc >= hi:
            return 1
    return 1


# ── 詰み探索（王手だけで帥を取り切れるか。指す手を決めたあとの確かめに使う） ──────────────

_MREACH = np.zeros(N_TYPES, np.int64)   # 駒の種類ごとの、ジャンプ・歩みの利きの最大距離（チェビシェフ距離）
for _t in range(N_TYPES):
    for _h in range(4):
        for _p in range(2):
            for _k in range(OFF_N[_t, _h, _p]):
                _MREACH[_t] = max(_MREACH[_t], abs(int(OFF_DR[_t, _h, _p, _k])), abs(int(OFF_DC[_t, _h, _p, _k])))


@njit(cache=True, nogil=True)
def _mate_cands(b, h, hd, ply, attacker, ms, sct, mv, vr, vc, ve, emask):
    """詰み探索の 1 局面分の候補手を mv[ply] の先頭に集めて数を返す。
    ply が偶数なら攻める側（王手になり得る手）、奇数なら受ける側（王手を外し得る手）。"""
    defender = 1 - attacker
    if ply % 2 == 0:
        er, ec = _find_sui(b, h, defender)
        if er < 0:
            return 0
        n = gen_moves(b, h, hd, attacker, ms, sct, mv[ply], 0)
        k = 0
        for i in range(n):
            m = mv[ply, i]
            kind = (m >> 24) & 0xF
            cand = False
            if kind == KIND_CAPTURE or kind == KIND_BOUSHOU:
                cand = True   # 指してから王手かを調べる
            else:
                tr = (m >> 12) & 0xF
                tc = (m >> 8) & 0xF
                if kind == KIND_ARATA:
                    mt = m & 0xFF
                else:
                    mt = ptype(b[(m >> 20) & 0xF, (m >> 16) & 0xF, h[(m >> 20) & 0xF, (m >> 16) & 0xF] - 1])
                dr = abs(tr - er)
                dc = abs(tc - ec)
                near = max(dr, dc) <= _MREACH[mt]
                if not near and SLIDE_KIND[mt] != 0:
                    near = dr == 0 or dc == 0 or dr == dc
                if near and _gives_check(b, h, attacker, m, er, ec, ms, sct, vr, vc, ve):
                    cand = True
            if cand:
                mv[ply, k] = m
                k += 1
        return k
    sr, sc = _find_sui(b, h, defender)
    if sr < 0:
        return 0
    if _evasion_mask(b, h, defender, sr, sc, ms, sct, vr, vc, ve, emask) == 0:
        return 0
    xr, xc = _find_sui(b, h, attacker)
    n = gen_moves(b, h, hd, defender, ms, sct, mv[ply], 0)
    k = 0
    for i in range(n):
        m = mv[ply, i]
        tr = (m >> 12) & 0xF
        tc = (m >> 8) & 0xF
        keep = emask[tr * 9 + tc] == 1 or (tr == xr and tc == xc)
        if not keep and ((m >> 24) & 0xF) != KIND_ARATA:
            keep = ((m >> 20) & 0xF) == sr and ((m >> 16) & 0xF) == sc
        if keep:
            mv[ply, k] = m
            k += 1
    return k


@njit(cache=True, nogil=True)
def _mate(MB, MH, MHD, attacker, d0, ms, sct, mv, fn, fi, vr, vc, ve, emask, cbuf, cnt, first):
    """MB[0] の局面（attacker の手番）から、attacker が王手を続けて d0 手以内に相手の帥を取り切れるなら True。
    攻める側の手は「帥を取れる位置に利かせる手」（王手）だけを読み、受ける側は王手を外す手をすべて読む
    （受ける側の手を落とさないので、True は確かな詰み。攻める手を王手に絞るので、詰みを見落とすことはある）。
    再帰を使わず、局面ごとの候補手と次に読む手の番号（fn, fi）を持って深さ優先に読む（numba のキャッシュで再帰が使えないため）。
    cnt[0]: 読んだ局面の数、cnt[1]: 上限（超えたら False を返す）。空き王手（駒をどかして利きを通す王手）は読まない。
    詰みのとき first[0] に最初の王手を書く（その場で帥を取れる場合は -1）。"""
    defender = 1 - attacker
    first[0] = -1
    ply = 0
    mode = 0   # 0: 局面に入る、1: 次の手を読む、2: 結果を親に返す
    res = False
    while True:
        if mode == 0:
            cnt[0] += 1
            if cnt[0] > cnt[1]:
                return False
            b = MB[ply]
            h = MH[ply]
            hd = MHD[ply]
            if ply % 2 == 0:
                if sui_attacked(b, h, hd, defender, ms, sct, cbuf):
                    res = True   # 相手の帥を取れる
                    mode = 2
                    continue
                if d0 - ply < 3:
                    res = False
                    mode = 2
                    continue
            else:
                if sui_attacked(b, h, hd, attacker, ms, sct, cbuf):
                    res = False   # 受ける側が先に帥を取れる
                    mode = 2
                    continue
            fn[ply] = _mate_cands(b, h, hd, ply, attacker, ms, sct, mv, vr, vc, ve, emask)
            fi[ply] = 0
            mode = 1
            continue
        if mode == 1:
            att = ply % 2 == 0
            side = attacker if att else defender
            descended = False
            decided = False
            while fi[ply] < fn[ply]:
                m = mv[ply, fi[ply]]
                fi[ply] += 1
                MB[ply + 1] = MB[ply]
                MH[ply + 1] = MH[ply]
                MHD[ply + 1] = MHD[ply]
                if make_move(MB[ply + 1], MH[ply + 1], MHD[ply + 1], side, m) == 1:
                    res = att   # 帥を取った（入るときに調べているので、ここには来ない）
                    decided = True
                    break
                chk = sui_attacked(MB[ply + 1], MH[ply + 1], MHD[ply + 1], defender, ms, sct, cbuf)
                if att != chk:
                    continue   # 攻める側: 王手になっていない / 受ける側: 王手を外していない
                ply += 1
                mode = 0
                descended = True
                break
            if descended:
                continue
            if not decided:
                res = not att   # 攻める側: どの王手も詰まない / 受ける側: どう受けても詰む（受けがない場合も）
            mode = 2
            continue
        # mode == 2: 結果を親に返す
        if ply == 0:
            return res
        if cnt[0] > cnt[1]:
            return False
        ply -= 1
        att = ply % 2 == 0
        if ply == 0 and res:
            first[0] = mv[0, fi[0] - 1]
        if att == res:
            mode = 2   # 攻める側で詰みが見つかった / 受ける側で詰まない受けが見つかった
        else:
            mode = 1


@njit(cache=True, nogil=True)
def mate_search(MB, MH, MHD, attacker, maxd, ms, sct, mv, vr, vc, ve, emask, cbuf, cnt, first):
    """MB[0]（attacker の手番）から、王手だけで帥を取り切る手順を d = 1, 3, 5, ... maxd 手で探す。
    見つかれば手数を（first[0] に最初の手）、見つからない・上限に達したら 0 を返す。MB などは maxd + 2 段以上。"""
    fn = np.zeros(maxd + 2, np.int64)
    fi = np.zeros(maxd + 2, np.int64)
    d = 1
    while d <= maxd:
        if _mate(MB, MH, MHD, attacker, d, ms, sct, mv, fn, fi, vr, vc, ve, emask, cbuf, cnt, first):
            return d
        if cnt[0] > cnt[1]:
            return 0
        d += 2
    return 0
