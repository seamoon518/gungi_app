/**
 * オンライン対戦の成績（この端末の localStorage に保存する。プロフィール画面に出す）。
 *
 * - 対局画面に届いた状態（MatchView）を noteMatch に渡す。終わっていない対局は「指している対局」として覚え、
 *   終わったら勝ち・負け・引き分けを記録する。不成立（aborted）は数えない。
 * - 結果を見ずに画面を閉じた対局は、次にプロフィール・オンライン対戦を開いたときに resolvePendingMatches で
 *   サーバーに問い合わせて記録する（サーバーは終局した対局を 30 分残す。それを過ぎた・再起動で消えたものは数えない）。
 *   保存した棋譜（棋譜の一覧）も、そのとき終局の形にする。
 * - 端末・ブラウザごとの成績になる（レーティングはサーバーが別に数える: lib/rating.ts）。
 */

import { EndReason, GameLevel, Player } from "@/types/game";
import { keepGameKifu } from "@/lib/kifu";
import { MatchView, OnlineError, online } from "@/lib/online";

const RECORD_KEY = "gungi:onlineRecord";
const RECENT_MAX = 50;    // 最近の対局を残す数（合計は totals で数えるので、古いものを消しても変わらない）
const PENDING_MAX = 20;

export type OnlineResult = "win" | "loss" | "draw";
export type MatchKind = MatchView["kind"];

export interface OnlineRecordEntry {
  id: string;              // 対局 ID（同じ対局を 2 回数えないため）
  at: number;              // 記録した時刻（ミリ秒）
  result: OnlineResult;
  kind: MatchKind;
  level: GameLevel;
  you: Player;
  opponent: string;        // 相手の名前
  reason: EndReason | null;
  moves: number | null;    // 手数（初期配置を除く）
}

export type Tally = Record<OnlineResult, number>;

export interface OnlineRecord {
  v: 1;
  totals: Record<MatchKind, Tally>;
  recent: OnlineRecordEntry[];   // 新しい順
  pending: string[];             // 指している（結果をまだ記録していない）対局の ID
}

const emptyTally = (): Tally => ({ win: 0, loss: 0, draw: 0 });
const emptyRecord = (): OnlineRecord => ({ v: 1, totals: { random: emptyTally(), room: emptyTally() }, recent: [], pending: [] });
const EMPTY: OnlineRecord = emptyRecord();

// ── 読み書き ────────────────────────────────────────────────────────────────

let cachedRaw: string | null = null;
let cached: OnlineRecord = EMPTY;

function parse(raw: string | null): OnlineRecord {
  if (!raw) return EMPTY;
  try {
    const r = JSON.parse(raw) as Partial<OnlineRecord>;
    if (r?.v !== 1 || !r.totals || !Array.isArray(r.recent) || !Array.isArray(r.pending)) return EMPTY;
    const tally = (t: Partial<Tally> | undefined): Tally => ({ win: t?.win ?? 0, loss: t?.loss ?? 0, draw: t?.draw ?? 0 });
    return { v: 1, totals: { random: tally(r.totals.random), room: tally(r.totals.room) }, recent: r.recent, pending: r.pending };
  } catch {
    return EMPTY;
  }
}

/** 今の成績（useSyncExternalStore 用に、変わっていなければ同じものを返す） */
export function getOnlineRecord(): OnlineRecord {
  let raw: string | null = null;
  try { raw = localStorage.getItem(RECORD_KEY); } catch { /* 読めない: 空のまま */ }
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cached = parse(raw);
  }
  return cached;
}

export function getServerOnlineRecord(): OnlineRecord {
  return EMPTY;
}

const listeners = new Set<() => void>();

export function subscribeOnlineRecord(callback: () => void): () => void {
  listeners.add(callback);
  window.addEventListener("storage", callback);   // 別のタブで変わったとき
  return () => {
    listeners.delete(callback);
    window.removeEventListener("storage", callback);
  };
}

function save(r: OnlineRecord): void {
  try {
    localStorage.setItem(RECORD_KEY, JSON.stringify(r));
  } catch {
    return;   // プライベートモードなどで保存できない
  }
  listeners.forEach(fn => fn());
}

// ── 記録する ────────────────────────────────────────────────────────────────

/** 対局画面に届いた状態を記録に反映する（終わっていなければ覚えておき、終わっていれば結果を足す） */
export function noteMatch(v: MatchView): void {
  const r = getOnlineRecord();
  const id = v.match_id;
  const s = v.state;
  if (!s.game_over) {
    if (!r.pending.includes(id)) save({ ...r, pending: [id, ...r.pending].slice(0, PENDING_MAX) });
    return;
  }
  const pending = r.pending.filter(p => p !== id);
  if (s.end_reason === "aborted" || r.recent.some(e => e.id === id)) {
    if (pending.length !== r.pending.length) save({ ...r, pending });
    return;
  }
  const result: OnlineResult = !s.winner ? "draw" : s.winner === v.you ? "win" : "loss";
  const opponent = v.you === "black" ? "white" : "black";
  const entry: OnlineRecordEntry = {
    id, at: Date.now(), result, kind: v.kind, level: s.level, you: v.you,
    opponent: v.players[opponent].name, reason: s.end_reason ?? null, moves: s.kifu?.moves ?? null,
  };
  const totals = { ...r.totals, [v.kind]: { ...r.totals[v.kind], [result]: r.totals[v.kind][result] + 1 } };
  save({ v: 1, totals, recent: [entry, ...r.recent].slice(0, RECENT_MAX), pending });
}

let resolving: Promise<void> | null = null;

/** 結果を見ないまま離れた対局を、サーバーに問い合わせて記録する（続いている対局はそのまま覚えておく） */
export function resolvePendingMatches(): Promise<void> {
  resolving ??= (async () => {
    try {
      for (const id of getOnlineRecord().pending) {
        try {
          const v = await online.match(id);
          noteMatch(v);
          // 棋譜の一覧も終局の形にする（途中までの棋譜で残っているため）
          if (v.state.game_over && v.state.kifu) keepGameKifu(id, v.state.kifu);
        } catch (e) {
          // もうサーバーにない（終わってから時間がたった・再起動）: 結果がわからないので数えない
          if (e instanceof OnlineError && (e.status === 404 || e.status === 403)) {
            const r = getOnlineRecord();
            save({ ...r, pending: r.pending.filter(p => p !== id) });
          }
          // 通信できない: 次に開いたときにもう一度
        }
      }
    } finally {
      resolving = null;
    }
  })();
  return resolving;
}

/** 成績を消す（指している対局は覚えたまま） */
export function clearOnlineRecord(): void {
  save({ ...emptyRecord(), pending: getOnlineRecord().pending });
}

// ── 集計 ────────────────────────────────────────────────────────────────────

export interface OnlineSummary extends Tally {
  games: number;
  rate: number | null;   // 勝率（%。引き分けを除く）
}

export function summarize(t: Tally): OnlineSummary {
  const games = t.win + t.loss + t.draw;
  const decided = t.win + t.loss;
  return { ...t, games, rate: decided ? Math.round((t.win / decided) * 100) : null };
}

export function totalOf(r: OnlineRecord): OnlineSummary {
  const { random, room } = r.totals;
  return summarize({ win: random.win + room.win, loss: random.loss + room.loss, draw: random.draw + room.draw });
}
