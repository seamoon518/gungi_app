import { AiDifficulty, ThinkFactor } from "@/types/game";

// AIの強さ: 対戦相手の名前・強さの目安・終局時のセリフ（win = AI が勝った時、lose = AI が負けた時）
// ※ 原作セリフを含む。一般公開前に差し替えること
export const DIFF_INFO: Record<AiDifficulty, { name: string; strength: string; win: string; lose: string }> = {
  easy: {
    name: "ゴン", strength: "弱い",
    win:  "へへっ、くじら島で習ったんだ！",
    lose: "もう一局だ。もう次で終わってもいい……だからありったけを",
  },
  normal: {
    name: "メルエム", strength: "ふつう",
    win:  "天晴れだ。余をここまで手こずらせたこと、褒めてつかわす",
    lose: "……もう一局だ",
  },
  hard: {
    name: "コムギ", strength: "強い",
    win:  "さあ、もう一局。負けた方からですよ",
    lose: "ワダすは きっと この日のために生まれて来ますた…！",
  },
};

export const DIFF_LABEL: Record<AiDifficulty, string> = {
  easy:   `${DIFF_INFO.easy.name}（${DIFF_INFO.easy.strength}）`,
  normal: `${DIFF_INFO.normal.name}（${DIFF_INFO.normal.strength}）`,
  hard:   `${DIFF_INFO.hard.name}（${DIFF_INFO.hard.strength}）`,
};

/**
 * 1 手の思考時間（秒）の上限。表示（AI同士の「じっくり」の目安）だけに使う。
 * 実際の値は backend/logic/ai/engine.py の _DIFFICULTY_PARAMS（time_limit）。変えたらここも合わせる
 */
export const THINK_SECONDS: Record<AiDifficulty, number> = { easy: 1, normal: 3, hard: 5 };

/** AI同士の思考時間の選択肢 */
export const THINK_OPTIONS: { factor: ThinkFactor; label: string; desc: string }[] = [
  { factor: 1, label: "標準", desc: "いつもの速さ" },
  { factor: 3, label: "じっくり", desc: "3倍考える" },
  { factor: 6, label: "とことん", desc: "6倍考える" },
];

/** 思考時間の倍率の名前（標準なら null） */
export function thinkLabel(factor: number | null | undefined): string | null {
  if (!factor || factor === 1) return null;
  return THINK_OPTIONS.find(o => o.factor === factor)?.label ?? `思考時間×${factor}`;
}
