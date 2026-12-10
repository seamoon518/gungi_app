export type Player = "black" | "white";

export type PieceType =
  | "帥" | "大" | "中" | "小" | "侍"
  | "槍" | "馬" | "忍" | "砦" | "兵"
  | "砲" | "筒" | "弓" | "謀";

export type GameLevel = "nyumon" | "shokyuu" | "chukyuu" | "joukyuu";
export type GameMode = "pvp" | "ai" | "ai_vs_ai";
export type AiDifficulty = "easy" | "normal" | "hard";
/** AI同士の思考時間の倍率（1=標準 / 3=じっくり / 6=とことん） */
export type ThinkFactor = 1 | 3 | 6;

export interface Piece {
  type: PieceType;
  owner: Player;
}

export interface Cell {
  stack: Piece[];
}

export interface GameState {
  game_id: string;
  board: Cell[][];
  current_player: Player;
  hand_pieces: Record<Player, Piece[]>;
  game_over: boolean;
  winner: Player | null;
  move_count: number;
  level: GameLevel;
  phase: "setup" | "play";
  setup_done: Record<Player, boolean>;
  ai_player: Player | "both" | null;
  ai_difficulty?: AiDifficulty | null;   // AI vs Human の AI の強さ
  ai_difficulty_black: AiDifficulty | null;
  ai_difficulty_white: AiDifficulty | null;
  think_factor?: number;                 // AI同士の思考時間の倍率
  mode: GameMode;
  last_move: { from_row: number; from_col: number; to_row: number; to_col: number } | null;
  kifu?: KifuResponse | null;            // ここまでの棋譜（チュートリアルは null）
  autoplay?: { running: boolean; error: string | null };  // AI同士: サーバーで進めている最中か・止まった理由
  // 終局理由: 帥を取った / 投了 / 千日手 / 手数上限（AI同士） / 合法手なし
  end_reason?: EndReason | null;
}

export type EndReason = "sui" | "resign" | "sennichite" | "move_limit" | "no_moves";

// ── 棋譜 ──────────────────────────────────────────────────────────────────────

/** 棋譜の対局者: 人間 or AI の強さ */
export type KifuPlayer = "human" | AiDifficulty;

/** 棋譜の対局情報（一覧・再生画面の見出しに使う） */
export interface KifuMeta {
  level: GameLevel;
  mode: GameMode;
  black: KifuPlayer;
  white: KifuPlayer;
  finished: boolean;
  winner: Player | null;
  end_reason: EndReason | null;
  plies: number;           // 記録された手の数（初期配置の手も含む）
  moves: number;           // 対局の手数（初期配置の手を除く）
  think_factor?: number;   // AI同士の思考時間の倍率（古い保存データにはない）
}

/** 対局の状態の kifu 欄・GET /game/{id}/kifu: kifu は対局全体を表す文字列（共有リンクにもそのまま入れる） */
export interface KifuResponse extends KifuMeta {
  kifu: string;
}

/** 棋譜を再生したときの 1 手ごとの局面 */
export interface ReplayFrame {
  board: Cell[][];
  hand_pieces: Record<Player, Piece[]>;
  current_player: Player;
  phase: "setup" | "play";
  setup_done: Record<Player, boolean>;
  move_count: number;
  label: string | null;      // この局面に至った手の説明（最初の局面は null）
  move_no: number | null;    // 対局の何手目か（初期配置の手は null）
  last_move: { from_row: number; from_col: number; to_row: number; to_col: number } | null;
  game_over: boolean;
  winner: Player | null;
  end_reason: EndReason | null;
}

export interface ReplayResponse extends KifuResponse {
  share: string;            // 共有リンク（?k=...）に入れる短い形
  frames: ReplayFrame[];
}

export interface ValidMovesResponse {
  valid_moves: [number, number][];
  enemy_tsuke_moves: [number, number][];
}

export interface ValidArataResponse {
  valid_positions: [number, number][];
}

export type MoveAction = "auto" | "capture" | "tsuke_enemy";
