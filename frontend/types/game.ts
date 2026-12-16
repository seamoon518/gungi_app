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

export type EndReason =
  | "sui" | "resign" | "sennichite" | "move_limit" | "no_moves"
  | "timeout" | "disconnect"    // オンライン対戦だけ（時間切れ・切断）
  | "aborted";                  // オンライン対戦だけ: 不成立（相手が来なかった。勝ち負けなし・棋譜に残さない）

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

/** 形勢解析の 1 局面ぶんの結果（POST /analysis・GET /analysis/{id}。backend/logic/analysis.py） */
export interface AnalysisResult {
  i: number;                         // 局面の番号（再生の局面と同じ。0 = 開始局面）
  wr: number | null;                 // 黒の勝率（0〜1）。初期配置の途中は null
  best: string | null;               // この局面で AI がすすめる手（棋譜の 1 手の形）
  best_label?: string | null;        // すすめる手の説明（保存した解析結果にはない。画面では lib/analysis.ts の describeToken で作る）
  mate: Player | null;               // 帥を取り切る読みが見えている側
  judge: "bad" | "dubious" | null;   // この局面に来た手の判定（悪手・疑問手。長い読みで確かめ直した手だけに付く）
  drop?: number | null;              // 判定した手で、指した側の勝率が下がった幅
}

/** 形勢解析の種類: normal = ふつう（1 分ほど）/ deep = じっくり（数分。読みが長く、標準のコムギの手も判定する） */
export type AnalysisMode = "normal" | "deep";

export interface AnalysisResponse {
  id: string;
  version: number;      // 解析の版（読みの条件が変わったら上がる。保存した古い結果は使わない）
  mode: AnalysisMode;
  total: number;        // 結果の数（= 再生の局面の数）
  done: boolean;
  error: string | null; // 中断・失敗したときの理由
  since: number;        // results の先頭が何番目の結果か
  // 局面ごとの結果を届いた順に並べたもの。悪手の確かめ直しで同じ局面（i）の結果がもう一度来たら、後のもので置き換える
  results: AnalysisResult[];
  verify: { done: number; total: number } | null;  // 悪手の候補の確かめ直しの進み具合（全局面を読み終わるまでは null）
  unjudged: Player[];   // 悪手の印を付けない側（解析より長く考えて指したコムギ）
}
