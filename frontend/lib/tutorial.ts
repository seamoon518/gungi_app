/**
 * チュートリアル（入門編・3〜5分）
 *
 * 1 ステップ = 1 つの局面 + 1 手の課題。黒（あなた）の手番から始まり、
 * 1 手指した結果を check() で判定する。外れたら同じ局面からやり直す。
 * 座標は [row, col]（row 0 = 白の奥 / row 8 = 黒の奥、黒は row が小さくなる方向が前）。
 */
import { GameState, PieceType, Player } from "@/types/game";

export interface TutorialPiece {
  row: number;
  col: number;
  owner: Player;
  type: PieceType;
}

export interface TutorialStep {
  title: string;
  lead: string;        // ルールの説明
  task: string;        // この手でやること
  success: string;     // できたときのひとこと
  retryNote: string;   // 違う手を指したときの案内
  pieces: TutorialPiece[];   // 同じマスに複数あれば先のものが下の段
  handBlack?: PieceType[];
  hint: {
    from?: [number, number];   // 最初にタップする駒
    to?: [number, number];     // 駒を選んだあとに動かす先
    hand?: PieceType;          // タップする手駒
  };
  check: (s: GameState) => boolean;
}

const B = (row: number, col: number, type: PieceType): TutorialPiece => ({ row, col, owner: "black", type });
const W = (row: number, col: number, type: PieceType): TutorialPiece => ({ row, col, owner: "white", type });

const top = (s: GameState, r: number, c: number) => {
  const st = s.board[r][c].stack;
  return { height: st.length, piece: st[st.length - 1] };
};
const movedFrom = (s: GameState, r: number, c: number) =>
  s.last_move?.from_row === r && s.last_move?.from_col === c;

export const TUTORIAL_STEPS: TutorialStep[] = [
  {
    title: "駒を動かそう",
    lead: "軍儀は、相手の「帥（スイ）」を取ったら勝ちのゲームです。あなたは下側の黒。1回に1手ずつ指します。",
    task: "「侍」をタップして、緑に光ったマスのどこかへ動かそう。",
    success: "いいね！ 駒ごとに動ける方向が違います。迷ったら駒をタップして、光るマスを見ればOKです。",
    retryNote: "今回は「侍」を動かしてみよう。",
    pieces: [B(8, 4, "帥"), W(0, 4, "帥"), B(6, 4, "侍")],
    hint: { from: [6, 4] },
    check: (s) => movedFrom(s, 6, 4),
  },
  {
    title: "相手の駒を取ろう",
    lead: "相手（白）の駒がいるマスへ動くと、その駒を取れます。取った駒は盤から消えます（将棋と違って自分の駒にはなりません）。",
    task: "「侍」で白の「兵」を取ろう。「取る」か「ツケる」か聞かれたら「取る」を選んでね。",
    success: "取れた！ 次は軍儀ならではのルール「ツケ」です。",
    retryNote: "白の「兵」のマスへ動いて、「取る」を選んでみよう。",
    pieces: [B(8, 4, "帥"), W(0, 4, "帥"), B(5, 4, "侍"), W(4, 5, "兵")],
    hint: { from: [5, 4], to: [4, 5] },
    check: (s) => {
      const t = top(s, 4, 5);
      return t.height === 1 && t.piece?.owner === "black";
    },
  },
  {
    title: "ツケ：駒を重ねよう",
    lead: "軍儀では、駒の上に駒を重ねられます。これを「ツケ」と言います（入門編は2段まで）。",
    task: "「兵」を、すぐ前にいる自分の「砦」の上へ動かして重ねよう。",
    success: "重なった！ 青い輪と小さな「2」が2段の目印です。動かせるのは一番上の駒だけ。",
    retryNote: "「兵」を前の「砦」の上に動かしてみよう。",
    pieces: [B(8, 4, "帥"), W(0, 4, "帥"), B(5, 4, "砦"), B(6, 4, "兵")],
    hint: { from: [6, 4], to: [5, 4] },
    check: (s) => {
      const t = top(s, 5, 4);
      return t.height === 2 && t.piece?.type === "兵";
    },
  },
  {
    title: "重ねると強くなる",
    lead: "重なって高くなった駒は、動ける範囲が広がります。",
    task: "2段になった「兵」をタップ。2マス先まで光るので、2マス前へ動かそう。",
    success: "高い駒ほど遠くまで動けます。しかも、自分より低い駒には取られません。",
    retryNote: "光っているマスのうち、2マス前へ動かしてみよう。",
    pieces: [B(8, 4, "帥"), W(0, 4, "帥"), B(5, 4, "砦"), B(5, 4, "兵")],
    hint: { from: [5, 4], to: [3, 4] },
    check: (s) => movedFrom(s, 5, 4) && s.last_move?.to_row === 3 && s.last_move?.to_col === 4,
  },
  {
    title: "新（あらた）：手駒を打とう",
    lead: "盤の外にある「手駒」を、盤に打つこともできます。これを「新（あらた）」と言います。",
    task: "下の手駒から「槍」をタップして、紫に光ったマスのどこかに打とう。",
    success: "打てた！ 手駒は、自分の一番前にいる駒より前には打てません。光るマスを見れば大丈夫。",
    retryNote: "手駒の「槍」をタップして、盤に打ってみよう。",
    pieces: [B(8, 4, "帥"), W(0, 4, "帥"), B(5, 4, "兵"), B(6, 2, "砦"), B(6, 6, "砦")],
    handBlack: ["槍", "馬"],
    hint: { hand: "槍" },
    check: (s) => !s.hand_pieces.black.some((p) => p.type === "槍"),
  },
  {
    title: "帥を取って勝とう",
    lead: "相手の「帥（スイ）」を取れば勝ちです。自分の帥は取られないように守りましょう。",
    task: "「大」で白の「帥」を取ろう。",
    success: "勝ち！ これで軍儀の基本はバッチリです。あとは対局しながら覚えていきましょう。",
    retryNote: "「大」で白の「帥」を取ってみよう。",
    pieces: [B(8, 4, "帥"), W(2, 4, "帥"), W(2, 2, "兵"), W(2, 6, "兵"), B(6, 4, "大")],
    hint: { from: [6, 4], to: [2, 4] },
    check: (s) => s.game_over && s.winner === "black",
  },
];
