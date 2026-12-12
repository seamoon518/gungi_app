/**
 * 形勢解析の結果の扱い（解析そのものはバックエンドの backend/logic/analysis.py）。
 *
 * - AI がすすめる手の説明文（describeToken）: 棋譜の 1 手の形と局面から作る（backend/logic/replay.py の _describe と同じ文）
 * - ブラウザに保存する形（StoredAnalysis）: 局面ごとの結果を短い文字列にまとめる（棋譜 1 局で数 KB 以内）
 */
import { AnalysisMode, AnalysisResult, Cell, KifuMeta, Player } from "@/types/game";
import { THINK_SECONDS } from "@/lib/characters";

/** 解析の版（backend/logic/analysis.py の VERSION）。違う版で保存した結果は使わない */
export const ANALYSIS_VERSION = 2;

/**
 * 解析の種類ごとの読みの時間（秒。backend/logic/analysis.py の MODES）。待ち時間の目安と説明に使う。
 * scan = 全局面を 1 局面ずつ読む時間、verify = 悪手の候補を確かめ直す時間、verifyBudget = 確かめ直しの時間の上限
 */
export const ANALYSIS_MODES: Record<AnalysisMode, { scan: number; verify: number; verifyBudget: number }> = {
  normal: { scan: 0.5, verify: 3, verifyBudget: 60 },
  deep: { scan: 1.5, verify: 8, verifyBudget: 200 },
};

/**
 * 解析の待ち時間の目安（例: 約40秒・約2分）。positions = 読む局面の数。
 * verifying = 悪手の印を付ける側がいる（確かめ直しは上限の半分ほどかかる見込みで足す）
 */
export function analysisWaitLabel(positions: number, mode: AnalysisMode, verifying = true): string {
  const m = ANALYSIS_MODES[mode];
  const sec = positions * m.scan + (verifying ? m.verifyBudget / 2 : 0);
  return sec < 60 ? `約${Math.max(10, Math.ceil(sec / 10) * 10)}秒` : `約${Math.round(sec / 60)}分`;
}

/**
 * その側の手に悪手・疑問手の印を付けられるか（backend の judged_sides と同じ決め方）。
 * 確かめ直しの読みより長く考えて指したコムギ（上級AI）の手には付けない
 */
export function isJudged(meta: Pick<KifuMeta, "mode" | "black" | "white" | "think_factor">, side: Player, mode: AnalysisMode): boolean {
  const p = side === "black" ? meta.black : meta.white;
  if (p !== "hard") return true;
  const think = THINK_SECONDS.hard * (meta.mode === "ai_vs_ai" ? meta.think_factor ?? 1 : 1);
  return think <= ANALYSIS_MODES[mode].verify;
}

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

/**
 * 1 手の説明文（backend/logic/replay.py の _describe と同じ文）。board は指す前の局面、side は指す側。
 * 将棋の棋譜と同じく「移動先の座標＋駒」で書き、移動元は書かない。座標は 列-行-段（段 = 指したあと、その駒が下から何段目か）。
 * 例: 黒 5-5-1大 / 黒 5-5-1大 取り / 白 4-4-2槍 ツケ / 黒 7-4-1馬 新
 */
export function describeToken(token: string, board: Cell[][], side: Player): string {
  const who = SIDE[side];
  const d = (k: number) => Number(token[k]);
  const kind = token[0];
  if ("mtb".includes(kind)) {
    const [fr, fc, tr, tc] = [d(1), d(2), d(3), d(4)];
    const src = board[fr]?.[fc]?.stack ?? [];
    const dst = board[tr]?.[tc]?.stack ?? [];
    const piece = src.length ? src[src.length - 1].type : "?";
    // 取るときは上に重なった敵駒がすべて除かれ、その下の自駒の上に乗る
    const capture = kind === "m" && dst.length > 0 && dst[dst.length - 1].owner !== side;
    let below = dst.length;
    if (capture) while (below > 0 && dst[below - 1].owner !== side) below--;
    const head = `${who} ${square(tr, tc)}-${below + 1}${piece}`;
    if (kind === "b") return `${head} 寝返り（${dst[d(5)]?.type ?? "?"}）`;
    if (kind === "t") return `${head} ツケ`;
    if (!dst.length) return head;
    return dst[dst.length - 1].owner !== side ? `${head} 取り` : `${head} ツケ`;
  }
  if (kind === "a" || kind === "s") {
    const tier = (board[d(2)]?.[d(3)]?.stack.length ?? 0) + 1;
    return `${who} ${square(d(2), d(3))}-${tier}${PIECE_BY_CODE[token[1]] ?? "?"} ${kind === "a" ? "新" : "配置"}`;
  }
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
  mode?: "deep";   // じっくり解析の結果（ふつうの解析なら書かない）
  nj?: string;     // 悪手の印を付けなかった側: b=黒 w=白（両方なら bw。なければ書かない）
}

/** 解析の結果のまとまり（画面で使う形） */
export interface AnalysisSet {
  results: AnalysisResult[];
  mode: AnalysisMode;
  unjudged: Player[];   // 悪手の印を付けなかった側（解析より長く考えたコムギ）
}

export function encodeAnalysis(a: AnalysisSet): StoredAnalysis {
  const { results } = a;
  const out: StoredAnalysis = {
    v: ANALYSIS_VERSION,
    wr: results.map(r => (r.wr == null ? "" : String(Math.round(r.wr * 1000)))).join(","),
    best: results.map(r => r.best ?? "").join(","),
    judge: results.map(r => (r.judge === "bad" ? "b" : r.judge === "dubious" ? "d" : ".")).join(""),
    mate: results.map(r => (r.mate === "black" ? "B" : r.mate === "white" ? "W" : ".")).join(""),
  };
  if (a.mode === "deep") out.mode = "deep";
  const nj = a.unjudged.map(s => (s === "black" ? "b" : "w")).sort().join("");
  if (nj) out.nj = nj;
  return out;
}

/** 保存した形から結果に戻す。版が違う・壊れているときは null */
export function decodeAnalysis(s: StoredAnalysis | undefined, total: number): AnalysisSet | null {
  if (!s || s.v !== ANALYSIS_VERSION) return null;
  const wr = s.wr.split(",");
  const best = s.best.split(",");
  if (wr.length !== total || best.length !== total || s.judge.length !== total || s.mate.length !== total) return null;
  const results: AnalysisResult[] = wr.map((w, i) => ({
    i,
    wr: w === "" ? null : Number(w) / 1000,
    best: best[i] || null,
    mate: s.mate[i] === "B" ? "black" : s.mate[i] === "W" ? "white" : null,
    judge: s.judge[i] === "b" ? "bad" : s.judge[i] === "d" ? "dubious" : null,
  }));
  const unjudged: Player[] = [];
  if (s.nj?.includes("b")) unjudged.push("black");
  if (s.nj?.includes("w")) unjudged.push("white");
  return { results, mode: s.mode === "deep" ? "deep" : "normal", unjudged };
}
