"use client";

import { useEffect, useRef, useState } from "react";
import { GameState, Piece, Player, ReplayFrame, ReplayResponse } from "@/types/game";
import { api, errorMessage } from "@/lib/api";
import { thinkLabel } from "@/lib/characters";
import {
  LEVEL_LABEL, MODE_LABEL, isKifuSaved, kifuShareUrl, matchTitle, resultLabel, saveKifu,
} from "@/lib/kifu";
import Board from "./Board";
import FavoriteButton from "./FavoriteButton";

// 自動再生の速さ（1 手あたりの表示時間）
const SPEEDS = [
  { ms: 2000, label: "ゆっくり" },
  { ms: 1000, label: "ふつう" },
  { ms: 400, label: "はやい" },
];

interface Props {
  kifu: string;
  onBack: () => void;
  backLabel?: string;
}

/** 再生中の局面を Board に渡せる形にする（Board は盤面と手番しか使わない） */
function toGameState(data: ReplayResponse, f: ReplayFrame): GameState {
  return {
    game_id: "replay",
    board: f.board,
    current_player: f.current_player,
    hand_pieces: f.hand_pieces,
    game_over: f.game_over,
    winner: f.winner,
    move_count: f.move_count,
    level: data.level,
    phase: f.phase,
    setup_done: f.setup_done,
    ai_player: null,
    ai_difficulty_black: null,
    ai_difficulty_white: null,
    mode: data.mode,
    last_move: f.last_move,
    end_reason: f.end_reason,
  };
}

function HandRow({ player, pieces }: { player: Player; pieces: Piece[] }) {
  const grouped: Record<string, number> = {};
  for (const p of pieces) grouped[p.type] = (grouped[p.type] ?? 0) + 1;
  const entries = Object.entries(grouped);
  return (
    <div className="flex items-center gap-2 text-xs text-gray-600 w-full max-w-md" data-testid={`kifu-hand-${player}`}>
      <span className="shrink-0 font-semibold w-14">{player === "black" ? "黒の手駒" : "白の手駒"}</span>
      {entries.length === 0 ? (
        <span className="text-gray-400">なし</span>
      ) : (
        <div className="flex flex-wrap gap-1">
          {entries.map(([type, count]) => (
            <span
              key={type}
              className={`relative inline-flex items-center justify-center w-7 h-7 rounded-full border-2 text-[11px] font-bold ${
                player === "black" ? "bg-gray-900 text-white border-gray-700" : "bg-white text-gray-900 border-gray-400"
              }`}
            >
              {type}
              {count > 1 && (
                <span className="absolute -top-1 -right-1 bg-blue-500 text-white text-[9px] rounded-full w-3.5 h-3.5 flex items-center justify-center">
                  {count}
                </span>
              )}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

const ctrlBtn =
  "w-11 h-10 rounded-lg bg-white border-2 border-gray-300 text-gray-700 font-bold hover:bg-gray-50 disabled:opacity-40 disabled:cursor-default transition";

export default function KifuViewer({ kifu, onBack, backLabel = "← 戻る" }: Props) {
  const [data, setData] = useState<ReplayResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1000);
  const [flipped, setFlipped] = useState(false);
  const [gizoku, setGizoku] = useState(false);
  const [inspect, setInspect] = useState<[number, number] | null>(null);
  const [shareUrl, setShareUrl] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(true);
  const listRef = useRef<HTMLOListElement>(null);

  // 棋譜を指し直して全局面を受け取る
  useEffect(() => {
    let cancelled = false;
    api.replay(kifu)
      .then(d => {
        if (cancelled) return;
        setData(d);
        // 人間が後手で AI と打った対局は、対局中と同じく後手視点で見せる
        setFlipped(d.mode === "ai" && d.white === "human");
        setSaved(isKifuSaved(d.kifu));
      })
      .catch(e => { if (!cancelled) setError(errorMessage(e)); });
    return () => { cancelled = true; };
  }, [kifu]);

  const last = data ? data.frames.length - 1 : 0;
  const frame = data ? data.frames[Math.min(idx, last)] : null;
  const firstPlayIdx = data ? data.frames.findIndex(f => f.phase === "play") : -1;

  // 自動再生: 1 手ずつ進め、最後の局面で止まる
  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => {
      const next = Math.min(idx + 1, last);
      setIdx(next);
      if (next >= last) setPlaying(false);
    }, speed);
    return () => clearTimeout(timer);
  }, [playing, idx, last, speed]);

  /** 手で局面を動かしたら自動再生は止める */
  const goTo = (n: number) => {
    setPlaying(false);
    setIdx(Math.max(0, Math.min(n, last)));
  };
  const togglePlay = () => {
    if (playing) { setPlaying(false); return; }
    if (idx >= last) setIdx(0);   // 最後まで見たら最初から
    setPlaying(true);
  };

  // PC: ← → で 1 手、Home / End で最初・最後、スペースで再生・停止
  useEffect(() => {
    if (!data) return;
    const onKey = (e: KeyboardEvent) => {
      if (shareUrl || inspect) return;
      const target = e.target as HTMLElement | null;
      if (target && ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(target.tagName)) {
        // ボタンにフォーカスがあるときのスペースはボタンを押す動作に任せる（矢印キーだけ受け付ける）
        if (target.tagName !== "BUTTON" || e.key === " ") return;
      }
      const actions: Record<string, () => void> = {
        ArrowLeft: () => goTo(idx - 1),
        ArrowRight: () => goTo(idx + 1),
        Home: () => goTo(0),
        End: () => goTo(last),
        " ": togglePlay,
      };
      const act = actions[e.key];
      if (act) { e.preventDefault(); act(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // 手順の一覧: いまの手が見える位置までスクロールする（一覧の中だけを動かし、ページ全体は動かさない）
  useEffect(() => {
    const list = listRef.current;
    const item = list?.querySelector<HTMLElement>(`[data-ply="${idx}"]`);
    if (!list || !item) return;
    if (item.offsetTop < list.scrollTop || item.offsetTop + item.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = item.offsetTop - list.clientHeight / 2 + item.offsetHeight / 2;
    }
  }, [idx, data]);

  const openShare = () => {
    if (!data) return;
    setCopied(false);
    setShareUrl(kifuShareUrl(data.share));
  };
  const copyShareUrl = async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied(true);
    } catch {
      // クリップボードが使えない環境では、URL 欄を選択して手動でコピーしてもらう
      document.querySelector<HTMLInputElement>("#kifu-share-url")?.select();
    }
  };
  const nativeShare = async () => {
    if (!shareUrl || !data) return;
    try {
      await navigator.share({ title: "軍儀の棋譜", text: `${matchTitle(data)}（${resultLabel(data)}）`, url: shareUrl });
    } catch { /* キャンセルされた場合など */ }
  };

  const header = <h1 className="text-xl sm:text-2xl font-bold tracking-widest text-gray-800">棋譜再生</h1>;

  if (error) {
    return (
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-4 p-4 w-full">
        {header}
        <p className="max-w-sm text-center text-sm text-red-500" data-testid="kifu-error">棋譜を再生できませんでした: {error}</p>
        <button onClick={onBack} className="text-sm text-gray-500 hover:text-gray-800 underline">{backLabel}</button>
      </main>
    );
  }

  if (!data || !frame) {
    return (
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-4 p-4 w-full">
        {header}
        <p className="text-sm text-gray-500">棋譜を読み込み中...</p>
      </main>
    );
  }

  const view = toGameState(data, frame);
  const lm = frame.last_move;
  const lastMoveHighlights: [number, number][] = lm
    ? (lm.from_row >= 0 ? [[lm.to_row, lm.to_col], [lm.from_row, lm.from_col]] : [[lm.to_row, lm.to_col]])
    : [];
  const inspectStack = inspect ? frame.board[inspect[0]][inspect[1]].stack : null;
  const showCell = (r: number, c: number) => setInspect(frame.board[r][c].stack.length > 0 ? [r, c] : null);
  const topSide: Player = flipped ? "black" : "white";
  const bottomSide: Player = flipped ? "white" : "black";
  const canNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  return (
    <main className="min-h-screen bg-amber-50 flex flex-col items-center p-2 sm:p-4 gap-3 overflow-x-hidden w-full" data-testid="kifu-viewer">
      {header}

      {/* 対局の情報 */}
      <div className="w-full max-w-md bg-white rounded-xl shadow px-4 py-2 text-center">
        <p className="text-[11px] text-gray-400">
          {MODE_LABEL[data.mode]} · {LEVEL_LABEL[data.level]}
          {thinkLabel(data.think_factor) && <> · <span className="text-purple-600 font-semibold">{thinkLabel(data.think_factor)}</span></>}
        </p>
        <p className="font-bold text-gray-800">{matchTitle(data)}</p>
        <p className="text-sm text-gray-600">
          {resultLabel(data)} · 全 {data.moves} 手
        </p>
      </div>

      <div className="flex flex-col lg:flex-row items-center lg:items-start justify-center gap-3 w-full max-w-screen-lg">
        {/* 盤面と手駒 */}
        <div className="flex flex-col items-center gap-2 w-full lg:w-auto">
          <HandRow player={topSide} pieces={frame.hand_pieces[topSide] ?? []} />
          <Board
            state={view}
            selectedCell={null}
            highlights={[]}
            enemyTsukeMoves={[]}
            arataHighlights={[]}
            lastMoveHighlights={lastMoveHighlights}
            gizokuMode={gizoku}
            onCellClick={showCell}
            onCellLongPress={showCell}
            enemyPreviewCell={null}
            enemyPreviewMoves={[]}
            flipped={flipped}
          />
          <HandRow player={bottomSide} pieces={frame.hand_pieces[bottomSide] ?? []} />
        </div>

        {/* 操作と手順 */}
        <div className="flex flex-col gap-2 w-full max-w-md lg:w-80">
          {/* いまの手 */}
          <div className="bg-white rounded-xl shadow px-3 py-2 min-h-[3.5rem] flex flex-col justify-center" data-testid="kifu-current">
            <p className="text-xs text-gray-400">局面 {idx} / {last}</p>
            <p className="font-bold text-gray-800 text-sm" data-testid="kifu-label">
              {idx === 0
                ? (frame.phase === "setup" ? "開始局面（初期配置の前）" : "開始局面")
                : `${frame.move_no ? `${frame.move_no}手目　` : ""}${frame.label ?? ""}`}
            </p>
            {frame.game_over && (
              <p className="text-sm font-bold text-red-600">終局：{resultLabel({ finished: true, winner: frame.winner, end_reason: frame.end_reason })}</p>
            )}
          </div>

          {/* 再生ボタン */}
          <div className="flex items-center justify-center gap-1.5">
            <button className={ctrlBtn} onClick={() => goTo(0)} disabled={idx === 0} aria-label="最初へ">⏮</button>
            <button className={ctrlBtn} onClick={() => goTo(idx - 1)} disabled={idx === 0} aria-label="1手戻る">◀</button>
            <button
              className="w-20 h-10 rounded-lg bg-blue-600 text-white font-bold hover:bg-blue-700 transition"
              onClick={togglePlay}
              aria-label={playing ? "停止" : "再生"}
            >
              {playing ? "停止" : "再生"}
            </button>
            <button className={ctrlBtn} onClick={() => goTo(idx + 1)} disabled={idx >= last} aria-label="1手進む">▶</button>
            <button className={ctrlBtn} onClick={() => goTo(last)} disabled={idx >= last} aria-label="最後へ">⏭</button>
          </div>
          <input
            type="range" min={0} max={last} value={idx}
            onChange={e => goTo(Number(e.target.value))}
            aria-label="局面"
            className="w-full accent-blue-600"
          />

          {/* 速さ・表示 */}
          <div className="flex flex-wrap items-center justify-center gap-1.5 text-xs">
            {SPEEDS.map(s => (
              <button
                key={s.ms}
                onClick={() => setSpeed(s.ms)}
                className={`px-2.5 py-1 rounded-full border transition ${
                  speed === s.ms ? "bg-blue-600 text-white border-blue-600" : "bg-white text-gray-600 border-gray-300 hover:bg-gray-50"
                }`}
              >
                {s.label}
              </button>
            ))}
            <span className="w-2" />
            <button
              onClick={() => setFlipped(v => !v)}
              className="px-2.5 py-1 rounded-full border bg-white text-gray-600 border-gray-300 hover:bg-gray-50"
            >
              盤を反転
            </button>
            <button
              onClick={() => setGizoku(v => !v)}
              className={`px-2.5 py-1 rounded-full border transition ${
                gizoku ? "bg-indigo-600 text-white border-indigo-600" : "bg-white text-indigo-600 border-indigo-400 hover:bg-indigo-50"
              }`}
            >
              {gizoku ? "凝 ON" : "凝"}
            </button>
            {firstPlayIdx > 0 && (
              <button
                onClick={() => goTo(firstPlayIdx)}
                className="px-2.5 py-1 rounded-full border bg-white text-gray-600 border-gray-300 hover:bg-gray-50"
              >
                配置をとばす
              </button>
            )}
          </div>

          {/* 手順の一覧（タップでその局面へ） */}
          <ol
            ref={listRef}
            className="relative bg-white rounded-xl shadow max-h-48 lg:max-h-80 overflow-y-auto text-sm divide-y divide-gray-100"
            data-testid="kifu-moves"
          >
            {data.frames.map((f, i) => (
              <li key={i} data-ply={i}>
                <button
                  onClick={() => goTo(i)}
                  className={`w-full text-left px-3 py-1.5 transition ${
                    i === idx ? "bg-sky-100 font-bold text-gray-900" : "text-gray-700 hover:bg-gray-50"
                  }`}
                >
                  {i === 0 ? "開始局面" : (
                    <>
                      <span className="inline-block w-10 text-gray-400 text-xs">{f.move_no ? `${f.move_no}.` : "配置"}</span>
                      {f.label}
                    </>
                  )}
                </button>
              </li>
            ))}
          </ol>
          <p className="text-[10px] text-gray-400 text-center">座標は「列-行」（盤の上と左の数字）。マスをタップで重なりを確認</p>

          {/* 共有・保存 */}
          <div className="flex gap-2">
            <button
              onClick={openShare}
              className="flex-1 py-2.5 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition"
            >
              共有する
            </button>
            {!saved && (
              <button
                onClick={() => setSaved(saveKifu(data.kifu, data))}
                className="flex-1 py-2.5 bg-white border-2 border-purple-400 text-purple-700 font-bold rounded-lg hover:bg-purple-50 transition"
              >
                この棋譜を保存
              </button>
            )}
          </div>
          <FavoriteButton key={data.kifu} kifu={data} saveId={data.kifu} onChange={() => setSaved(true)} block />
          <button onClick={onBack} className="text-sm text-gray-500 hover:text-gray-800 underline">{backLabel}</button>
        </div>
      </div>

      {/* 共有: URL を見せてコピー（スマホは他のアプリにも送れる） */}
      {shareUrl && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4" onClick={() => setShareUrl(null)}>
          <div role="dialog" aria-modal="true" aria-label="棋譜を共有"
            className="bg-white rounded-2xl shadow-xl p-5 w-full max-w-sm flex flex-col gap-3" onClick={e => e.stopPropagation()}>
            <p className="text-center font-bold text-gray-800">棋譜を共有</p>
            <p className="text-xs text-gray-500 text-center">このURLを開くと、誰でもこの対局を再生できます。</p>
            <input
              id="kifu-share-url" readOnly value={shareUrl}
              onFocus={e => e.target.select()}
              className="w-full px-2 py-1.5 border border-gray-300 rounded-lg text-xs text-gray-700 bg-gray-50"
            />
            <button onClick={copyShareUrl} className="py-2.5 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition">
              {copied ? "コピーしました ✓" : "URLをコピー"}
            </button>
            {canNativeShare && (
              <button onClick={nativeShare} className="py-2.5 bg-white border-2 border-purple-400 text-purple-700 font-bold rounded-lg hover:bg-purple-50 transition">
                他のアプリで送る
              </button>
            )}
            <button onClick={() => setShareUrl(null)} className="py-1.5 text-gray-500 text-sm hover:text-gray-800">閉じる</button>
          </div>
        </div>
      )}

      {/* マスの重なり（スタック）確認 */}
      {inspectStack && inspectStack.length > 0 && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" onClick={() => setInspect(null)}>
          <div className="bg-white rounded-2xl shadow-xl p-6 w-64 flex flex-col gap-3" onClick={e => e.stopPropagation()}>
            <p className="text-center font-bold text-gray-800">スタック確認</p>
            <div className="flex flex-col gap-2">
              {[...inspectStack].reverse().map((piece, i) => (
                <div key={i} className={`flex items-center gap-3 px-3 py-2 rounded-lg border ${piece.owner === "black" ? "bg-gray-900 text-white border-gray-700" : "bg-white text-gray-900 border-gray-300"}`}>
                  <div className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold border ${piece.owner === "black" ? "bg-gray-800 text-white border-gray-600" : "bg-gray-50 text-gray-900 border-gray-400"}`}>
                    {piece.type}
                  </div>
                  <p className="text-[10px] opacity-70">{i === 0 ? "最上段" : `下から ${inspectStack.length - i} 段目`} • {piece.owner === "black" ? "黒" : "白"}</p>
                </div>
              ))}
            </div>
            <button onClick={() => setInspect(null)} className="py-2 bg-gray-100 text-gray-600 hover:bg-gray-200 rounded-lg text-sm font-medium transition">閉じる</button>
          </div>
        </div>
      )}
    </main>
  );
}
