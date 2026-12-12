"""
棋譜の再生: 棋譜（logic/kifu.py の形式）を最初から指し直し、1 手ごとの局面を返す。

指し直しには対局と同じ関数（logic/game_engine.py）を使うので、ルールの判定は対局中と同じになる。
"""

from typing import List, Optional, Tuple

from models.game_state import GameState
from logic import kifu as kifu_format
from logic.game_engine import (
    create_initial_state, apply_move, apply_arata, apply_boushou,
    apply_setup_place, apply_setup_done,
)

SIDE_LABEL = {"black": "黒", "white": "白"}


def _square(row: int, col: int) -> str:
    """盤の上の数字（列）と左の数字（行）で表した座標。例: 5-7"""
    return f"{col + 1}-{row + 1}"


def _tier_after(dst: list, mover: str, capture: bool) -> int:
    """指したあと、動かした（打った）駒が下から何段目になるか。
    取るときは上に重なった敵駒がすべて除かれ、その下の自駒の上に乗る（logic/rules.py の apply_capture）"""
    n = len(dst)
    if capture:
        while n and dst[n - 1].owner != mover:
            n -= 1
    return n + 1


def _describe(state: GameState, token: str) -> Tuple[str, Optional[dict]]:
    """指す前の局面で、その手の説明文と、盤上で強調するマス（last_move の形）を返す。

    将棋の棋譜と同じく「移動先の座標＋駒」で書き、移動元は書かない（盤の強調で分かる）。
    座標は 列-行-段（段 = 指したあと、その駒が下から何段目か）。取る・ツケる・新などは短い言葉を後ろに付ける。
    例: 黒 5-5-1大 / 黒 5-5-1大 取り / 白 4-4-2槍 ツケ / 黒 7-4-1馬 新
    """
    side = SIDE_LABEL[state.current_player]
    kind = token[0]

    if kind in "mtb":
        fr, fc, tr, tc = (int(c) for c in token[1:5])
        src = state.board[fr][fc]
        dst = state.board[tr][tc]
        piece = src[-1].type.value if src else "?"
        last = {"from_row": fr, "from_col": fc, "to_row": tr, "to_col": tc}
        capture = kind == "m" and bool(dst) and dst[-1].owner != state.current_player
        head = f"{side} {_square(tr, tc)}-{_tier_after(dst, state.current_player, capture)}{piece}"
        if kind == "b":
            idx = int(token[5])
            target = dst[idx].type.value if idx < len(dst) else "?"
            return f"{head} 寝返り（{target}）", last
        if kind == "t":
            return f"{head} ツケ", last
        if not dst:
            return head, last
        if dst[-1].owner != state.current_player:
            return f"{head} 取り", last
        return f"{head} ツケ", last

    if kind in "as":
        piece = kifu_format.PIECE_BY_CODE[token[1]].value
        tr, tc = int(token[2]), int(token[3])
        last = {"from_row": -1, "from_col": -1, "to_row": tr, "to_col": tc}
        tier = len(state.board[tr][tc]) + 1
        return f"{side} {_square(tr, tc)}-{tier}{piece} {'新' if kind == 'a' else '配置'}", last

    return f"{side} 済（配置を終える）", None


def _apply(state: GameState, token: str) -> Tuple[bool, str]:
    kind = token[0]
    if kind in "mt":
        fr, fc, tr, tc = (int(c) for c in token[1:5])
        return apply_move(state, fr, fc, tr, tc, "tsuke_enemy" if kind == "t" else "auto")
    if kind == "b":
        fr, fc, tr, tc, idx = (int(c) for c in token[1:6])
        return apply_boushou(state, fr, fc, tr, tc, idx)
    if kind == "a":
        piece = kifu_format.PIECE_BY_CODE[token[1]]
        return apply_arata(state, piece.value, int(token[2]), int(token[3]))
    if kind == "s":
        piece = kifu_format.PIECE_BY_CODE[token[1]]
        return apply_setup_place(state, piece.value, int(token[2]), int(token[3]))
    return apply_setup_done(state)


def _frame(state: GameState, label: Optional[str], last_move: Optional[dict],
           move_no: Optional[int]) -> dict:
    return {
        "board": state.board_to_dict(),
        "hand_pieces": {
            player: [p.to_dict() for p in pieces]
            for player, pieces in state.hand_pieces.items()
        },
        "current_player": state.current_player,
        "phase": state.phase,
        "setup_done": dict(state.setup_done),
        "move_count": len(state.move_history),
        "label": label,
        "move_no": move_no,          # 対局の何手目か（初期配置の手は None）
        "last_move": last_move,
        "game_over": state.game_over,
        "winner": state.winner,
        "end_reason": state.end_reason,
    }


def replay(text: str) -> dict:
    """棋譜を指し直して {棋譜の情報, 1 手ごとの局面} を返す。再生できなければ ValueError"""
    kifu = kifu_format.parse(text)
    ai_black = kifu.black if kifu.black != kifu_format.HUMAN else None
    ai_white = kifu.white if kifu.white != kifu_format.HUMAN else None
    vs_ai = kifu.mode == "ai_vs_ai"
    state = create_initial_state(
        kifu.level, kifu.mode,
        ai_difficulty=(ai_black or ai_white) if kifu.mode == "ai" else None,
        ai_difficulty_black=ai_black if vs_ai else None,
        ai_difficulty_white=ai_white if vs_ai else None,
        human_player=kifu.human_player,
        think_factor=kifu.think_factor,
    )

    frames: List[dict] = [_frame(state, None, None, None)]
    for i, token in enumerate(kifu.moves):
        label, last = _describe(state, token)
        in_play = state.phase == "play"
        ok, error = _apply(state, token)
        if not ok:
            raise ValueError(f"棋譜の {i + 1} 手目を再生できません（{error}）。")
        # 待った用の記録は再生には要らない（毎手の複製が重くならないよう捨てる）
        state.state_snapshots.clear()
        frames.append(_frame(state, label, last, len(state.move_history) if in_play else None))

    # 投了・合法手なしで終わった対局は、指し手だけでは終局しないので結果を書き足す
    last_frame = frames[-1]
    if kifu.finished and not last_frame["game_over"]:
        last_frame.update(game_over=True, winner=kifu.winner, end_reason=kifu.end_reason)

    # share: 共有リンクに入れる短い形（logic/kifu.py の pack）
    return {"kifu": kifu.encode(), "share": kifu_format.pack(kifu), **kifu.meta(), "frames": frames}
