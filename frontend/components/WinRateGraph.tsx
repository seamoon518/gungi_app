"use client";

import { useEffect, useRef, useState } from "react";
import { AnalysisResult } from "@/types/game";
import { JUDGE_LABEL, pct } from "@/lib/analysis";

// 色（グラフの部品ごとの役割）。系列は 1 本（黒の勝率）、悪手・疑問手は状態の色（文字の「悪手」「疑問手」と一緒に出す）
const C = {
  series: "#257de0",
  critical: "#dc3c3d",
  warning: "#fbb315",
  ink: "#191919",
  inkSub: "#666666",
  grid: "#e7e7e7",
  surface: "#ffffff",
};

const H = 120;
const PAD = { l: 8, r: 30, t: 10, b: 10 };   // 右の余白に「50%」を書く

interface Props {
  results: (AnalysisResult | undefined)[];  // 局面ごとの解析結果（まだの局面は undefined）
  current: number;                          // いま表示している局面
  onSelect: (i: number) => void;            // グラフをタップ・ドラッグした局面へ移る
  moveLabel: (i: number) => string;         // ツールチップの「12手目」など
}

/** 黒の勝率の推移（上ほど黒が有利）。タップ・ドラッグでその局面へ移る */
export default function WinRateGraph({ results, current, onSelect, moveLabel }: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(320);
  const [hover, setHover] = useState<number | null>(null);
  const pressed = useRef(false);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(entries => setWidth(Math.max(160, entries[0].contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = results.length;
  const plotW = width - PAD.l - PAD.r;
  const plotH = H - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (n > 1 ? (plotW * i) / (n - 1) : plotW / 2);
  const y = (wr: number) => PAD.t + (1 - wr) * plotH;
  const y50 = y(0.5);

  // 勝率のある局面が続く区間ごとに線と面を描く（初期配置の途中・まだ解析していない局面で途切れる）
  const runs: [number, number][][] = [];
  let run: [number, number][] = [];
  results.forEach((r, i) => {
    if (r && r.wr != null) run.push([x(i), y(r.wr)]);
    else if (run.length) { runs.push(run); run = []; }
  });
  if (run.length) runs.push(run);
  const line = (pts: [number, number][]) => pts.map(([px, py], k) => `${k ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`).join("");
  const area = (pts: [number, number][]) =>
    `M${pts[0][0].toFixed(1)},${y50}${line(pts).replace(/^M/, "L")}L${pts[pts.length - 1][0].toFixed(1)},${y50}Z`;

  const indexAt = (clientX: number) => {
    const rect = boxRef.current?.getBoundingClientRect();
    if (!rect || n === 0) return null;
    const t = (clientX - rect.left - PAD.l) / Math.max(1, plotW);
    return Math.max(0, Math.min(n - 1, Math.round(t * (n - 1))));
  };

  const cur = results[current];
  const hov = hover != null ? results[hover] : undefined;
  const analyzed = results.filter(r => r && r.wr != null).length;
  const tipLeft = hover != null ? Math.min(Math.max(x(hover), 56), width - 56) : 0;

  return (
    <div className="relative select-none" ref={boxRef} data-testid="winrate-graph">
      <div
        role="slider"
        tabIndex={0}
        aria-label="黒の勝率の推移（タップでその局面へ）"
        aria-valuemin={0}
        aria-valuemax={Math.max(0, n - 1)}
        aria-valuenow={current}
        aria-valuetext={cur?.wr != null ? `${moveLabel(current)} 黒の勝率 ${pct(cur.wr)}` : moveLabel(current)}
        className="touch-none cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-sky-400 rounded"
        onPointerDown={e => {
          pressed.current = true;
          e.currentTarget.setPointerCapture(e.pointerId);
          const i = indexAt(e.clientX);
          if (i != null) { setHover(i); onSelect(i); }
        }}
        onPointerMove={e => {
          const i = indexAt(e.clientX);
          setHover(i);
          if (pressed.current && i != null) onSelect(i);
        }}
        onPointerUp={() => { pressed.current = false; }}
        onPointerCancel={() => { pressed.current = false; setHover(null); }}
        onPointerLeave={() => { if (!pressed.current) setHover(null); }}
      >
        <svg width={width} height={H} className="block" aria-hidden="true">
          {/* 枠（0% と 100%）と 50% の線 */}
          <line x1={PAD.l} x2={width - PAD.r} y1={y(1)} y2={y(1)} stroke={C.grid} strokeWidth={1} />
          <line x1={PAD.l} x2={width - PAD.r} y1={y(0)} y2={y(0)} stroke={C.grid} strokeWidth={1} />
          <line x1={PAD.l} x2={width - PAD.r} y1={y50} y2={y50} stroke={C.inkSub} strokeWidth={1.5} strokeDasharray="6 4" opacity={0.6} />
          <text x={PAD.l + 2} y={y(1) + 11} fontSize={10} fill={C.inkSub}>黒が有利</text>
          <text x={PAD.l + 2} y={y(0) - 3} fontSize={10} fill={C.inkSub}>白が有利</text>
          <text x={width - PAD.r + 4} y={y50 + 3.5} fontSize={10} fill={C.inkSub}>50%</text>

          {runs.map((pts, k) => (
            <g key={k}>
              <path d={area(pts)} fill={C.series} opacity={0.1} />
              <path d={line(pts)} fill="none" stroke={C.series} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            </g>
          ))}

          {/* いま表示している局面 */}
          <line x1={x(current)} x2={x(current)} y1={PAD.t} y2={H - PAD.b} stroke={C.ink} strokeWidth={1} opacity={0.35} />
          {/* マウス・指の位置 */}
          {hover != null && hover !== current && (
            <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} stroke={C.inkSub} strokeWidth={1} opacity={0.5} />
          )}

          {/* 悪手・疑問手 */}
          {results.map((r, i) => r && r.judge && r.wr != null && (
            <circle key={i} cx={x(i)} cy={y(r.wr)} r={4} fill={r.judge === "bad" ? C.critical : C.warning}
              stroke={C.surface} strokeWidth={2} data-judge={r.judge} />
          ))}
          {cur && cur.wr != null && (
            <circle cx={x(current)} cy={y(cur.wr)} r={5} fill={C.series} stroke={C.surface} strokeWidth={2} />
          )}
        </svg>
      </div>

      {hover != null && (
        <div
          className="pointer-events-none absolute -top-1 -translate-x-1/2 -translate-y-full rounded-md bg-white px-2 py-1 text-xs shadow-md ring-1 ring-black/10 whitespace-nowrap z-10"
          style={{ left: tipLeft }}
        >
          {hov && hov.wr != null ? (
            <>
              <span className="font-bold text-gray-900">黒 {pct(hov.wr)}</span>
              <span className="text-gray-500"> · {moveLabel(hover)}</span>
              {hov.judge && <span className="ml-1 font-bold text-gray-900">・{JUDGE_LABEL[hov.judge]}</span>}
            </>
          ) : (
            <span className="text-gray-500">{moveLabel(hover)}{hov ? "（初期配置）" : "（解析中）"}</span>
          )}
        </div>
      )}
      <p className="sr-only">解析済み {analyzed} / {n} 局面</p>
    </div>
  );
}
