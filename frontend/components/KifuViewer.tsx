"use client";

import { useEffect, useRef, useState } from "react";
import {
  AnalysisMode, AnalysisResponse, AnalysisResult, GameState, Piece, Player, ReplayFrame, ReplayResponse,
} from "@/types/game";
import { api, errorMessage } from "@/lib/api";
import { thinkLabel } from "@/lib/characters";
import {
  LEVEL_LABEL, MODE_LABEL, findSavedKifu, isKifuSaved, kifuShareUrl, matchTitle, playerName, resultLabel, saveKifu,
  saveKifuAnalysis,
} from "@/lib/kifu";
import {
  ANALYSIS_VERSION, AnalysisSet, JUDGE_LABEL, analysisWaitLabel, decodeAnalysis, describeToken, encodeAnalysis,
  isJudged, kifuTokens, pct, tokenSquares,
} from "@/lib/analysis";
import Board from "./Board";
import FavoriteButton from "./FavoriteButton";
import WinRateGraph from "./WinRateGraph";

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

const SIDES: Player[] = ["black", "white"];
const SIDE_NAME: Record<Player, string> = { black: "黒", white: "白" };

/** 形勢解析の待ち時間の目安（例: 約40秒・約2分） */
function waitLabel(data: ReplayResponse, mode: AnalysisMode): string {
  const positions = data.frames.filter(f => f.phase === "play" && !f.game_over).length;
  return analysisWaitLabel(positions, mode, SIDES.some(s => isJudged(data, s, mode)));
}

/** 悪手の印を付けなかった側の説明（解析より長く考えたコムギの手） */
function unjudgedNote(data: ReplayResponse, unjudged: Player[], mode: AnalysisMode): string {
  const deepJudges = mode === "normal" && unjudged.every(s => isJudged(data, s, "deep"));
  const head = unjudged.length === 2
    ? `どちらの${playerName(data.black)}も解析より長く考えて指しているので、悪手・疑問手の印は付けていません`
    : `${SIDE_NAME[unjudged[0]]}の${playerName(data[unjudged[0]])}は解析より長く考えて指しているので、`
      + `${SIDE_NAME[unjudged[0]]}の手には悪手・疑問手の印を付けていません`;
  return head + (deepJudges ? "（じっくり解析なら判定します）" : "");
}

/** 勝率の帯（黒の割合を黒、残りを灰色で塗る細い棒） */
function WinRateBar({ wr }: { wr: number }) {
  return (
    <div className="flex items-center gap-2 text-xs" data-testid="kifu-winrate">
      <span className="font-bold text-gray-900 tabular-nums">黒 {pct(wr)}</span>
      <div className="flex-1 h-2 rounded-full bg-gray-200 overflow-hidden" aria-hidden="true">
        <div className="h-full rounded-full bg-gray-900" style={{ width: `${wr * 100}%` }} />
      </div>
      <span className="font-bold text-gray-900 tabular-nums">白 {pct(1 - wr)}</span>
    </div>
  );
}

const judgeBadge = {
  bad: "bg-red-600 text-white",
  dubious: "bg-amber-400 text-gray-900",
} as const;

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
  // 形勢解析: 局面ごとの結果（まだの局面は undefined）。null = 解析していない
  const [analysis, setAnalysis] = useState<(AnalysisResult | undefined)[] | null>(null);
  const [analysisMode, setAnalysisMode] = useState<AnalysisMode>("normal");   // 出している結果の解析の種類
  const [unjudged, setUnjudged] = useState<Player[]>([]);                     // 悪手の印を付けなかった側
  const [analysisDone, setAnalysisDone] = useState(false);                    // 出している結果が解析し終えたものか
  const [analyzing, setAnalyzing] = useState<AnalysisMode | null>(null);      // 解析中の種類
  // 解析中の進み具合: scanned = 読んだ局面の数、verify = 悪手の候補の確かめ直し
  const [progress, setProgress] = useState<{ scanned: number; verify: AnalysisResponse["verify"] } | null>(null);
  const [analysisError, setAnalysisError] = useState<{ message: string; mode: AnalysisMode } | null>(null);
  const [showBest, setShowBest] = useState(false);   // AI のおすすめの手を盤に緑で出す（「盤に表示」を押したときだけ）
  const analysisAbort = useRef<AbortController | null>(null);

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
        // 前に解析して保存した結果があればそれを出す
        showAnalysis(decodeAnalysis(findSavedKifu(d.kifu)?.analysis, d.frames.length));
      })
      .catch(e => { if (!cancelled) setError(errorMessage(e)); });
    return () => { cancelled = true; };
  }, [kifu]);

  // 画面を閉じたら解析の結果を待つのをやめる（サーバーも、問い合わせが途絶えると解析をやめる）
  useEffect(() => () => analysisAbort.current?.abort(), []);

  /** 解析し終えた結果を出す（null なら解析していない状態に戻す） */
  function showAnalysis(a: AnalysisSet | null) {
    setAnalysis(a ? a.results : null);
    setAnalysisMode(a ? a.mode : "normal");
    setUnjudged(a ? a.unjudged : []);
    setAnalysisDone(!!a);
  }

  // 解析し終えた結果は、保存済みの棋譜に付けておく（あとから保存・お気に入りにしたときも付ける）
  useEffect(() => {
    if (data && saved && analysisDone && analysis && analysis.every(r => r !== undefined)) {
      saveKifuAnalysis(data.kifu, encodeAnalysis({ results: analysis as AnalysisResult[], mode: analysisMode, unjudged }));
    }
  }, [data, saved, analysisDone, analysis, analysisMode, unjudged]);

  const runAnalysis = async (mode: AnalysisMode) => {
    if (!data) return;
    analysisAbort.current?.abort();
    const ac = new AbortController();
    analysisAbort.current = ac;
    // じっくり解析は、いま出している結果（ふつうの解析）を残したまま、届いた局面から置き換えていく。失敗したら元に戻す
    const before: AnalysisSet | null = analysisDone && analysis
      ? { results: analysis as AnalysisResult[], mode: analysisMode, unjudged }
      : null;
    setAnalyzing(mode);
    setAnalysisError(null);
    setProgress({ scanned: 0, verify: null });
    const results: (AnalysisResult | undefined)[] = before ? [...before.results] : new Array(data.frames.length).fill(undefined);
    const seen = new Set<number>();
    const put = (res: AnalysisResponse) => {
      for (const r of res.results) {
        if (r.i < 0 || r.i >= results.length) continue;
        results[r.i] = r;
        seen.add(r.i);
      }
      setAnalysis([...results]);
      setProgress({ scanned: seen.size, verify: res.verify });
    };
    try {
      let res = await api.startAnalysis(data.kifu, mode);
      if (res.version !== ANALYSIS_VERSION || res.total !== data.frames.length) throw new Error("解析の結果が棋譜と合いません。ページを読み込み直してください。");
      setAnalysisMode(mode);
      setUnjudged(res.unjudged);
      setAnalysisDone(false);
      put(res);
      let since = res.since + res.results.length;
      while (!res.done) {
        if (res.error) throw new Error(res.error);
        res = await api.getAnalysis(res.id, since, ac.signal);
        put(res);
        since = res.since + res.results.length;
      }
      setAnalysisDone(true);
    } catch (e) {
      if (ac.signal.aborted) return;
      setAnalysisError({ message: errorMessage(e), mode });
      if (before) showAnalysis(before);
    } finally {
      if (!ac.signal.aborted) {
        setAnalyzing(null);
        setProgress(null);
      }
    }
  };

  const last = data ? data.frames.length - 1 : 0;
  const tokens = data ? kifuTokens(data.kifu) : [];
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
  // 形勢解析: いまの局面の勝率・この局面に来た手の判定・AI のすすめる手
  const cur = analysis?.[idx];
  const prev = idx > 0 ? analysis?.[idx - 1] : undefined;
  const mover = idx > 0 ? data.frames[idx - 1].current_player : null;
  const moverRate = (r?: AnalysisResult) => (r && r.wr != null && mover ? (mover === "black" ? r.wr : 1 - r.wr) : null);
  const before = moverRate(prev);
  const after = moverRate(cur);
  const sameAsAi = idx > 0 && !!prev?.best && prev.best === tokens[idx - 1];
  const bestLabel = cur?.best ? describeToken(cur.best, frame.board, frame.current_player) : null;
  const bestSquares: [number, number][] = showBest && cur?.best ? tokenSquares(cur.best) : [];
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
            highlights={bestSquares}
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
          {/* 盤の緑のマスの意味（スマホでは AI のおすすめの説明が盤から離れるので、盤のすぐ下にも出す） */}
          {bestSquares.length > 0 && bestLabel && !frame.game_over && (
            <p className="w-full max-w-md flex items-center gap-1.5 text-xs text-gray-600" data-testid="kifu-best-legend">
              <span className="shrink-0 inline-block w-3.5 h-3.5 rounded-sm bg-green-200 border border-green-500" aria-hidden="true" />
              <span>緑のマス＝AIのおすすめ：<span className="font-semibold text-gray-800">{bestLabel}</span></span>
            </p>
          )}
        </div>

        {/* 操作と手順 */}
        <div className="flex flex-col gap-2 w-full max-w-md lg:w-80">
          {/* 形勢（AI による解析） */}
          <div className="bg-white rounded-xl shadow px-3 py-2 flex flex-col gap-1.5" data-testid="kifu-analysis">
            {analysis ? (
              <>
                <div className="flex items-baseline justify-between gap-2">
                  <p className="text-xs font-bold text-gray-700">形勢（黒の勝率）</p>
                  {analyzing && progress ? (
                    <p className="text-[11px] text-gray-500 tabular-nums" data-testid="kifu-analysis-progress">
                      {progress.verify && progress.verify.total > 0 && progress.scanned >= analysis.length
                        ? `悪手を確かめています… ${progress.verify.done} / ${progress.verify.total}`
                        : `${analyzing === "deep" ? "じっくり" : ""}解析中… ${progress.scanned} / ${analysis.length}`}
                    </p>
                  ) : analysisDone && analysisMode === "deep" ? (
                    <p className="text-[11px] font-semibold text-sky-700" data-testid="kifu-analysis-mode">じっくり解析済み</p>
                  ) : null}
                </div>
                <WinRateGraph
                  results={analysis}
                  current={idx}
                  onSelect={goTo}
                  moveLabel={i => (i === 0 ? "開始局面" : data.frames[i].move_no ? `${data.frames[i].move_no}手目` : "初期配置")}
                />
                {unjudged.length > 0 && (
                  <p className="text-[11px] text-gray-500" data-testid="kifu-unjudged">{unjudgedNote(data, unjudged, analysisMode)}</p>
                )}
                {!analyzing && analysisDone && analysisMode === "normal" && (
                  <div className="flex items-center gap-2 text-[11px]">
                    <p className="flex-1 text-gray-500">1局面を長く読み、悪手もよく確かめます（{waitLabel(data, "deep")}）</p>
                    <button
                      onClick={() => runAnalysis("deep")}
                      className="shrink-0 px-2.5 py-1 rounded-lg border border-sky-500 text-sky-700 font-bold hover:bg-sky-50 transition"
                    >
                      じっくり解析する
                    </button>
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="flex gap-2">
                  <button
                    onClick={() => runAnalysis("normal")}
                    disabled={!!analyzing}
                    className="flex-1 py-2 bg-sky-600 text-white font-bold rounded-lg hover:bg-sky-700 disabled:opacity-60 transition"
                  >
                    {analyzing === "normal" ? "解析を始めています…" : "AIで形勢を解析する"}
                  </button>
                  <button
                    onClick={() => runAnalysis("deep")}
                    disabled={!!analyzing}
                    className="shrink-0 px-3 py-2 rounded-lg border-2 border-sky-500 text-sky-700 font-bold hover:bg-sky-50 disabled:opacity-60 transition"
                  >
                    {analyzing === "deep" ? "始めています…" : "じっくり解析する"}
                  </button>
                </div>
                <p className="text-[11px] text-gray-500">
                  {`上級AIが全局面を読み、黒の勝率・悪手・AIのおすすめの手を出します（${waitLabel(data, "normal")}）。`
                    + `じっくり解析は1局面を長く読みます（${waitLabel(data, "deep")}）`}
                </p>
              </>
            )}
            {analysisError && (
              <div className="flex items-center gap-2 text-xs" role="alert">
                <p className="flex-1 text-red-500">{analysisError.message}</p>
                {!analyzing && (
                  <button
                    onClick={() => runAnalysis(analysisError.mode)}
                    className="shrink-0 px-2 py-1 rounded border border-sky-500 text-sky-700 hover:bg-sky-50"
                  >
                    もう一度
                  </button>
                )}
              </div>
            )}
          </div>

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
            {cur?.judge && before != null && after != null && mover && (
              <p className="text-xs text-gray-700 mt-0.5" data-testid="kifu-judge">
                <span className={`inline-block px-1.5 py-0.5 mr-1.5 rounded font-bold ${judgeBadge[cur.judge]}`}>{JUDGE_LABEL[cur.judge]}</span>
                {mover === "black" ? "黒" : "白"}の勝率 {pct(before)} → {pct(after)}
              </p>
            )}
            {sameAsAi && <p className="text-[11px] text-gray-500 mt-0.5">AIのおすすめと同じ手</p>}
            {cur && cur.wr != null && (
              <div className="mt-1.5 flex flex-col gap-1">
                <WinRateBar wr={cur.wr} />
                {cur.mate && (
                  <p className="text-[11px] font-bold text-gray-700">{cur.mate === "black" ? "黒" : "白"}が帥を取り切る手順が見えています</p>
                )}
                {bestLabel && !frame.game_over && (
                  <div className="flex items-center gap-2 text-xs">
                    <p className="flex-1 text-gray-700" data-testid="kifu-best">
                      <span className="text-gray-500">AIのおすすめ：</span>{bestLabel}
                    </p>
                    <button
                      onClick={() => setShowBest(v => !v)}
                      aria-pressed={showBest}
                      className={`shrink-0 px-2 py-0.5 rounded-full border text-[11px] transition ${
                        showBest ? "bg-green-100 border-green-500 text-green-800" : "bg-white border-gray-300 text-gray-600 hover:bg-gray-50"
                      }`}
                    >
                      盤に表示
                    </button>
                  </div>
                )}
              </div>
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
                  <span className="flex items-center gap-1.5">
                    <span className="flex-1 min-w-0">
                      {i === 0 ? "開始局面" : (
                        <>
                          <span className="inline-block w-10 text-gray-400 text-xs">{f.move_no ? `${f.move_no}.` : "配置"}</span>
                          {f.label}
                        </>
                      )}
                    </span>
                    {analysis?.[i]?.judge && (
                      <span className={`shrink-0 px-1 rounded text-[10px] font-bold ${judgeBadge[analysis[i]!.judge!]}`}>
                        {JUDGE_LABEL[analysis[i]!.judge!]}
                      </span>
                    )}
                    {analysis?.[i]?.wr != null && (
                      <span className="shrink-0 w-9 text-right text-[10px] text-gray-400 font-normal tabular-nums" title="黒の勝率">
                        {pct(analysis[i]!.wr!)}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            ))}
          </ol>
          <p className="text-[10px] text-gray-400 text-center">座標は「列-行-段」（列・行は盤の上と左の数字、段は下から何段目か）。マスをタップで重なりを確認</p>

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
