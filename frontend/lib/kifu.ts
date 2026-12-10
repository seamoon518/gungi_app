/**
 * 棋譜の保存（このブラウザの localStorage）と共有リンク。
 *
 * 棋譜そのものはバックエンドが作る 1 本の文字列（形式は backend/logic/kifu.py）。
 * フロントは中身を解釈せず、保存・共有するだけ。再生はバックエンドの /game/replay で局面に戻す。
 */
import { GameLevel, GameMode, KifuMeta, KifuPlayer, KifuResponse, Player } from "@/types/game";
import { DIFF_INFO } from "@/lib/characters";

export interface SavedKifu {
  id: string;          // 対局ID（共有リンクから保存したものは棋譜の文字列）
  kifu: string;
  savedAt: string;     // ISO 8601
  meta: KifuMeta;
}

const STORAGE_KEY = "gungi:kifu";
/** 保存しておく棋譜の数（古いものから消える）。1 局あたり数 KB なので容量の心配はない */
export const MAX_SAVED_KIFU = 50;

export function loadSavedKifu(): SavedKifu[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter(e => e && typeof e.kifu === "string" && e.meta) : [];
  } catch {
    return [];   // プライベートモード等で使えない・壊れている場合は空として扱う
  }
}

function writeSaved(list: SavedKifu[]): boolean {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
    return true;
  } catch {
    return false;
  }
}

export function metaOf(k: KifuResponse): KifuMeta {
  const { level, mode, black, white, finished, winner, end_reason, plies, moves, think_factor } = k;
  return { level, mode, black, white, finished, winner, end_reason, plies, moves, think_factor };
}

/** 棋譜を保存する（同じ対局・同じ棋譜は上書きして先頭へ）。保存できたら true */
export function saveKifu(id: string, k: KifuResponse): boolean {
  const entry: SavedKifu = { id, kifu: k.kifu, savedAt: new Date().toISOString(), meta: metaOf(k) };
  const rest = loadSavedKifu().filter(e => e.id !== id && e.kifu !== k.kifu);
  return writeSaved([entry, ...rest].slice(0, MAX_SAVED_KIFU));
}

export function deleteSavedKifu(id: string): SavedKifu[] {
  const list = loadSavedKifu().filter(e => e.id !== id);
  writeSaved(list);
  return list;
}

export function isKifuSaved(kifu: string): boolean {
  return loadSavedKifu().some(e => e.kifu === kifu);
}

/** 途中でやめた対局を残すのに必要な手数（数手で投げ出した対局で一覧が埋まらないように） */
export const MIN_UNFINISHED_MOVES = 10;

/**
 * 対局中・終局後に、ここまでの棋譜をこのブラウザに残す（1 手ごとに呼ぶ。同じ対局は上書き）。
 * 終局した対局は 1 手でもあれば、途中の対局は MIN_UNFINISHED_MOVES 手を超えたら残す。
 * こうしておけば、観戦の途中で閉じた対局やサーバーの再起動で消えた対局も、最後に届いた局面まで振り返れる
 */
export function keepGameKifu(gameId: string, k: KifuResponse): void {
  const worth = k.finished ? k.plies > 0 : k.moves >= MIN_UNFINISHED_MOVES;
  if (worth && !isKifuSaved(k.kifu)) saveKifu(gameId, k);
}

// ── 共有リンク ────────────────────────────────────────────────────────────────
// 共有リンクは `?k=<棋譜の共有用の短い形>`（バックエンドの logic/kifu.py の pack）。
// 英数字と - _ だけで、# も使わないので、LINE などのアプリに貼っても途中で切れたり書き換えられたりしない。
// 以前の `#kifu=<棋譜>` のリンクも開ける。

const QUERY_KEY = "k";
const LEGACY_HASH_PREFIX = "#kifu=";

/** 共有リンクの URL（share: 再生 API が返す共有用の短い形） */
export function kifuShareUrl(share: string): string {
  return `${window.location.origin}${window.location.pathname}?${QUERY_KEY}=${share}`;
}

/** URL（location.search + location.hash）から共有された棋譜を取り出す（なければ null） */
export function sharedKifuFrom(searchAndHash: string): string | null {
  const hashAt = searchAndHash.indexOf("#");
  const search = hashAt >= 0 ? searchAndHash.slice(0, hashAt) : searchAndHash;
  const hash = hashAt >= 0 ? searchAndHash.slice(hashAt) : "";
  try {
    const k = new URLSearchParams(search).get(QUERY_KEY)?.trim();
    if (k) return k;
    if (hash.startsWith(LEGACY_HASH_PREFIX)) return decodeURIComponent(hash.slice(LEGACY_HASH_PREFIX.length)).trim() || null;
  } catch {
    /* 壊れた URL は共有リンクとして扱わない */
  }
  return null;
}

/** URL の変化を購読する（useSyncExternalStore 用） */
export function subscribeLocation(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  window.addEventListener("popstate", onChange);
  return () => {
    window.removeEventListener("hashchange", onChange);
    window.removeEventListener("popstate", onChange);
  };
}
export const getLocation = () => window.location.search + window.location.hash;
export const getServerLocation = () => "";

/** 共有リンクの部分を URL から消す（棋譜画面を閉じた後に再読み込みしても棋譜画面に戻らないように） */
export function clearSharedKifu() {
  if (sharedKifuFrom(getLocation())) {
    history.replaceState(null, "", window.location.pathname);
    // replaceState では hashchange / popstate が起きないので、購読している画面に知らせる
    window.dispatchEvent(new Event("popstate"));
  }
}

// ── 表示用の文言 ──────────────────────────────────────────────────────────────

export const LEVEL_LABEL: Record<GameLevel, string> = {
  nyumon: "入門編", shokyuu: "初級編", chukyuu: "中級編", joukyuu: "上級編",
};

export const MODE_LABEL: Record<GameMode, string> = {
  pvp: "プレイヤー同士", ai: "AI対戦", ai_vs_ai: "AI同士",
};

const SIDE_LABEL: Record<Player, string> = { black: "黒", white: "白" };

const END_REASON_LABEL: Record<string, string> = {
  sui: "帥を取った",
  resign: "投了",
  sennichite: "千日手",
  move_limit: "手数上限",
  no_moves: "指せる手がない",
};

export function playerName(p: KifuPlayer): string {
  return p === "human" ? "プレイヤー" : DIFF_INFO[p].name;
}

/** 例: 黒 コムギ vs 白 メルエム */
export function matchTitle(meta: KifuMeta): string {
  return `黒 ${playerName(meta.black)} vs 白 ${playerName(meta.white)}`;
}

/** 例: 黒の勝ち（帥を取った） / 引き分け（千日手） / 途中まで（終局していない対局） */
export function resultLabel(meta: Pick<KifuMeta, "finished" | "winner" | "end_reason">): string {
  if (!meta.finished) return "途中まで";
  const reason = meta.end_reason ? END_REASON_LABEL[meta.end_reason] ?? "" : "";
  const head = meta.winner ? `${SIDE_LABEL[meta.winner]}の勝ち` : "引き分け";
  return reason ? `${head}（${reason}）` : head;
}
