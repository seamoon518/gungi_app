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
- 2 段階で解析する: まず全局面を Mode.scan 秒ずつ読んで勝率を出し（グラフが埋まる）、
  次に悪手・疑問手の候補の手だけ、前後の局面を Mode.verify 秒で読み直して、それでも下がっていれば印を付ける。
  短い読みだけだと、深く考えて指した手を浅い読みで誤って悪手にしてしまう
  （コムギが 5 秒で選んだ手の 4% に 0.5 秒の読みで印が付いたが、3 秒で読み直すとすべて消えた）
- 確かめ直しの読み（Mode.verify）より長く考えて指したコムギ（上級AI）の手には印を付けない（judged_sides）。
  浅く読む側が深く読んだ側を採点することになるため。弱い・ふつうの AI は読む深さの上限とランダムがあるので付ける
- 解析は「ふつう」（全局面 0.5 秒・確かめ直し 3 秒）と「じっくり」（1.5 秒・8 秒。標準のコムギの手も判定できる）の 2 種類
- 帥を取り切る手順まで読めた局面は、その側の勝率を 100% とする（mate にその側を入れる）

形勢解析は数十秒かかるので、api/analysis.py が 1 局面ずつ進めて途中の結果を画面に返す。
"""

import copy
import math
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List, Optional, Tuple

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
VERSION = 2


@dataclass(frozen=True)
class Mode:
    scan: float           # 全局面を読む思考時間（1 局面あたり・秒）
    verify: float         # 悪手・疑問手の候補を確かめ直す思考時間（1 局面あたり・秒）
    verify_budget: float  # 確かめ直しに使う時間の上限（秒）。超える分の候補は確かめず、印も付けない（下がり幅の大きい順に確かめる）


MODES = {
    "normal": Mode(scan=0.5, verify=3.0, verify_budget=60.0),
    "deep": Mode(scan=1.5, verify=8.0, verify_budget=200.0),
}

ANALYSIS_TIME = MODES["normal"].scan   # ふつうの解析で 1 局面を読む時間（WIN_SCALE はこの時間の読みで合わせた）
WIN_SCALE = 175.0       # 勝率の換算の幅（点）。黒から見て +175 点で黒の勝率 73%
DUBIOUS_DROP = 0.15     # 疑問手: 指した側の勝率がこれ以上下がった手
BAD_DROP = 0.30         # 悪手
MATE_SCORE = 90_000     # これ以上（以下）は帥を取り切る（取り切られる）読み（logic/ai/search.py と同じ）

_PARAMS = _DIFFICULTY_PARAMS["hard"]
_EXTRA_KEYS = ("nn", "rfp", "evf", "chkx", "rcapx", "mate", "razor", "dcapd")

# 局面と思考時間（秒）を受け取り、(すすめる手, 手番側から見た評価値) を返す
Search = Callable[[GameState, float], Tuple[Optional[tuple], float]]
Progress = Callable[[int, int], None]


def engine_ready() -> bool:
    """解析に使う高速エンジンが使えるか（サーバー起動直後のコンパイル中は使えない）"""
    return fast_engine.ready()


def search_position(state: GameState, time_limit: float = ANALYSIS_TIME) -> Tuple[Optional[tuple], float]:
    """局面を上級AIで time_limit 秒読み、(すすめる手, 手番側から見た評価値) を返す。合法手がなければ (None, 0)"""
    info: dict = {}
    weights = load_weights(_PARAMS["weights"])
    kwargs = dict(max_depth=_PARAMS["max_depth"], time_limit=time_limit, noise=0,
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


def ai_think_time(kifu: kifu_format.Kifu, side: str) -> Optional[float]:
    """その側の AI が 1 手に考える時間（秒）。人間なら None（logic/ai/engine.py の time_limit × AI同士の思考時間の倍率）"""
    player = kifu.black if side == "black" else kifu.white
    if player == kifu_format.HUMAN:
        return None
    t = _DIFFICULTY_PARAMS.get(player, _DIFFICULTY_PARAMS["easy"])["time_limit"]
    return t * kifu.think_factor if kifu.mode == "ai_vs_ai" else t


def judged_sides(kifu: kifu_format.Kifu, mode: Mode) -> List[str]:
    """悪手・疑問手の印を付ける側。確かめ直しの読み（mode.verify）より長く考えて指したコムギ（上級AI）の手には付けない"""
    out = []
    for side in ("black", "white"):
        player = kifu.black if side == "black" else kifu.white
        think = ai_think_time(kifu, side)
        if player == "hard" and think is not None and think > mode.verify:
            continue
        out.append(side)
    return out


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


def _read(res: dict, state: GameState, search: Search, time_limit: float) -> None:
    """局面を読んで res の wr・best・best_label・mate を埋める"""
    move, score = search(copy.deepcopy(state), time_limit)
    res.update(best=None, best_label=None, mate=None)
    if move is None:
        # 合法手がない（この局面で負け）
        res["wr"] = 0.0 if state.current_player == "black" else 1.0
        return
    res["wr"] = round(win_rate(score, state.current_player), 3)
    res["best"] = move_to_token(move)
    res["best_label"], _ = _describe(state, res["best"])
    if abs(score) >= MATE_SCORE:
        other = "white" if state.current_player == "black" else "black"
        res["mate"] = state.current_player if score > 0 else other


def analyze(kifu: kifu_format.Kifu, mode: str = "normal", search: Search = search_position,
            progress: Optional[Progress] = None) -> Iterator[dict]:
    """棋譜の局面を解析し、局面ごとの結果を返す。

    1 段目: 最初から順に全局面を読み、局面ごとに結果を返す（再生の局面と同じ順・同じ数。judge はまだ None）
    2 段目: 悪手・疑問手の候補の手の前後の局面を長く読み直し、書き換えた結果をもう一度返す
            （同じ i の結果が後からまた来たら、後のもので置き換える）。progress(確かめた数, 確かめる数) で進み具合を知らせる

    結果: {
      "i":          局面の番号（0 = 開始局面。i 番目の局面は棋譜の i 手目を指した後）,
      "wr":         黒の勝率（0〜1）。初期配置の途中の局面は None,
      "best":       この局面で AI がすすめる手（棋譜の 1 手の形）。終局・初期配置の途中は None,
      "best_label": すすめる手の説明（例: 黒 5-5-1大 取り）,
      "mate":       帥を取り切る読みが見えている側（"black" / "white"）か None,
      "judge":      この局面に来た手（i 手目）の判定 "bad"（悪手）/ "dubious"（疑問手）/ None（確かめ直した手だけに付く）,
      "drop":       判定した手で、指した側の勝率が下がった幅（確かめ直した手だけ。ほかは None）,
    }
    """
    m = MODES[mode]
    judged = set(judged_sides(kifu, m))
    state = _initial_state(kifu)
    results: List[dict] = []
    movers: List[Optional[str]] = []           # i 番目の局面で手番の側（その局面から手を指す側。指さない局面は None）
    snapshots: Dict[int, GameState] = {}       # 確かめ直しに使う局面（候補の手の前後だけ残す）
    prev_snap: Optional[GameState] = None
    candidates: List[Tuple[float, int]] = []   # (1 段目の下がり幅, この局面に来た手の番号 i)

    # ── 1 段目: 全局面 ──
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
            _read(res, state, search, m.scan)
        movers.append(state.current_player if state.phase == "play" and not over and res["best"] else None)

        snap = copy.deepcopy(state)
        if i > 0:
            prev, mover = results[i - 1], movers[i - 1]
            if mover in judged and prev["wr"] is not None and res["wr"] is not None:
                j, drop = judge(prev["wr"], res["wr"], mover, kifu.moves[i - 1], prev["best"])
                if j is not None:
                    candidates.append((drop, i))
                    snapshots[i - 1] = prev_snap
                    snapshots[i] = snap
        prev_snap = snap
        results.append(res)
        yield dict(res)

    # ── 2 段目: 候補の手を長く読んで確かめる（下がり幅の大きい順。時間の上限まで） ──
    candidates.sort(key=lambda c: -c[0])
    planned: List[int] = []
    frames: set = set()
    for _, i in candidates:
        need = {f for f in (i - 1, i) if results[f]["best"] is not None} - frames
        if (len(frames) + len(need)) * m.verify > m.verify_budget:
            break
        frames |= need
        planned.append(i)
    if progress:
        progress(0, len(planned))
    reread: set = set()
    for k, i in enumerate(planned):
        for f in (i - 1, i):
            if f not in reread and results[f]["best"] is not None:
                _read(results[f], snapshots[f], search, m.verify)
                reread.add(f)
        j, drop = judge(results[i - 1]["wr"], results[i]["wr"], movers[i - 1], kifu.moves[i - 1], results[i - 1]["best"])
        results[i]["judge"] = j
        results[i]["drop"] = round(drop, 3)
        if progress:
            progress(k + 1, len(planned))
        yield dict(results[i - 1])
        yield dict(results[i])
