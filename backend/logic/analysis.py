"""
棋譜の形勢解析: 対局の各局面を上級AIで読み、黒の勝率・AIのすすめる手・悪手の判定を出す。

将棋の解析ソフトと同じく、どの局面も同じ条件（上級AI・1 局面 ANALYSIS_TIME 秒・ランダムなし）で読み、
手番側から見た評価値を黒から見た値に直して勝率に換算する。

- 勝率: 黒から見た評価値 v を 1 / (1 + exp(-v / WIN_SCALE)) で換算する（将棋ソフトの換算と同じ形）。
  WIN_SCALE は、AI同士の対局（序盤だけ散らし、あとはこの解析と同じ条件で指す 60 局）で
  「その評価値の局面から実際に黒が勝った割合」に合わせて決めた（黒から見て +300 点で 85%、+600 点で 97%）。
  つまり「上級AI同士で続きを指したら黒が勝つ割合」の目安
- 手番の補正はしない: AI 自身の最善手を指し続けた対局では、続く 2 局面の評価値（手番側から見た値）の和は
  中央値 21 点（兵 1 枚 = 40 点）で、手番による偏りはほとんどない。
  評価値が手ごとに上下するのは、指した手が AI の最善手より悪かった分（＝形勢の本当の変化）
- 悪手・疑問手: 指した手が AI のすすめる手と違い、指した側の勝率が BAD_DROP / DUBIOUS_DROP 以上下がった手。
  評価値ではなく勝率の下がり幅で決める（大差の局面で評価値が少し下がっても勝敗には響かないため）。
  最善手を指しても読みの揺れで勝率が下がって見えることがあり（95% は 15% 未満、99% は 32% 未満）、
  それを超える幅をしきい値にした
- 帥を取り切る手順まで読めた局面は、その側の勝率を 100% とする（mate にその側を入れる）

形勢解析は数十秒かかるので、api/analysis.py が 1 局面ずつ進めて途中の結果を画面に返す。
"""

import copy
import math
from typing import Callable, Iterator, List, Optional, Tuple

from logic import kifu as kifu_format
from logic.ai import fast as fast_engine
from logic.ai.engine import _DIFFICULTY_PARAMS
from logic.ai.search import find_best_move
from logic.ai.weights import load_weights
from logic.game_engine import create_initial_state
from logic.replay import _apply, _describe
from models.game_state import GameState
from models.piece import PieceType

# 解析の版。読みの条件や換算を変えたら上げる（画面に保存した古い解析結果を使わないようにする）
VERSION = 1

ANALYSIS_TIME = 0.5     # 1 局面あたりの思考時間（秒）
WIN_SCALE = 175.0       # 勝率の換算の幅（点）。黒から見て +175 点で黒の勝率 73%
DUBIOUS_DROP = 0.15     # 疑問手: 指した側の勝率がこれ以上下がった手
BAD_DROP = 0.30         # 悪手
MATE_SCORE = 90_000     # これ以上（以下）は帥を取り切る（取り切られる）読み（logic/ai/search.py と同じ）

_PARAMS = _DIFFICULTY_PARAMS["hard"]
_EXTRA_KEYS = ("nn", "rfp", "evf", "chkx", "rcapx", "mate", "razor", "dcapd")

Search = Callable[[GameState], Tuple[Optional[tuple], float]]


def engine_ready() -> bool:
    """解析に使う高速エンジンが使えるか（サーバー起動直後のコンパイル中は使えない）"""
    return fast_engine.ready()


def search_position(state: GameState) -> Tuple[Optional[tuple], float]:
    """局面を上級AIで読み、(すすめる手, 手番側から見た評価値) を返す。合法手がなければ (None, 0)"""
    info: dict = {}
    weights = load_weights(_PARAMS["weights"])
    kwargs = dict(max_depth=_PARAMS["max_depth"], time_limit=ANALYSIS_TIME, noise=0,
                  max_moves=_PARAMS["max_moves"], weights=weights, info=info)
    if fast_engine.ready():
        move = fast_engine.find_best_move_fast(
            state, state.current_player, **kwargs, **{k: _PARAMS[k] for k in _EXTRA_KEYS if k in _PARAMS})
    else:
        move = find_best_move(state, state.current_player, **kwargs)
    return move, float(info.get("score", 0.0))


def move_to_token(move: tuple) -> str:
    """AI の手（logic/ai/search.py の形）を棋譜の 1 手（logic/kifu.py の形）にする"""
    kind = move[0]
    if kind == "board":
        _, fr, fc, tr, tc, action = move
        return kifu_format.move_token(fr, fc, tr, tc, action)
    if kind == "arata":
        _, piece, tr, tc = move
        return kifu_format.arata_token(PieceType(piece), tr, tc)
    _, fr, fc, tr, tc, idx = move
    return kifu_format.boushou_token(fr, fc, tr, tc, idx)


def win_rate(score: float, side: str) -> float:
    """手番 side から見た評価値 score を、黒の勝率（0〜1）にする"""
    if abs(score) >= MATE_SCORE:
        mover_wins = score > 0
        return 1.0 if mover_wins == (side == "black") else 0.0
    v = score if side == "black" else -score
    return 1.0 / (1.0 + math.exp(-v / WIN_SCALE))


def judge(black_before: float, black_after: float, mover: str, played: str, best: Optional[str]) -> Tuple[Optional[str], float]:
    """指した手の判定。("bad" | "dubious" | None, 指した側の勝率の下がり幅)"""
    drop = black_before - black_after
    if mover != "black":
        drop = -drop
    if best is None or played == best:
        return None, drop
    if drop >= BAD_DROP:
        return "bad", drop
    if drop >= DUBIOUS_DROP:
        return "dubious", drop
    return None, drop


def _initial_state(kifu: kifu_format.Kifu) -> GameState:
    ai_black = kifu.black if kifu.black != kifu_format.HUMAN else None
    ai_white = kifu.white if kifu.white != kifu_format.HUMAN else None
    vs_ai = kifu.mode == "ai_vs_ai"
    return create_initial_state(
        kifu.level, kifu.mode,
        ai_difficulty=(ai_black or ai_white) if kifu.mode == "ai" else None,
        ai_difficulty_black=ai_black if vs_ai else None,
        ai_difficulty_white=ai_white if vs_ai else None,
        human_player=kifu.human_player,
        think_factor=kifu.think_factor,
    )


def frame_count(kifu: kifu_format.Kifu) -> int:
    """解析結果の数（棋譜の再生の局面の数と同じ。0 = 開始局面）"""
    return len(kifu.moves) + 1


def analyze(kifu: kifu_format.Kifu, search: Search = search_position) -> Iterator[dict]:
    """棋譜の局面を最初から順に解析し、局面ごとに結果を返す（再生の局面と同じ順・同じ数）。

    結果: {
      "i":          局面の番号（0 = 開始局面。i 番目の局面は棋譜の i 手目を指した後）,
      "wr":         黒の勝率（0〜1）。初期配置の途中の局面は None,
      "best":       この局面で AI がすすめる手（棋譜の 1 手の形）。終局・初期配置の途中は None,
      "best_label": すすめる手の説明（例: 黒 大 5-7→5-5）,
      "mate":       帥を取り切る読みが見えている側（"black" / "white"）か None,
      "judge":      この局面に来た手（i 手目）の判定 "bad"（悪手）/ "dubious"（疑問手）/ None,
      "drop":       この局面に来た手で、指した側の勝率が下がった幅（上がったら負。判定できない手は None）,
    }
    """
    state = _initial_state(kifu)
    prev: Optional[dict] = None          # 1 つ前の局面の結果（手の判定に使う）
    prev_side: Optional[str] = None
    for i in range(frame_count(kifu)):
        if i > 0:
            ok, error = _apply(state, kifu.moves[i - 1])
            if not ok:
                raise ValueError(f"棋譜の {i} 手目を再生できません（{error}）。")
            state.state_snapshots.clear()

        last = i == len(kifu.moves)
        res = {"i": i, "wr": None, "best": None, "best_label": None, "mate": None, "judge": None, "drop": None}
        over = state.game_over or (last and kifu.finished)
        if over:
            winner = state.winner if state.game_over else kifu.winner
            res["wr"] = 1.0 if winner == "black" else 0.0 if winner == "white" else 0.5
        elif state.phase == "play":
            move, score = search(copy.deepcopy(state))
            if move is None:
                # 合法手がない（この局面で負け）
                res["wr"] = 0.0 if state.current_player == "black" else 1.0
            else:
                res["wr"] = win_rate(score, state.current_player)
                res["best"] = move_to_token(move)
                res["best_label"], _ = _describe(state, res["best"])
                if abs(score) >= MATE_SCORE:
                    other = "white" if state.current_player == "black" else "black"
                    res["mate"] = state.current_player if score > 0 else other

        if prev is not None and prev["wr"] is not None and res["wr"] is not None and prev_side is not None:
            res["judge"], drop = judge(prev["wr"], res["wr"], prev_side, kifu.moves[i - 1], prev["best"])
            res["drop"] = round(drop, 3)
        res["wr"] = None if res["wr"] is None else round(res["wr"], 3)

        prev = res
        prev_side = state.current_player if state.phase == "play" and not over else None
        yield res
