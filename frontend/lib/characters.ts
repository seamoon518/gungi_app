import { AiDifficulty } from "@/types/game";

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
