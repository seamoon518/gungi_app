/**
 * オンライン対戦のレーティングの見せ方（計算はサーバーの online/rating.py）。
 *
 * - レーティングは 1500 から。ランダム対局の勝ち負けで動く（部屋の対局は動かない）。相手を選ぶのに使う
 * - 段級（rankLabel）はみんな 15級から。級はランダム対局の勝ち数で上がり、負けても下がらない（KYU_WINS）。
 *   1級になったら段はレーティングで決まる: 1600 で初段、100 ごとに昇段（2400 以上は九段）。レーティングが下がれば降段する
 *   （レーティングは参加者の平均が 1500 のまわりに集まるので、級までレーティングで決めると、半分の人が 15級から動けない）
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

// 級に上がるのに要る勝ち数（i 番目が (15 − i) 級）。10級までは 1 勝ごと、5級までは 2 勝ごと、1級までは 3 勝ごと
export const KYU_WINS = [0, 1, 2, 3, 4, 5, 7, 9, 11, 13, 15, 18, 21, 24, 27];
export const DAN_RATING = 1600;   // 1級の人が初段になるレーティング（ここから 100 ごとに昇段）

export type RankInput = Pick<PlayerRating, "rating" | "wins">;

/** 段級の順番（0 = 15級 … 14 = 1級、15 = 初段 … 23 = 九段） */
export function rankIndex({ rating, wins }: RankInput): number {
  let k = 0;
  while (k + 1 < KYU_WINS.length && wins >= KYU_WINS[k + 1]) k++;
  const r = Math.round(rating);
  if (k < KYU_WINS.length - 1 || r < DAN_RATING) return k;
  return KYU_WINS.length - 1 + Math.min(9, Math.floor((r - DAN_RATING) / 100) + 1);
}

/** 段級（例: 15級・1級・初段・三段） */
export function rankLabel(r: RankInput): string {
  const k = rankIndex(r);
  return k < KYU_WINS.length ? `${KYU_WINS.length - k}級` : `${DAN[k - KYU_WINS.length + 1]}段`;
}

/** 次の級まであと何勝か（1級・段なら null） */
export function winsToNextKyu({ wins }: RankInput): number | null {
  const next = KYU_WINS.find(w => w > wins);
  return next === undefined ? null : next - wins;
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
