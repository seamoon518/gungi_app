"use client";

import { useEffect } from "react";
import { Player } from "@/types/game";
import { LEVEL_LABEL } from "@/lib/kifu";
import { MatchView } from "@/lib/online";
import { PlayerRating, rankLabel, ratingRecordText } from "@/lib/rating";

interface Props {
  view: MatchView;
  durationMs: number;    // この時間で自動で閉じる（タップでもすぐ閉じる）
  onClose: () => void;
}

const SIDE_LABEL: Record<Player, string> = { black: "先手・黒", white: "後手・白" };

// 盤の目のような薄い格子（背景）
const GRID_BG = {
  backgroundImage:
    "linear-gradient(rgba(255,255,255,0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.06) 1px, transparent 1px)",
  backgroundSize: "44px 44px",
};

/** 対局者の駒（帥）を描いた丸いアイコン。黒は黒い駒、白は白い駒 */
function Avatar({ color }: { color: Player }) {
  const disk = color === "black" ? "bg-gray-900 text-white border-gray-500" : "bg-white text-gray-900 border-gray-300";
  return (
    <div className={`shrink-0 w-16 h-16 sm:w-20 sm:h-20 rounded-full border-4 shadow-xl flex items-center justify-center text-3xl sm:text-4xl font-black ${disk}`} aria-hidden>
      帥
    </div>
  );
}

function Band({ color, name, rating, isMe }: { color: Player; name: string; rating: PlayerRating | null | undefined; isMe: boolean }) {
  // 相手は上の帯（朱・右から）、自分は下の帯（藍・左から）。帯は斜めに傾け、中身はまっすぐに戻す
  const band = isMe
    ? "from-sky-500 via-blue-700 to-indigo-900 animate-vs-from-left"
    : "from-orange-500 via-red-600 to-rose-800 animate-vs-from-right";
  const pill = isMe ? "text-blue-800" : "text-red-700";
  return (
    <div className="w-full -skew-y-6 sm:-skew-y-3">
      <div
        className={`relative w-full bg-gradient-to-r ${band} border-y-4 border-white/90 shadow-2xl motion-reduce:animate-none`}
        data-testid={isMe ? "vs-me" : "vs-opponent"}
      >
        <div
          className="absolute inset-0 opacity-15 pointer-events-none"
          style={{ backgroundImage: "repeating-linear-gradient(115deg, #fff 0 2px, transparent 2px 22px)" }}
        />
        <div className={`relative skew-y-6 sm:skew-y-3 mx-auto max-w-2xl px-5 py-5 sm:py-7 flex items-center gap-4 ${isMe ? "" : "flex-row-reverse text-right"}`}>
          <Avatar color={color} />
          <div className="min-w-0 flex-1">
            <p className="text-[11px] sm:text-xs font-bold tracking-widest text-white/80">
              {isMe ? "あなた" : "対戦相手"}・{SIDE_LABEL[color]}
            </p>
            <p className="text-2xl sm:text-4xl font-black text-white truncate [text-shadow:0_2px_6px_rgba(0,0,0,0.5)]" data-testid="vs-name">
              {name}
            </p>
            {rating && (
              <div className={`mt-1 flex items-center gap-2 ${isMe ? "" : "justify-end"}`}>
                <span className={`rounded-md bg-white/95 px-2 py-0.5 text-sm sm:text-base font-black ${pill}`} data-testid="vs-rank">
                  {rankLabel(rating.rating)}
                </span>
                <span className="font-mono text-lg sm:text-xl font-bold text-white tabular-nums" data-testid="vs-rating">
                  R{rating.rating}
                </span>
                <span className="text-xs sm:text-sm text-white/85" data-testid="vs-record">{ratingRecordText(rating)}</span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * オンライン対戦の対局開始画面（2 人がそろったときに出す）。相手の名前・段級・レーティング・成績を見せる。
 * サーバーはこの間（INTRO_S 秒）時計を止めている。タップするか durationMs で閉じる。
 */
export default function VsIntro({ view, durationMs, onClose }: Props) {
  useEffect(() => {
    const timer = setTimeout(onClose, durationMs);
    return () => clearTimeout(timer);
  }, [onClose, durationMs]);

  const you = view.you;
  const opp: Player = you === "black" ? "white" : "black";
  const rated = !!view.rated;

  return (
    <div
      className="fixed inset-0 z-[80] flex flex-col items-center justify-center gap-2 sm:gap-4 overflow-hidden bg-slate-950/95 cursor-pointer select-none"
      style={GRID_BG}
      role="dialog"
      aria-label="対局開始"
      data-testid="vs-intro"
      onClick={onClose}
    >
      <Band color={opp} name={view.players[opp].name} rating={view.players[opp].rating} isMe={false} />

      <p
        className="relative z-10 my-1 text-7xl sm:text-8xl font-black italic text-amber-400 [-webkit-text-stroke:2px_#fff] [text-shadow:0_0_24px_rgba(251,191,36,0.65)] animate-vs-pop motion-reduce:animate-none"
        aria-hidden
      >
        VS
      </p>

      <Band color={you} name={view.players[you].name} rating={view.players[you].rating} isMe />

      <div className="mt-4 sm:mt-6 flex flex-col items-center gap-2 animate-vs-fade motion-reduce:animate-none">
        <p className="text-sm text-white/85">
          {LEVEL_LABEL[view.state.level]}・{view.clock.time_control.label}
        </p>
        <span
          data-testid="vs-kind"
          className={`rounded-full px-3 py-1 text-xs font-bold ${rated ? "bg-amber-400 text-amber-950" : "bg-white/15 text-white/85"}`}
        >
          {rated ? "レーティング対局" : "フリー対局（レーティングは変わりません）"}
        </span>
        <p className="text-[11px] text-white/50">タップで始める</p>
      </div>
    </div>
  );
}
