"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { EndReason, MoveAction, Piece, PieceType, Player } from "@/types/game";
import Board from "@/components/Board";
import FavoriteButton from "@/components/FavoriteButton";
import OnlinePlayerPanel from "@/components/online/OnlinePlayerPanel";
import VsIntro from "@/components/online/VsIntro";
import { keepGameKifu, LEVEL_LABEL } from "@/lib/kifu";
import { MatchView, OnlineError, formatClock, online, onlineErrorMessage } from "@/lib/online";
import { noteMatch } from "@/lib/onlineRecord";
import { RankInput, RatingChange, deltaText, rankIndex, rankLabel } from "@/lib/rating";

interface Props {
  matchId: string;
  disconnectLossS: number;              // 手番で通信が切れたまま何秒で負けになるか（案内用）
  onLobby: () => void;                  // オンライン対戦のロビーへ
  onExit: () => void;                   // タイトルへ
  onOpenKifu: (kifu: string) => void;   // 棋譜で振り返る
}

interface PendingChoice { fromRow: number; fromCol: number; toRow: number; toCol: number }

const other = (p: Player): Player => (p === "black" ? "white" : "black");
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const has = (cells: [number, number][], r: number, c: number) => cells.some(([a, b]) => a === r && b === c);

/** 終局の説明（自分から見た言い方） */
function resultText(reason: EndReason | null | undefined, won: boolean): string {
  switch (reason) {
    case "sui": return won ? "相手の帥を取りました" : "帥を取られました";
    case "resign": return won ? "相手が投了しました" : "投了しました";
    case "timeout": return won ? "相手の時間切れ" : "時間切れ";
    case "disconnect": return won ? "相手の通信が切れたまま戻りませんでした" : "通信が切れたままだったため";
    case "no_moves": return won ? "相手の指せる手がなくなりました" : "指せる手がなくなりました";
    case "sennichite": return "千日手";
    case "move_limit": return "手数の上限に達しました";
    case "aborted": return "相手がつながらなかったか、始まる前に取りやめたため、勝ち負けはつきません";
    default: return "";
  }
}

/** 終局で動いたレーティング（例: R1500 → R1520（+20）。段級が変わったらそれも） */
function RatingChangeLine({ change, rankBefore, rankAfter }: { change: RatingChange; rankBefore: RankInput | null; rankAfter: RankInput | null }) {
  const up = rankBefore && rankAfter ? rankIndex(rankAfter) - rankIndex(rankBefore) : 0;
  const after = rankAfter ? rankLabel(rankAfter) : "";
  const color = change.delta > 0 ? "text-green-700" : change.delta < 0 ? "text-red-600" : "text-gray-600";
  return (
    <div className="mt-1.5 text-sm" data-testid="online-rating-change">
      <p className="text-gray-700">
        レーティング <span className="font-mono tabular-nums">R{change.before}</span> →{" "}
        <span className="font-mono font-bold tabular-nums">R{change.after}</span>
        <span className={`ml-1 font-bold ${color}`}>（{deltaText(change.delta)}）</span>
      </p>
      {up !== 0 && (
        <p className={`font-bold ${up > 0 ? "text-amber-600" : "text-gray-500"}`} data-testid="online-rank-change">
          {up > 0 ? `${after}に${after.endsWith("段") ? "昇段" : "昇級"}しました！` : `${after}に降段しました`}
        </p>
      )}
    </div>
  );
}

/**
 * オンライン対戦の対局画面。
 * 相手の手は「版が変わるまで待つ」要求を繰り返して受け取る。持ち時間はサーバーが測り、
 * 画面は届いた残り時間から数え下げて見せるだけ（時間切れの判定はサーバー）。
 */
export default function OnlineGame({ matchId, disconnectLossS, onLobby, onExit, onOpenKifu }: Props) {
  // 届いた対局の状態と、届いた時刻（持ち時間の数え下げに使う）
  const [snap, setSnap] = useState<{ view: MatchView; at: number } | null>(null);
  const viewRef = useRef<MatchView | null>(null);
  const [now, setNow] = useState(0);
  const [fatal, setFatal] = useState<string | null>(null);       // 対局が見つからない等（続けられない）
  const [netError, setNetError] = useState<string | null>(null); // 通信が不安定（自動でつなぎ直している）

  const [selectedCell, setSelectedCell] = useState<[number, number] | null>(null);
  const [highlights, setHighlights] = useState<[number, number][]>([]);
  const [enemyTsukeMoves, setEnemyTsukeMoves] = useState<[number, number][]>([]);
  const [previewCell, setPreviewCell] = useState<[number, number] | null>(null);
  const [previewMoves, setPreviewMoves] = useState<[number, number][]>([]);
  const [pendingChoice, setPendingChoice] = useState<PendingChoice | null>(null);
  const [boushouTargets, setBoushouTargets] = useState<{ index: number; piece: Piece }[] | null>(null);
  const [selectedHandPiece, setSelectedHandPiece] = useState<PieceType | null>(null);
  const [arataHighlights, setArataHighlights] = useState<[number, number][]>([]);
  const [gizokuMode, setGizokuMode] = useState(false);
  const [inspectCell, setInspectCell] = useState<[number, number] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirm, setConfirm] = useState<"resign" | "leave" | null>(null);
  const busyRef = useRef(false);
  // 対局開始の画面（2 人がそろった直後に 1 回だけ。null: 出していない）
  const [introMs, setIntroMs] = useState<number | null>(null);
  const introSeenRef = useRef(false);
  const closeIntro = useCallback(() => setIntroMs(null), []);

  const clearSelection = useCallback(() => {
    setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
    setPreviewCell(null); setPreviewMoves([]);
    setPendingChoice(null); setBoushouTargets(null);
    setSelectedHandPiece(null); setArataHighlights([]);
  }, []);

  /** 届いた状態を映す（古い版は捨てる）。版が進んだら選択を解除する */
  const applyView = useCallback((v: MatchView): boolean => {
    const cur = viewRef.current;
    if (v.match_id !== matchId || (cur && v.version < cur.version)) return false;
    const advanced = !cur || v.version > cur.version;
    viewRef.current = v;
    const at = performance.now();
    setSnap({ view: v, at });
    // 2 人がそろった（サーバーが時計を止めている間）: 対局開始の画面を出す。途中から開いたときは出さない
    if (!introSeenRef.current && v.started) {
      introSeenRef.current = true;
      const ms = v.intro_ms ?? 0;
      if (ms > 0 && !v.state.game_over) setIntroMs(Math.min(4000, Math.max(1800, ms)));
    }
    setNow(at);
    if (advanced) clearSelection();
    return true;
  }, [matchId, clearSelection]);

  // 相手の手を待ち続ける（終局したらやめる）。アプリに戻ったら待ちをやめてすぐ取り直す
  useEffect(() => {
    let cancelled = false;
    let ctrl: AbortController | null = null;
    const onVisible = () => { if (document.visibilityState === "visible") ctrl?.abort(); };
    document.addEventListener("visibilitychange", onVisible);
    (async () => {
      let failures = 0;
      while (!cancelled) {
        const cur = viewRef.current;
        if (cur?.state.game_over) return;
        const c = new AbortController();
        ctrl = c;
        const timer = setTimeout(() => c.abort(), 30_000);   // 応答が途切れたまま返らないときに備える
        try {
          const v = cur
            ? await online.waitMatch(matchId, cur.version, 20, c.signal)
            : await online.match(matchId);
          if (cancelled) return;
          failures = 0;
          setNetError(null);
          applyView(v);
        } catch (e) {
          if (cancelled) return;
          if (e instanceof DOMException && e.name === "AbortError") continue;
          if (e instanceof OnlineError && (e.status === 404 || e.status === 403 || e.status === 401)) {
            setFatal(e.message);
            return;
          }
          failures += 1;
          setNetError("通信が不安定です。つなぎ直しています…");
          await sleep(Math.min(5000, 1000 * failures));
        } finally {
          clearTimeout(timer);
          if (ctrl === c) ctrl = null;
        }
      }
    })();
    return () => {
      cancelled = true;
      ctrl?.abort();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [matchId, applyView]);

  const view = snap?.view ?? null;
  const state = view?.state ?? null;
  const you = view?.you ?? "black";
  const running = view?.clock.running ?? null;
  const started = view?.started ?? false;
  const waitingStart = !!view && !view.started && !view.state.game_over;

  // 持ち時間の数え下げ（手番の人の分・相手がそろうまでの残り）
  useEffect(() => {
    if (!running && !waitingStart) return;
    const id = setInterval(() => setNow(performance.now()), 250);
    return () => clearInterval(id);
  }, [running, waitingStart, snap]);

  // 棋譜をこのブラウザに残す（1 手ごと。ローカル対局と同じ一覧に入る）
  const kifu = state?.kifu ?? null;
  useEffect(() => {
    if (kifu) keepGameKifu(matchId, kifu);
    // 棋譜の文字列が変わったときだけ保存する
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kifu?.kifu, matchId]);

  // 成績（プロフィールに出す）: 指している対局を覚えておき、終わったら勝ち負けを記録する
  useEffect(() => {
    if (view) noteMatch(view);
  }, [view]);

  // 対局中にページを閉じようとしたら確かめる（閉じても対局は続き、時間が減っていく）
  const inProgress = !!state && !state.game_over;
  useEffect(() => {
    if (!inProgress) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [inProgress]);

  /** 自分の操作を 1 つずつ送る（送信中は次の操作を受け付けない）。受け付けられたら true */
  const runAction = useCallback(async (call: () => Promise<MatchView>): Promise<boolean> => {
    if (busyRef.current) return false;
    busyRef.current = true;
    setLoading(true);
    try {
      const v = await call();
      if (applyView(v)) { clearSelection(); setError(null); }
      return true;
    } catch (e) {
      setError(onlineErrorMessage(e));
      clearSelection();
      // 相手の手番になっていた・終局していた → 最新の状態を取り直す
      if (e instanceof OnlineError && e.status === 409) {
        try { applyView(await online.match(matchId)); } catch { /* 待ち受けが取り直す */ }
      }
      return false;
    } finally {
      busyRef.current = false;
      setLoading(false);
    }
  }, [applyView, clearSelection, matchId]);

  const myTurn = started && !!state && !state.game_over && state.current_player === you;

  const executeMove = (fr: number, fc: number, tr: number, tc: number, action: MoveAction) => {
    setPendingChoice(null);
    void runAction(() => online.move(matchId, fr, fc, tr, tc, action));
  };

  const executeBoushou = (targetIndex: number) => {
    const p = pendingChoice;
    if (!p) return;
    setBoushouTargets(null); setPendingChoice(null);
    void runAction(() => online.boushou(matchId, p.fromRow, p.fromCol, p.toRow, p.toCol, targetIndex));
  };

  const showRange = async (row: number, col: number, own: boolean) => {
    const version = viewRef.current?.version;
    busyRef.current = true;
    setLoading(true);
    try {
      const { valid_moves, enemy_tsuke_moves } = await online.validMoves(matchId, row, col);
      if (viewRef.current?.version !== version) return;   // 待っている間に相手が指した: 古い局面の範囲は出さない
      if (own) {
        setSelectedCell([row, col]); setHighlights(valid_moves); setEnemyTsukeMoves(enemy_tsuke_moves);
        setPreviewCell(null); setPreviewMoves([]);
      } else {
        setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
        setPreviewCell([row, col]); setPreviewMoves(valid_moves);
      }
      setSelectedHandPiece(null); setArataHighlights([]);
    } catch (e) { setError(onlineErrorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
  };

  const handleCellClick = async (row: number, col: number) => {
    if (!state || busyRef.current) return;
    if (gizokuMode) {
      setInspectCell(state.board[row][col].stack.length > 0 ? [row, col] : null);
      return;
    }
    if (state.game_over) return;
    setError(null);

    if (state.phase === "setup") {
      if (!myTurn || !selectedHandPiece) return;
      if (has(arataHighlights, row, col)) {
        const piece = selectedHandPiece;
        await runAction(() => online.setupPlace(matchId, piece, row, col));
      } else { setSelectedHandPiece(null); setArataHighlights([]); }
      return;
    }

    if (myTurn && selectedHandPiece) {
      if (has(arataHighlights, row, col)) {
        const piece = selectedHandPiece;
        await runAction(() => online.arata(matchId, piece, row, col));
      } else { setSelectedHandPiece(null); setArataHighlights([]); }
      return;
    }

    if (myTurn && selectedCell && has(highlights, row, col)) {
      const dest = state.board[row][col].stack;
      const destIsEnemy = dest.length > 0 && dest[dest.length - 1].owner !== you;
      if (has(enemyTsukeMoves, row, col) && destIsEnemy) {
        setPendingChoice({ fromRow: selectedCell[0], fromCol: selectedCell[1], toRow: row, toCol: col });
      } else {
        executeMove(selectedCell[0], selectedCell[1], row, col, "auto");
      }
      return;
    }

    const same = (cell: [number, number] | null) => cell?.[0] === row && cell?.[1] === col;
    if (same(selectedCell) || same(previewCell)) { clearSelection(); return; }

    const stack = state.board[row][col].stack;
    if (!stack.length) { clearSelection(); return; }
    // 自分の手番の自分の駒 → 動かせるマス。それ以外（相手の駒・相手の手番）→ 動ける範囲を見るだけ
    await showRange(row, col, myTurn && stack[stack.length - 1].owner === you);
  };

  const handleHandPieceClick = async (type: PieceType) => {
    if (!state || busyRef.current || !myTurn) return;
    setError(null);
    if (selectedHandPiece === type) { setSelectedHandPiece(null); setArataHighlights([]); return; }
    if (state.phase === "setup") {
      const suiPlaced = state.board.some(r => r.some(c => c.stack.some(p => p.type === "帥" && p.owner === you)));
      if (!suiPlaced && type !== "帥") { setError("帥を先に配置してください。"); return; }
    }
    setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
    setPreviewCell(null); setPreviewMoves([]);
    setSelectedHandPiece(type);
    const version = viewRef.current?.version;
    busyRef.current = true;
    setLoading(true);
    try {
      const { valid_positions } = state.phase === "setup"
        ? await online.validSetupPositions(matchId)
        : await online.validArata(matchId);
      if (viewRef.current?.version !== version) return;   // 待っている間に局面が変わった
      setArataHighlights(valid_positions);
    } catch (e) { setError(onlineErrorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
  };

  const toggleGizoku = () => { setGizokuMode(v => !v); clearSelection(); setInspectCell(null); };

  // ── 表示 ──────────────────────────────────────────────────────────────────

  if (fatal) {
    return (
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-4 p-4 text-center">
        <p className="text-red-600 font-bold">{fatal}</p>
        <button onClick={onLobby} className="px-6 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700">オンライン対戦のトップへ</button>
      </main>
    );
  }

  if (!view || !state) {
    return (
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-3 p-4">
        <p className="text-gray-600">対局を読み込んでいます…</p>
        {netError && <p className="text-sm text-orange-600">{netError}</p>}
      </main>
    );
  }

  const opp = other(you);
  const elapsed = Math.max(0, now - (snap?.at ?? now));
  const clockOf = (p: Player): { text: string; warn: boolean } => {
    const { main_ms, deadline_ms, time_control } = view.clock;
    const isRunning = running === p;
    // 対局開始の画面の間（intro_ms）はサーバーが時計を止めている
    const main = main_ms[p] - (isRunning ? Math.max(0, elapsed - (view.intro_ms ?? 0)) : 0);
    if (main > 0) return { text: formatClock(main), warn: isRunning && main < 30_000 };
    if (isRunning && deadline_ms !== null) {
      const left = Math.max(0, deadline_ms - elapsed);
      return { text: `秒読み ${Math.ceil(left / 1000)}`, warn: true };
    }
    return { text: `秒読み ${time_control.byoyomi_s}秒`, warn: false };
  };

  const lm = state.last_move;
  const lastMoveHighlights: [number, number][] = lm
    ? (lm.from_row >= 0 ? [[lm.to_row, lm.to_col], [lm.from_row, lm.from_col]] : [[lm.to_row, lm.to_col]])
    : [];

  // 謀の寝返り: 動かす駒が謀で、ツケ先に手駒と同じ種類の相手の駒があるとき
  const pendingBoushouTargets: { index: number; piece: Piece }[] = (() => {
    if (!pendingChoice) return [];
    const src = state.board[pendingChoice.fromRow][pendingChoice.fromCol]?.stack ?? [];
    if (src[src.length - 1]?.type !== "謀") return [];
    const dest = state.board[pendingChoice.toRow][pendingChoice.toCol]?.stack ?? [];
    const handTypes = new Set((state.hand_pieces[you] ?? []).map(p => p.type));
    return dest.map((piece, index) => ({ index, piece })).filter(({ piece }) => piece.owner === opp && handTypes.has(piece.type));
  })();

  const inspectStack = inspectCell ? state.board[inspectCell[0]][inspectCell[1]].stack : null;
  const won = state.winner === you;
  const aborted = state.end_reason === "aborted";
  const joinLeft = view.join_deadline_ms !== null ? Math.max(0, view.join_deadline_ms - elapsed) : null;

  const panelFor = (p: Player) => {
    const clock = clockOf(p);
    return (
      <OnlinePlayerPanel
        state={state}
        player={p}
        isMe={p === you}
        started={started}
        name={view.players[p].name}
        rating={view.players[p].rating ?? null}
        connected={view.players[p].connected}
        clockText={clock.text}
        clockWarn={clock.warn}
        selectedHandPiece={p === you ? selectedHandPiece : null}
        gizokuMode={gizokuMode}
        onHandPieceClick={handleHandPieceClick}
        onGizokuToggle={toggleGizoku}
        onSetupDone={() => void runAction(() => online.setupDone(matchId))}
        onResign={() => setConfirm("resign")}
        error={p === you ? error : null}
      />
    );
  };

  return (
    <>
    {introMs !== null && <VsIntro view={view} durationMs={introMs} onClose={closeIntro} />}
    <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center p-2 pt-12 sm:p-4 sm:pt-12 lg:pt-4 gap-3 overflow-x-hidden w-full" data-testid="online-match">
      <div className="text-center">
        <h1 className="text-xl sm:text-2xl font-bold tracking-widest text-gray-800">軍儀 <span className="text-sm font-normal text-gray-500">オンライン対戦</span></h1>
        <p className="text-xs text-gray-500 mt-0.5">
          {view.kind === "room" ? `部屋 ${view.room_code}` : "ランダム対局"}・{LEVEL_LABEL[state.level]}・{view.clock.time_control.label}
          ・あなたは<span className="font-bold">{you === "black" ? "黒（先手）" : "白（後手）"}</span>
        </p>
      </div>

      {netError && (
        <p className="text-sm text-orange-700 bg-orange-50 border border-orange-300 rounded-lg px-3 py-1">{netError}</p>
      )}

      {state.game_over && (
        <div className="text-center bg-white rounded-xl shadow px-6 py-3" data-testid="online-result">
          <p className={`text-lg font-bold ${state.winner ? (won ? "text-green-600" : "text-red-600") : "text-gray-700"}`}>
            {aborted ? "対局は成立しませんでした" : state.winner ? (won ? "あなたの勝ち！" : "あなたの負け") : "引き分け"}
          </p>
          <p className="text-sm text-gray-600 mt-0.5">{resultText(state.end_reason, won)}</p>
          {view.rating_change && (() => {
            // 段級の前後: 対局を始めたときの値と、この対局の結果から（級は勝ち数・段はレーティング）
            const start = view.players[you].rating;
            const change = view.rating_change[you];
            return (
              <RatingChangeLine
                change={change}
                rankBefore={start ? { rating: change.before, wins: start.wins } : null}
                rankAfter={start ? { rating: change.after, wins: start.wins + (won ? 1 : 0) } : null}
              />
            );
          })()}
          {!aborted && view.rated === false && (
            <p className="mt-1 text-xs text-gray-400" data-testid="online-unrated">フリー対局のため、レーティングは変わりません</p>
          )}
          <div className="mt-2 flex flex-wrap items-start justify-center gap-2">
            {kifu && kifu.plies > 0 && (
              <>
                <button
                  onClick={() => onOpenKifu(kifu.kifu)}
                  className="px-4 py-1.5 bg-purple-600 text-white text-sm font-bold rounded-lg hover:bg-purple-700 transition"
                >
                  棋譜で振り返る・共有する
                </button>
                <FavoriteButton key={matchId} kifu={kifu} saveId={matchId} />
              </>
            )}
          </div>
          <div className="mt-2 flex flex-wrap justify-center gap-2">
            <button onClick={onLobby} className="px-4 py-1.5 bg-blue-600 text-white text-sm font-bold rounded-lg hover:bg-blue-700 transition whitespace-nowrap">
              もう一局（対局の選び直し）
            </button>
            <button onClick={onExit} className="px-4 py-1.5 bg-gray-200 text-gray-700 text-sm rounded-lg hover:bg-gray-300 transition whitespace-nowrap">
              タイトルへ
            </button>
          </div>
        </div>
      )}

      {waitingStart && (
        <div className="bg-blue-50 border-2 border-blue-300 rounded-xl p-3 text-sm w-full max-w-xl text-center" data-testid="online-waiting-start">
          <p className="font-bold text-blue-800">相手がつながるのを待っています…</p>
          <p className="text-blue-700 text-xs mt-1">
            2 人がそろうと時計が動き出します。
            {joinLeft !== null && <>あと {formatClock(joinLeft)} たっても来なければ、対局は不成立（勝ち負けなし）になります。</>}
          </p>
        </div>
      )}

      {state.phase === "setup" && !state.game_over && started && (
        <div className="bg-yellow-50 border-2 border-yellow-400 rounded-xl p-3 text-sm w-full max-w-xl">
          <p className="font-bold text-yellow-800 text-base mb-1">初期配置フェーズ</p>
          <p className="text-yellow-700">
            {myTurn
              ? "駒を選んで自陣（3列目まで）に配置してください（最初は帥）"
              : "相手が配置しています…"}
          </p>
        </div>
      )}

      {/* 自分の側をいつも手前（下・右）にする。白のときは盤を 180° 回す */}
      <div className="flex flex-col lg:flex-row items-stretch lg:items-start lg:justify-center gap-3 w-full max-w-screen-xl">
        {panelFor(opp)}
        <div className="flex justify-center items-start w-full lg:w-auto">
          <Board
            state={state}
            selectedCell={selectedCell}
            highlights={highlights}
            enemyTsukeMoves={enemyTsukeMoves}
            arataHighlights={arataHighlights}
            lastMoveHighlights={lastMoveHighlights}
            gizokuMode={gizokuMode}
            onCellClick={(r, c) => void handleCellClick(r, c)}
            onCellLongPress={(r, c) => setInspectCell(state.board[r][c].stack.length > 0 ? [r, c] : null)}
            enemyPreviewCell={previewCell}
            enemyPreviewMoves={previewMoves}
            flipped={you === "white"}
          />
        </div>
        {panelFor(you)}
      </div>

      {/* 取る / ツケる / 謀る */}
      {pendingChoice && !boushouTargets && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-2xl shadow-xl p-6 w-72 flex flex-col gap-4">
            <p className="text-center font-bold text-gray-800">どうしますか？</p>
            <p className="text-center text-sm text-gray-500">相手の駒の上に移動します</p>
            <button onClick={() => executeMove(pendingChoice.fromRow, pendingChoice.fromCol, pendingChoice.toRow, pendingChoice.toCol, "capture")}
              className="py-3 bg-red-600 text-white font-bold rounded-lg hover:bg-red-700 transition">取る（敵駒を除去）</button>
            <button onClick={() => executeMove(pendingChoice.fromRow, pendingChoice.fromCol, pendingChoice.toRow, pendingChoice.toCol, "tsuke_enemy")}
              className="py-3 bg-blue-600 text-white font-bold rounded-lg hover:bg-blue-700 transition">ツケる（重ねる）</button>
            {pendingBoushouTargets.length > 0 && (
              <button onClick={() => setBoushouTargets(pendingBoushouTargets)}
                className="py-3 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition">謀る（相手駒を寝返らせる）</button>
            )}
            <button onClick={() => setPendingChoice(null)} className="py-2 text-gray-500 text-sm hover:text-gray-800">キャンセル</button>
          </div>
        </div>
      )}

      {pendingChoice && boushouTargets && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-2xl shadow-xl p-6 w-72 flex flex-col gap-4">
            <p className="text-center font-bold text-gray-800">どの駒を寝返らせますか？</p>
            <p className="text-center text-sm text-gray-500">選んだ敵駒と手駒の同種駒が入れ替わります</p>
            {boushouTargets.map(({ index, piece }) => (
              <button key={index} onClick={() => executeBoushou(index)}
                className="py-3 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition">
                {index === 0 ? "最下段" : `下から${index + 1}段目`}の「{piece.type}」を寝返らせる
              </button>
            ))}
            <button onClick={() => setBoushouTargets(null)} className="py-2 text-gray-500 text-sm hover:text-gray-800">← 戻る</button>
          </div>
        </div>
      )}

      {inspectStack !== null && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" onClick={() => setInspectCell(null)}>
          <div className="bg-white rounded-2xl shadow-xl p-6 w-64 flex flex-col gap-3" onClick={e => e.stopPropagation()}>
            <p className="text-center font-bold text-gray-800">スタック確認</p>
            {inspectStack.length === 0 ? (
              <p className="text-center text-gray-400 text-sm">このマスは空です</p>
            ) : (
              <div className="flex flex-col gap-2">
                {[...inspectStack].reverse().map((piece, i) => (
                  <div key={i} className={`flex items-center gap-3 px-3 py-2 rounded-lg border ${piece.owner === "black" ? "bg-gray-900 text-white border-gray-700" : "bg-white text-gray-900 border-gray-300"}`}>
                    <span className="text-sm font-bold">{piece.type}</span>
                    <span className="text-[10px] opacity-70">{i === 0 ? "最上段" : `下から ${inspectStack.length - i} 段目`} • {piece.owner === "black" ? "黒" : "白"}</span>
                  </div>
                ))}
              </div>
            )}
            <button onClick={() => setInspectCell(null)} className="py-2 bg-gray-100 text-gray-600 hover:bg-gray-200 rounded-lg text-sm font-medium transition">閉じる</button>
          </div>
        </div>
      )}

      {loading && (
        <div className="fixed inset-0 bg-black/10 flex items-center justify-center pointer-events-none">
          <div className="bg-white px-4 py-2 rounded shadow text-sm text-gray-600">処理中...</div>
        </div>
      )}
    </main>

    <button
      onClick={() => (state.game_over ? onLobby() : setConfirm("leave"))}
      className="fixed top-3 right-3 z-40 px-3 py-1.5 bg-white/90 backdrop-blur-sm border border-gray-200 rounded-lg text-xs text-gray-500 hover:text-gray-800 hover:bg-white hover:border-gray-300 shadow-sm transition"
    >
      ← 退出
    </button>

    {confirm && (
      <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-[60]">
        <div role="dialog" aria-modal="true" aria-label={confirm === "resign" ? "投了の確認" : "退出の確認"}
          className="bg-white rounded-2xl shadow-xl p-6 w-80 flex flex-col gap-3">
          {confirm === "leave" && !started ? (
            <>
              <p className="text-center font-bold text-gray-800">対局を取りやめますか？</p>
              <p className="text-center text-sm text-gray-500">まだ始まっていないので、勝ち負けはつきません。</p>
              <div className="flex gap-3">
                <button onClick={() => setConfirm(null)} className="flex-1 py-2.5 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 text-sm font-medium">キャンセル</button>
                <button
                  onClick={() => { setConfirm(null); void runAction(() => online.abort(matchId)).then(ok => { if (ok) onLobby(); }); }}
                  className="flex-1 py-2.5 bg-red-500 text-white rounded-lg hover:bg-red-600 text-sm font-medium"
                >
                  取りやめる
                </button>
              </div>
            </>
          ) : confirm === "resign" ? (
            <>
              <p className="text-center font-bold text-gray-800">投了しますか？</p>
              <p className="text-center text-sm text-gray-500">負けが確定し、対局が終了します。</p>
              <div className="flex gap-3">
                <button onClick={() => setConfirm(null)} className="flex-1 py-2.5 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 text-sm font-medium">キャンセル</button>
                <button
                  onClick={() => { setConfirm(null); void runAction(() => online.resign(matchId)); }}
                  className="flex-1 py-2.5 bg-red-500 text-white rounded-lg hover:bg-red-600 text-sm font-medium"
                >
                  投了する
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="text-center font-bold text-gray-800">対局の途中です</p>
              <p className="text-center text-sm text-gray-500">
                退出しても対局は続き、持ち時間は減っていきます。自分の手番で {disconnectLossS} 秒以上戻らないと負けになります。
                （「オンライン対戦」を開き直すと続きから指せます）
              </p>
              <button
                onClick={() => { setConfirm(null); void runAction(() => online.resign(matchId)).then(ok => { if (ok) onLobby(); }); }}
                className="py-2.5 bg-red-500 text-white rounded-lg hover:bg-red-600 text-sm font-medium"
              >
                投了して退出する
              </button>
              <button onClick={() => { setConfirm(null); onExit(); }} className="py-2.5 bg-gray-600 text-white rounded-lg hover:bg-gray-700 text-sm font-medium">
                対局を続けたまま退出する
              </button>
              <button onClick={() => setConfirm(null)} className="py-2 text-gray-500 text-sm hover:text-gray-800">キャンセル</button>
            </>
          )}
        </div>
      </div>
    )}
    </>
  );
}
