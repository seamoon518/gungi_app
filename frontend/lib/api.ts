import {
  GameState, ValidMovesResponse, ValidArataResponse,
  MoveAction, GameLevel, GameMode, AiDifficulty, Player, PieceType,
  ReplayResponse, ThinkFactor, AnalysisResponse, AnalysisMode,
} from "@/types/game";
import type { TutorialPiece } from "@/lib/tutorial";

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8002";

/** バックエンドがエラー応答を返したときの例外（status で 404 などを判別できる） */
export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, options);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`;
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

/** 画面に出すエラーメッセージ（通信エラー・対局消失は日本語で案内する） */
export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) return "対局データが見つかりません（サーバーが再起動された可能性があります）。ホームから新しい対局を始めてください。";
    return e.message;
  }
  if (e instanceof TypeError) return "サーバーに接続できません。通信環境を確認してください。";
  return e instanceof Error ? e.message : String(e);
}

export const api = {
  newGame: (
    level: GameLevel = "nyumon",
    mode: GameMode = "pvp",
    aiDifficulty?: AiDifficulty,
    aiDifficultyBlack?: AiDifficulty,  // AI同士: 黒の難易度
    aiDifficultyWhite?: AiDifficulty,  // AI同士: 白の難易度
    humanPlayer?: Player,              // 人間が担当する陣（"black"=先手, "white"=後手）
    thinkFactor: ThinkFactor = 1,      // AI同士: 思考時間の倍率
  ): Promise<GameState> =>
    request("/game/new", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        level,
        mode,
        ai_difficulty: aiDifficulty ?? null,
        ai_difficulty_black: aiDifficultyBlack ?? null,
        ai_difficulty_white: aiDifficultyWhite ?? null,
        human_player: humanPlayer ?? null,
        think_factor: thinkFactor,
      }),
    }),

  /** チュートリアル用: 指定した局面（入門編・黒の手番・AIなし）から対局を始める */
  newTutorialGame: (pieces: TutorialPiece[], handBlack: PieceType[] = []): Promise<GameState> =>
    request("/game/tutorial", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pieces, hand_black: handBlack }),
    }),

  getState: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/state`),

  getValidMoves: (gameId: string, row: number, col: number): Promise<ValidMovesResponse> =>
    request(`/game/${gameId}/valid-moves?row=${row}&col=${col}`),

  getValidArata: (gameId: string): Promise<ValidArataResponse> =>
    request(`/game/${gameId}/valid-arata`),

  move: (
    gameId: string,
    fromRow: number, fromCol: number,
    toRow: number, toCol: number,
    action: MoveAction = "auto"
  ): Promise<GameState> =>
    request(`/game/${gameId}/move`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ from_row: fromRow, from_col: fromCol, to_row: toRow, to_col: toCol, action }),
    }),

  arata: (gameId: string, pieceType: string, toRow: number, toCol: number): Promise<GameState> =>
    request(`/game/${gameId}/arata`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ piece_type: pieceType, to_row: toRow, to_col: toCol }),
    }),

  resign: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/resign`, { method: "POST" }),

  // ── Setup phase (中級/上級) ─────────────────────────────────────────────────

  getValidSetupPositions: (gameId: string): Promise<ValidArataResponse> =>
    request(`/game/${gameId}/setup/valid-positions`),

  setupPlace: (gameId: string, pieceType: string, toRow: number, toCol: number): Promise<GameState> =>
    request(`/game/${gameId}/setup/place`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ piece_type: pieceType, to_row: toRow, to_col: toCol }),
    }),

  setupDone: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/setup/done`, { method: "POST" }),

  aiMove: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/ai-move`, { method: "POST" }),

  // ── AI同士: サーバーが対局を最後まで進める（画面を閉じても止まらない） ────────

  /** サーバーで進め始める（すでに進めていれば今の状態を返すだけ） */
  startAutoplay: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/autoplay`, { method: "POST" }),

  /** 進めるのをやめる（「← ホーム」で観戦をやめたとき） */
  stopAutoplay: (gameId: string): Promise<unknown> =>
    request(`/game/${gameId}/autoplay/stop`, { method: "POST" }),

  /** 次の手が指されるまで待って状態を受け取る（since: 手元の棋譜の手数。最大 20 秒で今の状態が返る） */
  waitMove: (gameId: string, since: number, signal?: AbortSignal): Promise<GameState> =>
    request(`/game/${gameId}/wait?since=${since}`, { signal }),

  boushou: (
    gameId: string,
    fromRow: number, fromCol: number,
    toRow: number, toCol: number,
    targetIndex: number,
  ): Promise<GameState> =>
    request(`/game/${gameId}/boushou`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        from_row: fromRow, from_col: fromCol,
        to_row: toRow, to_col: toCol,
        target_index: targetIndex,
      }),
    }),

  undo: (gameId: string): Promise<GameState> =>
    request(`/game/${gameId}/undo`, { method: "POST" }),

  // ── 棋譜 ──────────────────────────────────────────────────────────────────

  /** 棋譜を指し直して 1 手ごとの局面を受け取る（保存した棋譜・共有リンクの再生用） */
  replay: (kifu: string): Promise<ReplayResponse> =>
    request("/game/replay", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kifu }),
    }),

  // ── 形勢解析（上級AIが全局面を読む。数十秒かかるので、始めてから少しずつ受け取る） ──

  /** 解析を始める（同じ棋譜を解析中・解析済みならそれを返す） */
  startAnalysis: (kifu: string, mode: AnalysisMode = "normal"): Promise<AnalysisResponse> =>
    request("/analysis", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kifu, mode }),
    }),

  /** 結果が since 個より増えるか終わるまで待って、増えた分を受け取る（最大 20 秒で今の分が返る） */
  getAnalysis: (id: string, since: number, signal?: AbortSignal): Promise<AnalysisResponse> =>
    request(`/analysis/${id}?since=${since}`, { signal }),
};
