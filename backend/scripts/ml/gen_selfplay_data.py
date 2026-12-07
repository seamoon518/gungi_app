"""
学習型評価（NNUE 型）用の自己対戦データを作る。

各局面について「盤・手駒・手番・レベル・その局面を読んだ評価値（手番側から見た値）・読んだ深さ・指した手」と、
対局の最終結果を npz に保存する（2 万局面ごとに 1 ファイル）。

使い方（backend/ で実行）:
    python -m scripts.ml.gen_selfplay_data OUT_PREFIX HOURS TIME_PER_MOVE SEED [MAX_DEPTH=30]
    例: python -m scripts.ml.gen_selfplay_data data/sp1 2.5 0.08 1   → data/sp1_000.npz, data/sp1_001.npz, ...
4 コアなら SEED を変えて 3〜4 本同時に動かす。1 手 0.08 秒で 1 本あたり 1 時間に約 2.5 万局面。
"""
import json
import os
import random
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from logic.game_engine import create_initial_state, apply_move, apply_arata, apply_boushou  # noqa: E402
from logic.ai import engine as eng, fast  # noqa: E402
from logic.ai.fast.tables import state_to_arrays  # noqa: E402
from logic.ai.weights import load_weights  # noqa: E402
from scripts.arena import _random_opening  # noqa: E402

LEVELS = ["nyumon", "shokyuu", "chukyuu", "joukyuu"]


def main():
    out_prefix, hours, tl, seed0 = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
    maxd = int(sys.argv[5]) if len(sys.argv) > 5 else 30   # 読む深さの上限（学び直しのデータは 5）
    os.makedirs(os.path.dirname(out_prefix) or ".", exist_ok=True)
    fast.warmup()
    w5 = load_weights("tier5")
    t_end = time.time() + hours * 3600
    keys = ("board", "hands", "side", "level", "score", "depth", "ply", "game", "nmoves", "move")
    buf = {k: [] for k in keys}
    results = {}
    shard = 0

    def flush():
        nonlocal shard, buf
        if not buf["board"]:
            return
        res = np.array([results.get(int(x), 0) for x in buf["game"]], np.int8)
        np.savez_compressed(f"{out_prefix}_{shard:03d}.npz", **{k: np.array(v) for k, v in buf.items()}, result=res)
        shard += 1
        buf = {k: [] for k in keys}

    g = 0
    while time.time() < t_end:
        gid = seed0 * 1_000_000 + g
        rng = random.Random(gid)
        random.seed(gid)
        lv = LEVELS[g % 4]
        s = create_initial_state(lv, "ai_vs_ai", None, "hard", "hard")
        while s.phase == "setup":          # 中級・上級の配置はエンジンの配置を使う
            ok, err = eng.get_ai_move_and_apply(s)
            assert ok, err
        _random_opening(s, rng.choice([2, 4, 6, 8]), rng)
        plies = 0
        while not s.game_over and plies < 220:
            side = s.current_player
            board, heights, hands, side_i = state_to_arrays(s)
            info = {}
            noise = 40 if plies < 16 else 0
            mv, sc = fast.find_best_move_fast(s, side, max_depth=maxd, time_limit=tl, noise=noise, max_moves=15,
                                              weights=w5, return_score=True, info=info)
            if mv is None:
                break
            buf["board"].append(board.astype(np.int8))
            buf["hands"].append(hands.astype(np.int8))
            buf["side"].append(side_i)
            buf["level"].append(LEVELS.index(lv))
            buf["score"].append(sc)
            buf["depth"].append(info.get("depth", 0))
            buf["ply"].append(plies)
            buf["game"].append(gid)
            buf["nmoves"].append(info.get("root_moves", 0))
            buf["move"].append(json.dumps(list(mv), ensure_ascii=False))
            fn = apply_move if mv[0] == "board" else apply_arata if mv[0] == "arata" else apply_boushou
            ok, err = fn(s, *mv[1:])
            assert ok, err
            plies += 1
            ph = s.position_history
            if ph and ph.count(ph[-1]) >= 4:
                break
        r = 0
        if s.game_over and s.winner:
            r = 1 if s.winner == "black" else -1
        results[gid] = r
        g += 1
        print(json.dumps({"g": g, "level": lv, "plies": plies, "result": r, "reason": s.end_reason}), flush=True)
        if len(buf["board"]) >= 20000:
            flush()
    flush()


if __name__ == "__main__":
    main()
