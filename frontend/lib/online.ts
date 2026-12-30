/**
 * オンライン対戦（バックエンドの /online/...）。今までの対局（lib/api.ts の /game/...）とは別に動く。
 *
 * - 対局者は、この端末で作った合言葉（トークン）で見分ける。アカウントは作らない。
 *   トークンは localStorage に置き、ヘッダー X-Online-Token で送る（相手には見えない）。
 * - 相手の手は「変わるまで待つ」要求（ロングポーリング）で受け取る。
 */

import {
  GameLevel, GameState, MoveAction, PieceType, Player, ValidArataResponse, ValidMovesResponse,
} from "@/types/game";
import type { MyRating, PlayerRating, RatingChange } from "@/lib/rating";

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8002";
const TOKEN_KEY = "gungi:onlineToken";

// ── オンライン対戦を出すか ───────────────────────────────────────────────────
// 全員に出す。困ったときは Vercel の環境変数 NEXT_PUBLIC_ONLINE_ENABLED=0 で入口のボタンを隠せる
// （サーバーごと止めるのは Railway の ONLINE_ENABLED=0）。部屋の招待リンク（?room=）は隠していても開ける

export const ONLINE_ENABLED = process.env.NEXT_PUBLIC_ONLINE_ENABLED !== "0";

// ── 部屋の招待リンク（?room=ABC234） ─────────────────────────────────────────

const ROOM_QUERY_KEY = "room";
const ROOM_CODE_RE = /^[A-Z0-9]{6}$/;

export function normalizeRoomCode(code: string): string {
  return code.replace(/[\s-]/g, "").toUpperCase();
}

export function isRoomCode(code: string): boolean {
  return ROOM_CODE_RE.test(normalizeRoomCode(code));
}

/** URL の ?room= の合言葉（なければ null） */
export function roomFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const code = new URLSearchParams(window.location.search).get(ROOM_QUERY_KEY);
    return code && isRoomCode(code) ? normalizeRoomCode(code) : null;
  } catch {
    return null;
  }
}

/** ?room= を URL から消す（読み込み直したときに、また同じ部屋に入ろうとしないように） */
export function clearRoomFromLocation(): void {
  if (roomFromLocation() === null) return;
  const params = new URLSearchParams(window.location.search);
  params.delete(ROOM_QUERY_KEY);
  const q = params.toString();
  history.replaceState(null, "", `${window.location.pathname}${q ? `?${q}` : ""}`);
}

export function roomInviteUrl(code: string): string {
  return `${window.location.origin}${window.location.pathname}?${ROOM_QUERY_KEY}=${code}`;
}

// ── トークン ─────────────────────────────────────────────────────────────────

let memoryToken: string | null = null;   // localStorage が使えないとき（プライベートモード等）はこのタブの間だけ

function newToken(): string {
  const bytes = new Uint8Array(18);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function onlineToken(): string {
  try {
    const saved = localStorage.getItem(TOKEN_KEY);
    if (saved && /^[A-Za-z0-9_-]{16,64}$/.test(saved)) return saved;
    const t = newToken();
    localStorage.setItem(TOKEN_KEY, t);
    return t;
  } catch {
    memoryToken ??= newToken();
    return memoryToken;
  }
}

// ── 型 ──────────────────────────────────────────────────────────────────────

export type TimeControlId = "short" | "normal" | "long";

export interface TimeControl {
  id: TimeControlId;
  label: string;
  main_s: number;
  byoyomi_s: number;
}

export interface OnlineConfig {
  levels: GameLevel[];
  time_controls: TimeControl[];
  random_time_control: TimeControl;
  disconnect_loss_s: number;
  name_max?: number;
}

export type QueueStatus =
  | { status: "waiting"; level: GameLevel; waiting: number }
  | { status: "matched"; match_id: string }
  | { status: "none" };

export interface RoomView {
  code: string;
  status: "waiting" | "matched" | "closed";
  level: GameLevel;
  time_control: TimeControl;
  is_host: boolean;
  match_id?: string;
}

export interface MatchView {
  match_id: string;
  version: number;
  kind: "random" | "room";
  room_code: string | null;
  you: Player;
  started: boolean;                // 2 人とも対局画面を開いたか（開いたら時計が動き出す）
  join_deadline_ms: number | null; // 2 人がそろうのを待っている間: 不成立になるまでの時間
  intro_ms?: number;               // 2 人がそろってから時計が動き出すまで（対局開始の画面を見せる間）
  // rating: 対局を始めたときのレーティング（古いサーバーでは無い）
  players: Record<Player, { name: string; connected: boolean; rating?: PlayerRating | null }>;
  rated?: boolean;                 // レーティング対局か（ランダム対局だけ。部屋の対局はフリー対局）
  rating_change?: Record<Player, RatingChange> | null;   // 終局で動いたレーティング
  clock: {
    time_control: TimeControl;
    main_ms: Record<Player, number>;
    running: Player | null;
    deadline_ms: number | null;   // 手番の人が時間切れになるまで（持ち時間 + 秒読み）
  };
  state: GameState;
}

/** オンライン対戦の API のエラー（message は画面にそのまま出せる日本語） */
export class OnlineError extends Error {
  status: number;
  matchId: string | null;   // 409: 終わっていない対局がある
  constructor(message: string, status: number, matchId: string | null = null) {
    super(message);
    this.name = "OnlineError";
    this.status = status;
    this.matchId = matchId;
  }
}

export function onlineErrorMessage(e: unknown): string {
  if (e instanceof OnlineError) return e.message;
  if (e instanceof DOMException && e.name === "AbortError") return "通信が途切れました。";
  if (e instanceof TypeError) return "サーバーに接続できません。通信環境を確認してください。";
  return e instanceof Error ? e.message : String(e);
}

// ── 通信 ────────────────────────────────────────────────────────────────────

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Online-Token": onlineToken() };
  if (init.body) headers["Content-Type"] = "application/json";
  const res = await fetch(`${BASE}/online${path}`, { ...init, headers, cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const d = body?.detail;
    if (d && typeof d === "object" && !Array.isArray(d) && typeof d.message === "string") {
      throw new OnlineError(d.message, res.status, typeof d.match_id === "string" ? d.match_id : null);
    }
    const message = res.status === 404 && path === "/config"
      ? "このサーバーはオンライン対戦に対応していません。"
      : typeof d === "string" ? d : `通信に失敗しました（HTTP ${res.status}）`;
    throw new OnlineError(message, res.status);
  }
  return res.json();
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const online = {
  config: () => request<OnlineConfig>("/config"),
  active: () => request<{ match_id: string | null }>("/active"),
  me: () => request<MyRating>("/me"),

  // name: プロフィールで付けた名前（付けていなければ送らない →「ゲスト1234」）
  enqueue: (level: GameLevel, name?: string) => post<QueueStatus>("/queue", { level, name: name || undefined }),
  queueStatus: (wait: number, signal?: AbortSignal) =>
    request<QueueStatus>(`/queue?wait=${wait}`, { signal }),
  dequeue: () => request<QueueStatus>("/queue", { method: "DELETE" }),

  createRoom: (level: GameLevel, timeControl: TimeControlId, name?: string) =>
    post<RoomView>("/rooms", { level, time_control: timeControl, name: name || undefined }),
  room: (code: string, wait = 0, signal?: AbortSignal) =>
    request<RoomView>(`/rooms/${encodeURIComponent(code)}?wait=${wait}`, { signal }),
  joinRoom: (code: string, name?: string) =>
    post<RoomView>(`/rooms/${encodeURIComponent(code)}/join`, { name: name || undefined }),
  closeRoom: (code: string) => request<RoomView>(`/rooms/${encodeURIComponent(code)}`, { method: "DELETE" }),

  match: (id: string) => request<MatchView>(`/matches/${id}`),
  /** 版が since から変わるまで（最長 timeout 秒）待つ */
  waitMatch: (id: string, since: number, timeout: number, signal?: AbortSignal) =>
    request<MatchView>(`/matches/${id}?since=${since}&timeout=${timeout}`, { signal }),
  validMoves: (id: string, row: number, col: number) =>
    request<ValidMovesResponse>(`/matches/${id}/valid-moves?row=${row}&col=${col}`),
  validArata: (id: string) => request<ValidArataResponse>(`/matches/${id}/valid-arata`),
  validSetupPositions: (id: string) => request<ValidArataResponse>(`/matches/${id}/setup/valid-positions`),

  move: (id: string, fr: number, fc: number, tr: number, tc: number, action: MoveAction = "auto") =>
    post<MatchView>(`/matches/${id}/move`, { from_row: fr, from_col: fc, to_row: tr, to_col: tc, action }),
  arata: (id: string, pieceType: PieceType, tr: number, tc: number) =>
    post<MatchView>(`/matches/${id}/arata`, { piece_type: pieceType, to_row: tr, to_col: tc }),
  boushou: (id: string, fr: number, fc: number, tr: number, tc: number, targetIndex: number) =>
    post<MatchView>(`/matches/${id}/boushou`, {
      from_row: fr, from_col: fc, to_row: tr, to_col: tc, target_index: targetIndex,
    }),
  setupPlace: (id: string, pieceType: PieceType, tr: number, tc: number) =>
    post<MatchView>(`/matches/${id}/setup/place`, { piece_type: pieceType, to_row: tr, to_col: tc }),
  setupDone: (id: string) => post<MatchView>(`/matches/${id}/setup/done`),
  resign: (id: string) => post<MatchView>(`/matches/${id}/resign`),
  /** 始まる前に取りやめる（もう始まっていたら 409。投了にはしない） */
  abort: (id: string) => post<MatchView>(`/matches/${id}/abort`),
};

/** 残り時間の表示（例: 9:05） */
export function formatClock(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
