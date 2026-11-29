"use client";

import { useEffect } from "react";

export interface CutInQuote {
  name: string;    // キャラ名
  text: string;    // セリフ
  won: boolean;    // そのキャラが勝ったか（帯の色を変える）
  label?: string;  // 名前の前に付ける補足（AI同士の「黒」「白」など）
}

const AUTO_CLOSE_MS = 3500;

/**
 * 終局時のセリフをアニメ風のカットイン（画面中央を横切る帯）で表示する。
 * タップするか一定時間で閉じる（onClose）。key を変えると再生し直す。
 */
export default function CutIn({ quote, onClose }: { quote: CutInQuote; onClose: () => void }) {
  useEffect(() => {
    const timer = setTimeout(onClose, AUTO_CLOSE_MS);
    return () => clearTimeout(timer);
  }, [onClose]);

  const band = quote.won
    ? "from-red-800 via-red-600 to-amber-500"
    : "from-slate-900 via-indigo-900 to-slate-700";

  return (
    <div
      className="fixed inset-0 z-[70] flex flex-col items-center justify-center overflow-hidden bg-black/45 cursor-pointer"
      role="dialog"
      aria-label={`${quote.name}のセリフ`}
      data-testid="cut-in"
      onClick={onClose}
    >
      {/* 斜めの帯（外側で傾け、内側を右からスライドさせる。セリフも帯と一緒に傾く） */}
      <div className="w-full -skew-y-3">
        <div
          className={`relative w-full bg-gradient-to-r ${band} border-y-4 border-white shadow-2xl animate-cutin-band motion-reduce:animate-none`}
        >
          {/* 集中線っぽい縞 */}
          <div
            className="absolute inset-0 opacity-20 pointer-events-none"
            style={{ backgroundImage: "repeating-linear-gradient(100deg, #fff 0 2px, transparent 2px 18px)" }}
          />
          {/* 背景の大きな名前 */}
          <p className="absolute right-2 bottom-0 text-6xl sm:text-8xl font-black text-white/10 select-none pointer-events-none whitespace-nowrap">
            {quote.name}
          </p>

          <div className="relative mx-auto max-w-3xl px-5 py-6 sm:py-8 animate-cutin-text motion-reduce:animate-none">
            <p className="text-sm sm:text-base font-bold text-white/90 tracking-widest">
              {quote.label ? `${quote.label}・` : ""}{quote.name}
            </p>
            <p className="mt-1 text-xl sm:text-3xl font-black text-white leading-snug [text-shadow:0_2px_6px_rgba(0,0,0,0.6)]">
              「{quote.text}」
            </p>
          </div>
        </div>
      </div>
      <p className="mt-8 text-center text-xs text-white/80">タップで閉じる</p>
    </div>
  );
}
