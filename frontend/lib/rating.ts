/**
 * オンライン対戦のレーティングの見せ方（計算はサーバーの online/rating.py）。
 *
 * - レーティングは 1500 から。ランダム対局の勝ち負けで動く（部屋の対局は動かない）
 * - 段級は 100 ごと: 1500〜1599 が 1級、1600 で初段 … 2400 以上は九段。1400〜1499 が 2級 … 699 以下は 10級
 */

export interface PlayerRating {
  rating: number;
  games: number;
  wins: number;
  losses: number;
  draws: number;
}

export interface RatingChange {
  before: number;
  after: number;
  delta: number;
}

export interface MyRating extends PlayerRating {
  pool: string;
  persistent: boolean;   // サーバーがデータベースに残しているか（false: サーバーを入れ直すと 1500 に戻る）
}

const DAN = ["", "初", "二", "三", "四", "五", "六", "七", "八", "九"];

/** 段級（例: 1級・初段・三段） */
export function rankLabel(rating: number): string {
  const r = Math.round(rating);
  if (r >= 1600) return `${DAN[Math.min(9, Math.floor((r - 1600) / 100) + 1)]}段`;
  return `${Math.min(10, Math.floor((1599 - r) / 100) + 1)}級`;
}

/** 「12勝8敗」「3勝2敗1分」（まだ指していなければ「初対局」） */
export function ratingRecordText(r: PlayerRating): string {
  if (r.games === 0) return "初対局";
  return `${r.wins}勝${r.losses}敗${r.draws ? `${r.draws}分` : ""}`;
}

/** 「+12」「−8」「±0」 */
export function deltaText(d: number): string {
  return d > 0 ? `+${d}` : d < 0 ? `−${-d}` : "±0";
}
