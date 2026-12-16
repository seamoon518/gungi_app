from typing import List, Optional, Literal, Dict, Any
from dataclasses import dataclass, field
from models.piece import Piece

# 待った機能で保持するスナップショットの最大数（手数）
MAX_UNDO_SNAPSHOTS = 10

# AI同士対戦の手数上限（これに達したら引き分け。決着がつかず延々と続くのを防ぐ）
MAX_PLIES_AI_VS_AI = 300


@dataclass(frozen=True)
class GameRules:
    max_stack: int = 3
    sui_can_tsuke: bool = True  # 師ツケ: 帅が他の駒の上に乗れるか


RULES_BY_LEVEL: Dict[str, GameRules] = {
    "nyumon":  GameRules(max_stack=2, sui_can_tsuke=False),
    "shokyuu": GameRules(max_stack=2, sui_can_tsuke=False),
    "chukyuu": GameRules(max_stack=2, sui_can_tsuke=True),
    "joukyuu": GameRules(max_stack=3, sui_can_tsuke=True),
}


@dataclass(frozen=True)
class Move:
    from_row: int
    from_col: int
    to_row: int
    to_col: int

    def __deepcopy__(self, memo):
        # 変更できない値なので複製しない（待った用のスナップショットや棋譜の再生で、
        # 毎手 move_history 全体を複製すると手数の 2 乗で遅くなるため）
        return self


@dataclass
class GameState:
    # board[row][col] = stack of Piece (index 0 = bottom, -1 = top)
    # row 0 = white back rank, row 8 = black back rank
    board: List[List[List[Piece]]]
    current_player: Literal["black", "white"]
    hand_pieces: Dict[str, List[Piece]] = field(
        default_factory=lambda: {"black": [], "white": []}
    )
    move_history: List[Move] = field(default_factory=list)
    position_history: List[int] = field(default_factory=list)
    game_over: bool = False
    winner: Optional[Literal["black", "white"]] = None
    # 終局理由: "sui"（帥を取った） / "resign"（投了） / "sennichite"（千日手）
    #           / "move_limit"（AI同士・オンラインの手数上限） / "no_moves"（合法手なし）
    #           / "timeout"（時間切れ） / "disconnect"（切断） / "aborted"（不成立: 相手が来なかった）
    #           … この 3 つはオンライン対戦だけ（"aborted" は勝ち負けなし・棋譜には残さない）
    end_reason: Optional[str] = None
    level: str = "nyumon"
    mode: str = "pvp"
    ai_difficulty: Optional[str] = None          # AI vs Human の難易度（後方互換）
    ai_player: Optional[str] = None              # "black" / "white" / "both"（AI同士）
    ai_difficulty_black: Optional[str] = None    # AI同士: 黒の難易度
    ai_difficulty_white: Optional[str] = None    # AI同士: 白の難易度
    # AI同士: 思考時間の倍率（1=標準 / 3=じっくり / 6=とことん）。AI同士以外は常に 1
    think_factor: int = 1
    # "setup": 中級/上級の初期配置フェーズ, "play": 通常ゲーム
    phase: Literal["setup", "play"] = "play"
    setup_done: Dict[str, bool] = field(
        default_factory=lambda: {"black": False, "white": False}
    )
    rules: GameRules = field(default_factory=GameRules)
    # 待った用スナップショット（GameState の deepcopy。snapshots フィールドは除外して保存）
    state_snapshots: List[Any] = field(default_factory=list)
    # 棋譜: 指した手を 1 手ずつ記録したもの（形式は logic/kifu.py）。
    # 待った用スナップショットにも含まれるので、待ったをすると棋譜も一緒に戻る
    kifu: List[str] = field(default_factory=list)
    # 指定した局面から始めた対局（チュートリアル）。開始局面を再現できないため棋譜は出さない
    custom_start: bool = False

    def board_to_dict(self) -> list:
        result = []
        for row in self.board:
            row_data = []
            for stack in row:
                row_data.append({"stack": [p.to_dict() for p in stack]})
            result.append(row_data)
        return result

    def to_dict(self, game_id: str) -> dict:
        return {
            "game_id": game_id,
            "board": self.board_to_dict(),
            "current_player": self.current_player,
            "hand_pieces": {
                player: [p.to_dict() for p in pieces]
                for player, pieces in self.hand_pieces.items()
            },
            "game_over": self.game_over,
            "winner": self.winner,
            "end_reason": self.end_reason,
            "move_count": len(self.move_history),
            "level": self.level,
            "mode": self.mode,
            "phase": self.phase,
            "setup_done": dict(self.setup_done),
            "ai_player": self.ai_player,
            "ai_difficulty": self.ai_difficulty,
            "ai_difficulty_black": self.ai_difficulty_black,
            "ai_difficulty_white": self.ai_difficulty_white,
            "think_factor": self.think_factor,
            "last_move": (
                {
                    "from_row": self.move_history[-1].from_row,
                    "from_col": self.move_history[-1].from_col,
                    "to_row":   self.move_history[-1].to_row,
                    "to_col":   self.move_history[-1].to_col,
                }
                if self.move_history else None
            ),
        }
