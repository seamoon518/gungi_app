from pydantic import BaseModel, Field
from typing import Annotated, Literal, Optional

from models.piece import PieceType

# 盤面の座標（0〜8）。範囲外は 422 で弾く（負の値が Python の負インデックスとして
# 9 段目などに読み替えられ、駒がワープする不正操作を防ぐ）
Coord = Annotated[int, Field(ge=0, le=8)]


class NewGameRequest(BaseModel):
    level: Literal["nyumon", "shokyuu", "chukyuu", "joukyuu"] = "nyumon"
    mode: Literal["pvp", "ai", "ai_vs_ai"] = "pvp"
    ai_difficulty: Optional[Literal["easy", "normal", "hard"]] = None       # AI vs Human
    ai_difficulty_black: Optional[Literal["easy", "normal", "hard"]] = None  # AI同士: 黒
    ai_difficulty_white: Optional[Literal["easy", "normal", "hard"]] = None  # AI同士: 白
    human_player: Optional[Literal["black", "white"]] = None                 # 人間が担当する陣（"black"=先手, "white"=後手）
    think_factor: Literal[1, 3, 6] = 1   # AI同士: 思考時間の倍率（1=標準 / 3=じっくり / 6=とことん）


class TutorialPiece(BaseModel):
    row: Coord
    col: Coord
    owner: Literal["black", "white"]
    type: PieceType


class TutorialGameRequest(BaseModel):
    """チュートリアル用の局面。pieces は並び順に置く（同じマスなら後のものが上の段）。"""
    pieces: Annotated[list[TutorialPiece], Field(min_length=2, max_length=50)]
    hand_black: Annotated[list[PieceType], Field(max_length=25)] = []
    hand_white: Annotated[list[PieceType], Field(max_length=25)] = []


class MoveRequest(BaseModel):
    from_row: Coord
    from_col: Coord
    to_row: Coord
    to_col: Coord
    action: Literal["auto", "capture", "tsuke_enemy"] = "auto"


class ValidMovesResponse(BaseModel):
    valid_moves: list[list[int]]
    enemy_tsuke_moves: list[list[int]]


class ArataRequest(BaseModel):
    piece_type: str   # e.g. "小", "槍"
    to_row: Coord
    to_col: Coord


class ValidArataResponse(BaseModel):
    valid_positions: list[list[int]]  # [[row, col], ...]


class SetupPlaceRequest(BaseModel):
    piece_type: str
    to_row: Coord
    to_col: Coord


class BoushouRequest(BaseModel):
    from_row: Coord
    from_col: Coord
    to_row: Coord
    to_col: Coord
    target_index: Annotated[int, Field(ge=0, le=2)]  # ツケ前のdestスタック内の敵駒インデックス（0=最下段）


class ReplayRequest(BaseModel):
    """棋譜の再生: logic/kifu.py の形式の文字列"""
    kifu: Annotated[str, Field(min_length=1, max_length=7000)]   # 1000 手 × 最長 6 文字 ＋ 見出し


class AnalysisRequest(ReplayRequest):
    """棋譜の形勢解析: normal = ふつう（1 分ほど）/ deep = じっくり（数分。標準のコムギの手も判定する）"""
    mode: Literal["normal", "deep"] = "normal"
