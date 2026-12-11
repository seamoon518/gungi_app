/**
 * 形勢解析の結果の扱い（解析そのものはバックエンドの backend/logic/analysis.py）。
 *
 * - AI がすすめる手の説明文（describeToken）: 棋譜の 1 手の形と局面から作る（backend/logic/replay.py の _describe と同じ文）
 * - ブラウザに保存する形（StoredAnalysis）: 局面ごとの結果を短い文字列にまとめる（棋譜 1 局で数 KB 以内）
 */
import { AnalysisResult, Cell, Player } from "@/types/game";

/** 解析の版（backend/logic/analysis.py の VERSION）。違う版で保存した結果は使わない */
export const ANALYSIS_VERSION = 1;

/** 1 局面あたりの解析の時間（秒。backend の ANALYSIS_TIME）。待ち時間の目安を出すのに使う */
export const SECONDS_PER_POSITION = 0.5;

const PIECE_BY_CODE: Record<string, string> = {
  K: "帥", T: "大", C: "中", S: "小", M: "侍", Y: "槍", U: "馬",
  N: "忍", F: "砦", H: "兵", O: "砲", Z: "筒", A: "弓", B: "謀",
};
const SIDE: Record<Player, string> = { black: "黒", white: "白" };

const square = (r: number, c: number) => `${c + 1}-${r + 1}`;

// 1 手の長さ（先頭の文字で決まる。backend/logic/kifu.py の TOKEN_LENGTHS）
const TOKEN_LENGTHS: Record<string, number> = { m: 5, t: 5, b: 6, a: 4, s: 4, d: 1 };

/** 棋譜の文字列（長い形）の指し手を 1 手ずつに分ける。i 番目の手で再生の局面 i → i+1 に進む */
export function kifuTokens(kifu: string): string[] {
  const moves = kifu.split(".").pop() ?? "";
  const out: string[] = [];
  for (let k = 0; k < moves.length;) {
    const len = TOKEN_LENGTHS[moves[k]];
    if (!len) break;
    out.push(moves.slice(k, k + len));
    k += len;
  }
  return out;
}

/** 1 手の移動元・移動先（新は移動先だけ）。盤に印を付けるのに使う */
export function tokenSquares(token: string): [number, number][] {
  const d = (k: number) => Number(token[k]);
  if ("mtb".includes(token[0])) return [[d(1), d(2)], [d(3), d(4)]];
  if ("as".includes(token[0])) return [[d(2), d(3)]];
  return [];
}

/** 1 手の説明文（例: 黒 大 5-7→5-5 取る）。board は指す前の局面、side は指す側 */
export function describeToken(token: string, board: Cell[][], side: Player): string {
  const who = SIDE[side];
  const d = (k: number) => Number(token[k]);
  const kind = token[0];
  if ("mtb".includes(kind)) {
    const [fr, fc, tr, tc] = [d(1), d(2), d(3), d(4)];
    const src = board[fr]?.[fc]?.stack ?? [];
    const dst = board[tr]?.[tc]?.stack ?? [];
    const piece = src.length ? src[src.length - 1].type : "?";
    const route = `${square(fr, fc)}→${square(tr, tc)}`;
    if (kind === "b") {
      const target = dst[d(5)]?.type ?? "?";
      return `${who} ${piece} ${route} 謀る（${target}を寝返らせる）`;
    }
    if (kind === "t") return `${who} ${piece} ${route} ツケる`;
    if (!dst.length) return `${who} ${piece} ${route}`;
    return dst[dst.length - 1].owner !== side ? `${who} ${piece} ${route} 取る` : `${who} ${piece} ${route} ツケる`;
  }
  if (kind === "a") return `${who} 新 ${PIECE_BY_CODE[token[1]] ?? "?"} → ${square(d(2), d(3))}`;
  if (kind === "s") return `${who} 配置 ${PIECE_BY_CODE[token[1]] ?? "?"} → ${square(d(2), d(3))}`;
  return `${who} 済（配置を終える）`;
}

/** 勝率の表示（0〜1 → 「63%」）。四捨五入で 0% や 100% になるのは、本当に決まったときだけにする */
export function pct(wr: number): string {
  const p = Math.round(wr * 100);
  if (p <= 0 && wr > 0) return "1%";
  if (p >= 100 && wr < 1) return "99%";
  return `${p}%`;
}

export const JUDGE_LABEL = { bad: "悪手", dubious: "疑問手" } as const;

// ── ブラウザに保存する形 ──────────────────────────────────────────────────────

/** 局面ごとの結果を短くまとめたもの（SavedKifu.analysis） */
export interface StoredAnalysis {
  v: number;       // 解析の版
  wr: string;      // 黒の勝率の千分率をカンマ区切り（初期配置の途中は空）
  best: string;    // すすめる手をカンマ区切り（ない局面は空）
  judge: string;   // 1 局面 1 文字: b=悪手 d=疑問手 .=なし
  mate: string;    // 1 局面 1 文字: B / W = 黒・白が帥を取り切る読み .=なし
}

export function encodeAnalysis(results: AnalysisResult[]): StoredAnalysis {
  return {
    v: ANALYSIS_VERSION,
    wr: results.map(r => (r.wr == null ? "" : String(Math.round(r.wr * 1000)))).join(","),
    best: results.map(r => r.best ?? "").join(","),
    judge: results.map(r => (r.judge === "bad" ? "b" : r.judge === "dubious" ? "d" : ".")).join(""),
    mate: results.map(r => (r.mate === "black" ? "B" : r.mate === "white" ? "W" : ".")).join(""),
  };
}

/** 保存した形から結果に戻す。版が違う・壊れているときは null */
export function decodeAnalysis(s: StoredAnalysis | undefined, total: number): AnalysisResult[] | null {
  if (!s || s.v !== ANALYSIS_VERSION) return null;
  const wr = s.wr.split(",");
  const best = s.best.split(",");
  if (wr.length !== total || best.length !== total || s.judge.length !== total || s.mate.length !== total) return null;
  return wr.map((w, i) => ({
    i,
    wr: w === "" ? null : Number(w) / 1000,
    best: best[i] || null,
    mate: s.mate[i] === "B" ? "black" : s.mate[i] === "W" ? "white" : null,
    judge: s.judge[i] === "b" ? "bad" : s.judge[i] === "d" ? "dubious" : null,
  }));
}
