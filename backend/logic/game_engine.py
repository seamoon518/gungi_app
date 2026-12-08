"""
Game engine: creates initial game state, validates and applies moves / arata / setup.

Level initial placements:
  nyumon (入門編):
    Fixed placement, no special pieces (砲/筒/弓/謀 not used), max stack 2, no 師ツケ

  shokyuu (初級編):
    Fixed placement with 弓 added, max stack 2, no 師ツケ
    White board: 中(3,0) 帅(4,0) 大(5,0)
                 馬(1,1) 弓(2,1) 槍(4,1) 弓(6,1) 忍(7,1)
    Black board: 白陣を 180° 回転した位置（rulebook.md 準拠）
                 兵(0,2) 砦(2,2) 侍(3,2) 兵(4,2) 侍(5,2) 砦(6,2) 兵(8,2)
    Hand: 小×2, 槍×2, 忍×1, 馬×1, 兵×1

  chukyuu (中級編) / joukyuu (上級編):
    Custom setup phase; all 25 pieces per player start in hand
"""

import copy
from typing import List, Tuple, Optional

from models.piece import Piece, PieceType
from models.game_state import (
    GameState, Move, GameRules, RULES_BY_LEVEL, MAX_UNDO_SNAPSHOTS, MAX_PLIES_AI_VS_AI,
)
from logic.movement import get_valid_moves
from logic.arata import get_valid_arata_positions
from logic.setup import get_valid_setup_positions, has_placed_sui
from logic.rules import (
    apply_capture, apply_tsuke, apply_plain_move,
    get_winner, board_hash, check_sennichite,
)
from logic.zobrist import HASHER
from logic import kifu as kifu_format

Board = List[List[List[Piece]]]

# ── 入門編 (nyumon) layout ─────────────────────────────────────────────────────
_NYUMON_WHITE_LAYOUT = [
    (3, 0, PieceType.CHU), (4, 0, PieceType.SUI), (5, 0, PieceType.TAI),
    (1, 1, PieceType.SHI), (4, 1, PieceType.YAR), (7, 1, PieceType.SHI),
    (0, 2, PieceType.HYO), (2, 2, PieceType.TOR), (3, 2, PieceType.SAM),
    (4, 2, PieceType.HYO), (5, 2, PieceType.SAM), (6, 2, PieceType.TOR),
    (8, 2, PieceType.HYO),
]
_NYUMON_BLACK_LAYOUT = [
    (0, 6, PieceType.HYO), (2, 6, PieceType.TOR), (3, 6, PieceType.SAM),
    (4, 6, PieceType.HYO), (5, 6, PieceType.SAM), (6, 6, PieceType.TOR),
    (8, 6, PieceType.HYO),
    (1, 7, PieceType.SHI), (4, 7, PieceType.YAR), (7, 7, PieceType.SHI),
    (3, 8, PieceType.TAI), (4, 8, PieceType.SUI), (5, 8, PieceType.CHU),
]
_NYUMON_HAND_TYPES = [
    PieceType.SHO, PieceType.SHO,
    PieceType.YAR, PieceType.YAR,
    PieceType.KIB, PieceType.KIB,
    PieceType.HYO,
]

# ── 初級編 (shokyuu) layout ────────────────────────────────────────────────────
_SHOKYUU_WHITE_LAYOUT = [
    (3, 0, PieceType.CHU), (4, 0, PieceType.SUI), (5, 0, PieceType.TAI),
    (1, 1, PieceType.KIB), (2, 1, PieceType.YUM), (4, 1, PieceType.YAR),
    (6, 1, PieceType.YUM), (7, 1, PieceType.SHI),
    (0, 2, PieceType.HYO), (2, 2, PieceType.TOR), (3, 2, PieceType.SAM),
    (4, 2, PieceType.HYO), (5, 2, PieceType.SAM), (6, 2, PieceType.TOR),
    (8, 2, PieceType.HYO),
]
_SHOKYUU_BLACK_LAYOUT = [
    (0, 6, PieceType.HYO), (2, 6, PieceType.TOR), (3, 6, PieceType.SAM),
    (4, 6, PieceType.HYO), (5, 6, PieceType.SAM), (6, 6, PieceType.TOR),
    (8, 6, PieceType.HYO),
    (1, 7, PieceType.SHI), (2, 7, PieceType.YUM), (4, 7, PieceType.YAR),
    (6, 7, PieceType.YUM), (7, 7, PieceType.KIB),
    (3, 8, PieceType.TAI), (4, 8, PieceType.SUI), (5, 8, PieceType.CHU),
]
_SHOKYUU_HAND_TYPES = [
    PieceType.SHO, PieceType.SHO,
    PieceType.YAR, PieceType.YAR,
    PieceType.SHI,
    PieceType.KIB,
    PieceType.HYO,
]

# ── 中級/上級: all 25 pieces start in hand ─────────────────────────────────────
_ALL_PIECE_TYPES = [
    PieceType.SUI,
    PieceType.TAI,
    PieceType.CHU,
    PieceType.SHO, PieceType.SHO,
    PieceType.SAM, PieceType.SAM,
    PieceType.YAR, PieceType.YAR, PieceType.YAR,
    PieceType.KIB, PieceType.KIB,
    PieceType.SHI, PieceType.SHI,
    PieceType.TOR, PieceType.TOR,
    PieceType.HYO, PieceType.HYO, PieceType.HYO, PieceType.HYO,
    PieceType.OZU,
    PieceType.TSU,
    PieceType.YUM, PieceType.YUM,
    PieceType.BOU,
]


def _save_snapshot(state: GameState) -> None:
    """待った用に現在の状態をスナップショットとして保存する。
    スナップショット自体は含めない（メモリ肥大防止）。"""
    snap = copy.deepcopy(state)
    snap.state_snapshots = []       # スナップショット内にスナップショットを持たない
    state.state_snapshots.append(snap)
    # 上限を超えた分は古いものから削除
    if len(state.state_snapshots) > MAX_UNDO_SNAPSHOTS:
        state.state_snapshots.pop(0)


def _make_empty_board() -> Board:
    return [[[] for _ in range(9)] for _ in range(9)]


def _create_fixed_state(
    level: str, mode: str, ai_difficulty: Optional[str],
    rules: GameRules,
    white_layout: list, black_layout: list, hand_types: list,
) -> GameState:
    board = _make_empty_board()
    for col, row, pt in white_layout:
        board[row][col].append(Piece(pt, "white"))
    for col, row, pt in black_layout:
        board[row][col].append(Piece(pt, "black"))

    hand_pieces = {
        "black": [Piece(pt, "black") for pt in hand_types],
        "white": [Piece(pt, "white") for pt in hand_types],
    }
    state = GameState(
        board=board,
        current_player="black",
        hand_pieces=hand_pieces,
        level=level,
        mode=mode,
        ai_difficulty=ai_difficulty,
        phase="play",
        setup_done={"black": True, "white": True},
        rules=rules,
    )
    state.position_history.append(HASHER.hash_state(state))
    return state


def create_tutorial_state(
    pieces: List[Tuple[int, int, str, str]],
    hand_black: List[str],
    hand_white: List[str],
) -> GameState:
    """チュートリアル用: 指定した局面（入門編ルール・黒の手番）から始まる対局を作る。

    pieces は (row, col, owner, piece_type) の並び。同じマスに複数あれば先のものが下の段になる。
    不正な局面（帥が各陣に1枚でない・段数オーバー・帥の上に駒がある等）は ValueError。
    """
    level = "nyumon"
    rules = RULES_BY_LEVEL[level]
    board = _make_empty_board()
    for row, col, owner, pt in pieces:
        board[row][col].append(Piece(PieceType(pt), owner))

    sui_count = {"black": 0, "white": 0}
    for row in board:
        for stack in row:
            if len(stack) > rules.max_stack:
                raise ValueError(f"A stack may have at most {rules.max_stack} pieces.")
            for p in stack:
                if p.type == PieceType.SUI:
                    sui_count[p.owner] += 1
                    if len(stack) != 1:  # 入門編は師ツケなし・帥の上にもツケられない
                        raise ValueError("帥 must stand alone on its square.")
    if sui_count != {"black": 1, "white": 1}:
        raise ValueError("Each side needs exactly one 帥 on the board.")

    state = GameState(
        board=board,
        current_player="black",
        hand_pieces={
            "black": [Piece(PieceType(pt), "black") for pt in hand_black],
            "white": [Piece(PieceType(pt), "white") for pt in hand_white],
        },
        level=level,
        mode="pvp",
        phase="play",
        setup_done={"black": True, "white": True},
        rules=rules,
        custom_start=True,
    )
    state.position_history.append(HASHER.hash_state(state))
    return state


def _create_setup_state(
    level: str, mode: str, ai_difficulty: Optional[str],
    rules: GameRules,
) -> GameState:
    board = _make_empty_board()
    hand_pieces = {
        "black": [Piece(pt, "black") for pt in _ALL_PIECE_TYPES],
        "white": [Piece(pt, "white") for pt in _ALL_PIECE_TYPES],
    }
    return GameState(
        board=board,
        current_player="black",
        hand_pieces=hand_pieces,
        level=level,
        mode=mode,
        ai_difficulty=ai_difficulty,
        phase="setup",
        setup_done={"black": False, "white": False},
        rules=rules,
        # ai_player は create_initial_state で後から設定する
    )


def create_initial_state(
    level: str = "nyumon",
    mode: str = "pvp",
    ai_difficulty: Optional[str] = None,
    ai_difficulty_black: Optional[str] = None,
    ai_difficulty_white: Optional[str] = None,
    human_player: Optional[str] = None,
    think_factor: int = 1,
) -> GameState:
    rules = RULES_BY_LEVEL.get(level, GameRules())

    # AI担当プレイヤーの決定
    if mode == "ai":
        if human_player == "white":
            ai_player = "black"   # 人間=後手(白), AI=先手(黒)
        else:
            ai_player = "white"   # デフォルト: 人間=先手(黒), AI=後手(白)
    elif mode == "ai_vs_ai":
        ai_player = "both"        # 両側AI
    else:
        ai_player = None

    if level == "shokyuu":
        state = _create_fixed_state(
            level, mode, ai_difficulty, rules,
            _SHOKYUU_WHITE_LAYOUT, _SHOKYUU_BLACK_LAYOUT, _SHOKYUU_HAND_TYPES,
        )
    elif level in ("chukyuu", "joukyuu"):
        state = _create_setup_state(level, mode, ai_difficulty, rules)
    else:  # nyumon (default)
        state = _create_fixed_state(
            level, mode, ai_difficulty, rules,
            _NYUMON_WHITE_LAYOUT, _NYUMON_BLACK_LAYOUT, _NYUMON_HAND_TYPES,
        )
    state.ai_player = ai_player
    state.ai_difficulty_black = ai_difficulty_black
    state.ai_difficulty_white = ai_difficulty_white
    # 思考時間を延ばせるのは観戦（AI同士）だけ（人との対局で待たせない）
    state.think_factor = think_factor if mode == "ai_vs_ai" else 1
    return state


def _is_enemy(board: Board, player: str, row: int, col: int) -> bool:
    dst = board[row][col]
    return bool(dst) and dst[-1].owner != player


def _is_own(board: Board, player: str, row: int, col: int) -> bool:
    dst = board[row][col]
    return bool(dst) and dst[-1].owner == player


def _finish_turn(state: GameState, player: str) -> Tuple[bool, str]:
    """Check win/sennichite and switch turn. Returns (success, error)."""
    winner = get_winner(state.board)
    if winner:
        state.game_over = True
        state.winner = winner
        state.end_reason = "sui"
        return True, ""

    # 手番を先に切り替えてからハッシュを計算する。
    # pvs 内のハッシュ（切り替え後）と一致させ、千日手回避ロジックを正しく機能させる。
    state.current_player = "white" if player == "black" else "black"
    h = HASHER.hash_state(state)
    state.position_history.append(h)
    if check_sennichite(state.position_history, h):
        state.game_over = True
        state.winner = None
        state.end_reason = "sennichite"
        return True, ""

    if state.mode == "ai_vs_ai" and len(state.move_history) >= MAX_PLIES_AI_VS_AI:
        state.game_over = True
        state.winner = None
        state.end_reason = "move_limit"

    return True, ""


def apply_move(
    state: GameState,
    from_row: int, from_col: int,
    to_row: int, to_col: int,
    action: str = "auto",
) -> Tuple[bool, str]:
    if state.game_over:
        return False, "Game is already over."
    if state.phase != "play":
        return False, "初期配置フェーズ中は駒を動かせません。"

    src_stack = state.board[from_row][from_col]
    if not src_stack:
        return False, "No piece at source square."

    top_piece = src_stack[-1]
    if top_piece.owner != state.current_player:
        return False, "Not your piece."

    options = get_valid_moves(
        state.board, from_row, from_col,
        state.rules.max_stack, state.rules.sui_can_tsuke,
    )
    if (to_row, to_col) not in options.valid_moves:
        return False, "Invalid move."

    if action == "tsuke_enemy" and (to_row, to_col) not in options.enemy_tsuke_moves:
        return False, "Cannot tsuke that enemy square."

    # 失敗した操作で「待った」の記録が増えないよう、検証が済んでから保存する
    _save_snapshot(state)
    new_board = copy.deepcopy(state.board)
    moving_piece = new_board[from_row][from_col][-1]
    player = state.current_player

    if action == "tsuke_enemy":
        apply_tsuke(new_board, moving_piece, from_row, from_col, to_row, to_col)
    elif _is_enemy(new_board, player, to_row, to_col):
        apply_capture(new_board, moving_piece, from_row, from_col, to_row, to_col)
    elif _is_own(new_board, player, to_row, to_col):
        apply_tsuke(new_board, moving_piece, from_row, from_col, to_row, to_col)
    else:
        apply_plain_move(new_board, moving_piece, from_row, from_col, to_row, to_col)

    state.board = new_board
    state.move_history.append(Move(from_row, from_col, to_row, to_col))
    state.kifu.append(kifu_format.move_token(from_row, from_col, to_row, to_col, action))
    return _finish_turn(state, player)


def apply_arata(
    state: GameState,
    piece_type_str: str,
    to_row: int,
    to_col: int,
) -> Tuple[bool, str]:
    """Place a hand piece onto the board (通常ゲームフェーズ)."""
    if state.game_over:
        return False, "Game is already over."
    if state.phase != "play":
        return False, "初期配置フェーズ中は新を使えません。"

    player = state.current_player

    try:
        piece_type = PieceType(piece_type_str)
    except ValueError:
        return False, f"Unknown piece type: {piece_type_str}"

    hand = state.hand_pieces[player]
    hand_idx = next((i for i, p in enumerate(hand) if p.type == piece_type), None)
    if hand_idx is None:
        return False, "Piece not in hand."

    valid = get_valid_arata_positions(state.board, player, state.rules.max_stack)
    if (to_row, to_col) not in valid:
        return False, "Invalid arata position."

    _save_snapshot(state)
    piece = hand.pop(hand_idx)

    new_board = copy.deepcopy(state.board)
    new_board[to_row][to_col].append(piece)
    state.board = new_board
    state.move_history.append(Move(-1, -1, to_row, to_col))
    state.kifu.append(kifu_format.arata_token(piece_type, to_row, to_col))
    return _finish_turn(state, player)


def apply_boushou(
    state: GameState,
    from_row: int, from_col: int,
    to_row: int, to_col: int,
    target_index: int,
) -> Tuple[bool, str]:
    """謀（ぼう）の寝返りを実行する。

    ツケ先スタック内の指定した敵駒を除外し、
    手駒の同種駒をその位置に差し込む。謀はスタック最上段に残る。
    target_index はツケ実行「前」の destスタックのインデックス（0=最下段）。
    """
    if state.game_over:
        return False, "Game is already over."
    if state.phase != "play":
        return False, "Not in play phase."

    # 移動元の駒が謀であることを確認
    src_stack = state.board[from_row][from_col]
    if not src_stack:
        return False, "No piece at source."
    moving = src_stack[-1]
    if moving.type != PieceType.BOU:
        return False, "Moving piece is not 謀."
    if moving.owner != state.current_player:
        return False, "Not your piece."

    # ツケが合法手かつ enemy_tsuke_moves に含まれることを確認
    options = get_valid_moves(
        state.board, from_row, from_col,
        state.rules.max_stack, state.rules.sui_can_tsuke,
    )
    if (to_row, to_col) not in options.enemy_tsuke_moves:
        return False, "Boushou requires a valid tsuke_enemy move."

    # 対象インデックスのバリデーション
    dst_stack = state.board[to_row][to_col]
    if not dst_stack:
        return False, "No pieces at destination."
    if target_index < 0 or target_index >= len(dst_stack):
        return False, "Invalid target index."

    target_piece = dst_stack[target_index]
    player = state.current_player
    enemy = "white" if player == "black" else "black"
    if target_piece.owner != enemy:
        return False, "Target piece is not an enemy."

    # 手駒に同種の駒があることを確認
    hand = state.hand_pieces[player]
    hand_idx = next((i for i, p in enumerate(hand) if p.type == target_piece.type), None)
    if hand_idx is None:
        return False, "No matching hand piece for boushou."

    # 実行
    _save_snapshot(state)
    new_board = copy.deepcopy(state.board)
    new_hand = {k: list(v) for k, v in state.hand_pieces.items()}

    # 手駒から同種駒を取り出す
    own_piece = new_hand[player].pop(hand_idx)

    # 謀を移動元から取り出す
    bou_piece = new_board[from_row][from_col].pop()

    # 敵駒を除外（ゲームから永久に削除）
    new_board[to_row][to_col].pop(target_index)

    # 同位置に自駒を挿入（置き換え）
    new_board[to_row][to_col].insert(target_index, own_piece)

    # 謀をスタック最上段に追加
    new_board[to_row][to_col].append(bou_piece)

    state.board = new_board
    state.hand_pieces = new_hand
    state.move_history.append(Move(from_row, from_col, to_row, to_col))
    state.kifu.append(kifu_format.boushou_token(from_row, from_col, to_row, to_col, target_index))
    return _finish_turn(state, player)


def apply_setup_place(
    state: GameState,
    piece_type_str: str,
    to_row: int,
    to_col: int,
) -> Tuple[bool, str]:
    """Place a piece during the setup phase (中級/上級)."""
    if state.phase != "setup":
        return False, "初期配置フェーズではありません。"

    player = state.current_player

    try:
        piece_type = PieceType(piece_type_str)
    except ValueError:
        return False, f"Unknown piece type: {piece_type_str}"

    # SUI must be placed before any other piece
    if not has_placed_sui(state.board, player) and piece_type != PieceType.SUI:
        return False, "帥を先に配置してください。"

    hand = state.hand_pieces[player]
    hand_idx = next((i for i, p in enumerate(hand) if p.type == piece_type), None)
    if hand_idx is None:
        return False, "Piece not in hand."

    valid = get_valid_setup_positions(state.board, player, state.rules.max_stack)
    if (to_row, to_col) not in valid:
        return False, "自陣（3列目まで）にのみ配置できます。"

    _save_snapshot(state)
    piece = hand.pop(hand_idx)
    new_board = copy.deepcopy(state.board)
    new_board[to_row][to_col].append(piece)
    state.board = new_board
    state.kifu.append(kifu_format.setup_place_token(piece_type, to_row, to_col))

    # After black declares 済, white keeps the turn
    if state.setup_done["black"]:
        state.current_player = "white"
    else:
        state.current_player = "white" if player == "black" else "black"

    return True, ""


def apply_setup_done(state: GameState) -> Tuple[bool, str]:
    """Declare 済 during setup phase."""
    if state.phase != "setup":
        return False, "初期配置フェーズではありません。"

    player = state.current_player

    if not has_placed_sui(state.board, player):
        return False, "帥を配置してから済を宣言してください。"

    _save_snapshot(state)
    state.setup_done[player] = True
    state.kifu.append(kifu_format.SETUP_DONE_TOKEN)

    if player == "white":
        # 後手が済を宣言 → ゲーム開始（先手が済を宣言していなくても）
        state.phase = "play"
        state.current_player = "black"
        state.position_history.append(HASHER.hash_state(state))
    else:
        # 先手が済を宣言 → 後手のみ続けて配置できる
        state.current_player = "white"

    return True, ""
