/**
 * プロフィール（この端末の localStorage に保存する。アカウントは作らない）。今は名前だけ。
 *
 * - 名前はオンライン対戦で相手に見える（相手を探す・部屋を作る・部屋に入るときに送る）。
 * - 付けていなければ「ゲスト1234」（オンライン対戦の合言葉から決まる。バックエンドの online/core.py guest_name と同じ計算）。
 * - 名前の整え方・長さの上限もバックエンドの clean_name / NAME_MAX と同じ（最終的に整えるのはバックエンド）。
 */

import { onlineToken } from "@/lib/online";

const NAME_KEY = "gungi:profileName";
export const NAME_MAX = 10;

/** 名前を整える（改行・タブは空白に、制御文字・見えない文字は除き、空白は 1 つにまとめる）。長さは切らない */
export function cleanName(raw: string): string {
  return raw
    .replace(/\s/gu, " ")
    .replace(/\p{C}/gu, "")
    .replace(/ +/g, " ")
    .trim();
}

/** 文字数（絵文字なども 1 文字と数える。バックエンドと同じ数え方） */
export function nameLength(name: string): number {
  return [...name].length;
}

// ── 保存 ────────────────────────────────────────────────────────────────────

const listeners = new Set<() => void>();

export function subscribeProfile(callback: () => void): () => void {
  listeners.add(callback);
  window.addEventListener("storage", callback);   // 別のタブで変えたとき
  return () => {
    listeners.delete(callback);
    window.removeEventListener("storage", callback);
  };
}

/** 付けた名前（付けていなければ ""） */
export function getProfileName(): string {
  try {
    const saved = cleanName(localStorage.getItem(NAME_KEY) ?? "");
    return nameLength(saved) <= NAME_MAX ? saved : "";
  } catch {
    return "";
  }
}

/** 名前を保存する（"" なら消して「ゲスト1234」に戻す）。保存できたら true */
export function setProfileName(name: string): boolean {
  const clean = cleanName(name);
  if (nameLength(clean) > NAME_MAX) return false;
  try {
    if (clean) localStorage.setItem(NAME_KEY, clean);
    else localStorage.removeItem(NAME_KEY);
  } catch {
    return false;   // プライベートモードなどで保存できない
  }
  listeners.forEach(fn => fn());
  return true;
}

// ── 名前を付けていないときの名前 ─────────────────────────────────────────────

/** 「ゲスト1234」（オンライン対戦の合言葉の SHA-256 を 9000 で割った余り + 1000）。計算できなければ null */
export async function guestName(): Promise<string | null> {
  try {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(onlineToken()));
    let rest = 0;
    for (const byte of new Uint8Array(digest)) rest = (rest * 256 + byte) % 9000;
    return `ゲスト${rest + 1000}`;
  } catch {
    return null;   // http で開いたときなど（crypto.subtle が使えない）
  }
}
