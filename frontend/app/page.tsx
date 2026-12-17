"use client";

import { useState, useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import {
  GameState, MoveAction, Piece, PieceType,
  Player, GameLevel, GameMode, AiDifficulty, ThinkFactor,
} from "@/types/game";
import { api, ApiError, errorMessage } from "@/lib/api";
import { TUTORIAL_GUIDE, TUTORIAL_STEPS } from "@/lib/tutorial";
import { DIFF_INFO, DIFF_LABEL, THINK_OPTIONS, THINK_SECONDS, thinkLabel } from "@/lib/characters";
import {
  MIN_UNFINISHED_MOVES, clearSharedKifu, getLocation, getServerLocation, keepGameKifu, sharedKifuFrom, subscribeLocation,
} from "@/lib/kifu";
import Board from "@/components/Board";
import GameInfo from "@/components/GameInfo";
import CutIn, { CutInQuote } from "@/components/CutIn";
import KifuList from "@/components/KifuList";
import KifuViewer from "@/components/KifuViewer";
import FavoriteButton from "@/components/FavoriteButton";
import OnlineScreen from "@/components/online/OnlineScreen";
import ProfileScreen from "@/components/ProfileScreen";
import { ONLINE_ENABLED, roomFromLocation } from "@/lib/online";
import { getProfileName, subscribeProfile } from "@/lib/profile";

type Screen =
  | "title"
  | "mode_select"
  | "pvp_rule_select"
  | "ai_difficulty_select"
  | "ai_player_select"     // AI vs Human: 先手/後手/ランダム選択
  | "ai_rule_select"
  | "ai_vs_ai_setup"       // AI同士: 両側の強さを選ぶ画面
  | "ai_vs_ai_rule_select" // AI同士: ルール選択
  | "game"
  | "kifu_list"            // 保存した棋譜の一覧
  | "kifu_view"            // 棋譜の再生（保存した棋譜・終局直後の振り返り。共有リンクは sharedKifu で表示）
  | "online"               // オンライン対戦（components/online。この画面の対局とは別に動く）
  | "profile";             // プロフィール（名前。オンライン対戦で相手に見える）

interface PendingChoice {
  fromRow: number; fromCol: number; toRow: number; toCol: number;
}

const LEVEL_INFO: {
  key: GameLevel;
  label: string;
  placement: string;
  special: string;
  tsuke: string;
  suiTsuke: string;
}[] = [
  { key: "nyumon",  label: "入門編", placement: "確定", special: "なし",   tsuke: "二段", suiTsuke: "なし" },
  { key: "shokyuu", label: "初級編", placement: "確定", special: "弓のみ", tsuke: "二段", suiTsuke: "なし" },
  { key: "chukyuu", label: "中級編", placement: "自由", special: "あり",   tsuke: "二段", suiTsuke: "あり" },
  { key: "joukyuu", label: "上級編", placement: "自由", special: "あり",   tsuke: "三段", suiTsuke: "あり" },
];

/** 終局時にキャラが言うセリフ（引き分け・AI が絡まない対局では空）。AI同士は勝った側 → 負けた側の順 */
function endingQuotes(state: GameState, fallbackDiff: AiDifficulty): CutInQuote[] {
  if (!state.game_over || !state.winner) return [];
  const quote = (side: Player, diff: AiDifficulty | null | undefined): CutInQuote | null => {
    if (!diff) return null;
    const info = DIFF_INFO[diff];
    const won = state.winner === side;
    return {
      name: info.name, text: won ? info.win : info.lose, won,
      label: state.mode === "ai_vs_ai" ? (side === "black" ? "黒" : "白") : undefined,
    };
  };
  if (state.mode === "ai" && (state.ai_player === "black" || state.ai_player === "white")) {
    const q = quote(state.ai_player, state.ai_difficulty ?? fallbackDiff);
    return q ? [q] : [];
  }
  if (state.mode === "ai_vs_ai") {
    const loser: Player = state.winner === "black" ? "white" : "black";
    const diffOf = (p: Player) => (p === "black" ? state.ai_difficulty_black : state.ai_difficulty_white);
    return [quote(state.winner, diffOf(state.winner)), quote(loser, diffOf(loser))]
      .filter((q): q is CutInQuote => q !== null);
  }
  return [];
}

function isSuiPlaced(state: GameState, player: Player): boolean {
  for (const row of state.board)
    for (const cell of row)
      if (cell.stack.some(p => p.type === "帥" && p.owner === player)) return true;
  return false;
}

/** いま AI が指す番か（AI同士は常に AI、AI対戦は AI 側の手番のみ） */
function isAiTurn(state: GameState): boolean {
  if (state.game_over) return false;
  if (state.mode === "ai_vs_ai") return true;
  return state.mode === "ai" && !!state.ai_player && state.current_player === state.ai_player;
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

/**
 * AI に 1 手指させる。通信エラーは 2 回まで自動で再試行する。
 * 400（サーバー側ではすでに手番が進んでいる等）のときは最新状態を取り直して続行する。
 */
async function requestAiMove(prev: GameState, isCancelled: () => boolean): Promise<GameState> {
  const waits = [1000, 2000];
  for (let attempt = 0; ; attempt++) {
    try {
      return await api.aiMove(prev.game_id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 400) {
        const fresh = await api.getState(prev.game_id);
        const progressed =
          fresh.game_over || !isAiTurn(fresh) ||
          fresh.current_player !== prev.current_player || fresh.phase !== prev.phase ||
          JSON.stringify(fresh.board) !== JSON.stringify(prev.board);
        if (progressed) return fresh;
        throw e;
      }
      if (e instanceof ApiError && e.status === 404) throw e;
      if (attempt >= waits.length || isCancelled()) throw e;
      await sleep(waits[attempt]);
      if (isCancelled()) throw e;
    }
  }
}

// 再読み込み・アプリ切替後に対局へ復帰するため、対局IDをブラウザに保存する
const SAVED_GAME_KEY = "gungi:lastGameId";
function saveGameId(id: string | null) {
  try {
    if (id) localStorage.setItem(SAVED_GAME_KEY, id);
    else localStorage.removeItem(SAVED_GAME_KEY);
  } catch { /* プライベートモード等で使えない場合は保存しない */ }
}
function loadGameId(): string | null {
  try { return localStorage.getItem(SAVED_GAME_KEY); } catch { return null; }
}

export default function Home() {
  const [screen, setScreen] = useState<Screen>("title");
  // 起動時の対局の復帰（非同期）が、オンライン対戦の画面を上書きしないように今の画面を覚えておく
  const screenRef = useRef<Screen>("title");
  useEffect(() => { screenRef.current = screen; }, [screen]);
  // オンライン対戦: 招待リンク（?room=）で開いた部屋
  const [onlineRoom, setOnlineRoom] = useState<string | null>(null);
  // プロフィール: 付けた名前（タイトルに出す）と、プロフィールを閉じたときに戻る画面
  const profileName = useSyncExternalStore(subscribeProfile, getProfileName, () => "");
  const [profileBack, setProfileBack] = useState<"title" | "online">("title");
  const [gameState, setGameState] = useState<GameState | null>(null);
  const [gameMode, setGameMode] = useState<GameMode>("pvp");
  const [aiDifficulty, setAiDifficulty] = useState<AiDifficulty>("easy");
  // AI同士モード用
  const [aiDifficultyBlack, setAiDifficultyBlack] = useState<AiDifficulty>("easy");
  const [aiDifficultyWhite, setAiDifficultyWhite] = useState<AiDifficulty>("easy");
  const [thinkFactor, setThinkFactor] = useState<ThinkFactor>(1);   // AI同士: 思考時間の倍率
  // AI vs Human: 人間が担当する陣（"black"=先手, "white"=後手, "random"=ランダム）
  const [humanPlayer, setHumanPlayer] = useState<Player | "random">("black");

  const [selectedCell, setSelectedCell] = useState<[number, number] | null>(null);
  const [highlights, setHighlights] = useState<[number, number][]>([]);
  const [enemyTsukeMoves, setEnemyTsukeMoves] = useState<[number, number][]>([]);
  // 相手駒の移動範囲プレビュー
  const [enemyPreviewCell, setEnemyPreviewCell] = useState<[number, number] | null>(null);
  const [enemyPreviewMoves, setEnemyPreviewMoves] = useState<[number, number][]>([]);
  const [pendingChoice, setPendingChoice] = useState<PendingChoice | null>(null);

  const [selectedHandPiece, setSelectedHandPiece] = useState<PieceType | null>(null);
  const [arataHighlights, setArataHighlights] = useState<[number, number][]>([]);

  const [gizokuMode, setGizokuMode] = useState(false);
  // スタック確認中のマス（盤面が更新されても最新のスタックを表示する）
  const [inspectCell, setInspectCell] = useState<[number, number] | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [showHomeConfirm, setShowHomeConfirm] = useState(false);
  // 待った・投了の確認（押し間違い防止）
  const [confirmAction, setConfirmAction] = useState<"undo" | "resign" | null>(null);
  // 謀の寝返り：対象選択モーダル用
  const [boushouTargets, setBoushouTargets] = useState<{ index: number; piece: Piece }[] | null>(null);
  // AI の思考中フラグと、自動再試行でも回復しなかったエラー（再試行ボタンで再開）
  const [aiThinking, setAiThinking] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  // タイトル画面に出すお知らせ（対局の復帰に失敗した場合など）
  const [notice, setNotice] = useState<string | null>(null);
  // チュートリアル: 何ステップ目か（null = チュートリアル外）・やり直したときの案内
  const [tutorialStep, setTutorialStep] = useState<number | null>(null);
  const [tutorialNote, setTutorialNote] = useState<string | null>(null);
  // 終局セリフのカットイン（先頭から順に表示。AI同士は2人分）
  const [cutIns, setCutIns] = useState<CutInQuote[]>([]);
  const closeCutIn = useCallback(() => setCutIns(q => q.slice(1)), []);
  // 共有リンク（URL の ?k=... や以前の #kifu=...）で開いた棋譜。リンクの部分がある間はどの画面よりも優先して再生画面を出す
  const sharedKifu = sharedKifuFrom(useSyncExternalStore(subscribeLocation, getLocation, getServerLocation));
  // 棋譜: 再生中の棋譜と戻り先
  const [viewKifu, setViewKifu] = useState<{ kifu: string; back: Screen } | null>(null);
  // 直前に見ていた対局と終局状態（対局中に決着した瞬間だけカットインを出すため）
  const prevGameOverRef = useRef<{ id: string; over: boolean } | null>(null);
  // 1 手指したら課題を判定する（局面から毎回求める）
  const tutorialMoved = tutorialStep !== null && !!gameState && (gameState.move_count > 0 || gameState.game_over);
  const tutorialCleared = tutorialMoved && TUTORIAL_STEPS[tutorialStep].check(gameState);
  const tutorialFailed = tutorialMoved && !tutorialCleared;

  // 表示中の対局ID。ホームに戻った後や別の対局に切り替えた後に届いた古い応答で画面を上書きしないために使う
  const activeGameIdRef = useRef<string | null>(null);
  // 送信中の操作があるか（素早い連続タップで同じ操作が二重送信されるのを防ぐ）
  const busyRef = useRef(false);

  // 選択・ハイライトだけを解除する（AI が指した後も凝モードやスタック確認は維持する）
  const clearSelection = () => {
    setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
    setPendingChoice(null); setSelectedHandPiece(null); setArataHighlights([]);
    setBoushouTargets(null);
    setEnemyPreviewCell(null); setEnemyPreviewMoves([]);
  };

  const clearAll = () => {
    clearSelection();
    setGizokuMode(false); setInspectCell(null); setError(null);
  };

  /** 表示中の対局の応答だけを反映する（古い対局の応答は捨てる） */
  const applyState = (state: GameState): boolean => {
    if (activeGameIdRef.current !== state.game_id) return false;
    setGameState(state);
    return true;
  };

  /** 対局画面を開く（新規・復帰共通）。persist=false の対局（チュートリアル）は再読み込み後に復帰しない */
  const openGame = (state: GameState, persist = true) => {
    activeGameIdRef.current = state.game_id;
    saveGameId(persist ? state.game_id : null);
    setGameState(state); clearAll(); setAiError(null); setAiThinking(false); setNotice(null);
    setCutIns([]);
    setScreen("game");
  };

  /** 対局を閉じてタイトルへ */
  const closeGame = () => {
    // AI同士を観戦の途中でやめたら、サーバーで進めるのも止める（画面を閉じただけなら止めない）
    if (gameState?.mode === "ai_vs_ai" && !gameState.game_over) {
      api.stopAutoplay(gameState.game_id).catch(() => { /* 止められなくても終局すれば止まる */ });
    }
    activeGameIdRef.current = null;
    saveGameId(null);
    setScreen("title"); setGameState(null); clearAll(); setAiError(null); setAiThinking(false);
    setTutorialStep(null); setTutorialNote(null); setCutIns([]);
    setViewKifu(null); clearSharedKifu();
  };

  /** 棋譜を再生する（back: 再生画面を閉じたときに戻る画面） */
  const openKifu = (kifu: string, back: Screen) => {
    setViewKifu({ kifu, back });
    setScreen("kifu_view");
  };

  const closeKifu = () => {
    const back = viewKifu?.back ?? "title";
    setViewKifu(null);
    setScreen(back === "game" && !gameState ? "title" : back);
  };

  // 起動時: 前回の対局が残っていれば復帰する（再読み込み・スマホのアプリ切替対策）。
  // 共有された棋譜のリンクで開いたときは復帰しない（棋譜を閉じた後、再読み込みすれば復帰する）
  useEffect(() => {
    if (sharedKifuFrom(getLocation())) return;
    // 部屋の招待リンク（?room=）で開いたら、オンライン対戦の部屋へ（この端末の対局は復帰しない）
    // （起動時に 1 度だけ URL を読むので、effect の中で画面を切り替えてよい）
    const room = roomFromLocation();
    if (room) {
      /* eslint-disable react-hooks/set-state-in-effect */
      setOnlineRoom(room);
      setScreen("online");
      /* eslint-enable react-hooks/set-state-in-effect */
      return;
    }
    const savedId = loadGameId();
    if (!savedId) return;
    let cancelled = false;
    api.getState(savedId)
      .then(state => {
        // 応答を待つ間に別の画面（オンライン対戦・プロフィール・棋譜など）へ移っていたら、そのままにする
        if (!cancelled && activeGameIdRef.current === null && screenRef.current === "title") openGame(state);
      })
      .catch(e => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) {
          saveGameId(null);
          setNotice("前回の対局データが見つかりませんでした（サーバーが再起動された可能性があります）。新しい対局を始めてください。");
        } else {
          setNotice(`前回の対局を読み込めませんでした: ${errorMessage(e)}`);
        }
      });
    return () => { cancelled = true; };
    // 起動時に一度だけ実行する
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // AI対戦（人間 vs AI）: AI の手番になったら AI に指させる（AI同士はサーバーが進める: 下の effect）
  const aiTriggeringRef = useRef(false);
  useEffect(() => {
    if (screen !== "game") return;
    if (!gameState) return;
    if (gameState.game_over) return;
    if (gameState.mode !== "ai") return;
    if (!gameState.ai_player) return;
    if (aiError) return; // 再試行ボタンが押されるまで止める
    if (!isAiTurn(gameState)) return;
    if (aiTriggeringRef.current) return;

    aiTriggeringRef.current = true;
    // ホームに戻る・別の対局を始める等でこの effect が破棄されたら、以降の応答は画面に反映しない
    let cancelled = false;
    const gameId = gameState.game_id;
    const isStale = () => cancelled || activeGameIdRef.current !== gameId;

    const timer = setTimeout(async () => {
      setAiThinking(true);
      try {
        // セットアップで連続手番が続く場合はループで処理
        let currentState = gameState;
        while (isAiTurn(currentState)) {
          const state = await requestAiMove(currentState, isStale);
          if (isStale()) return;
          setGameState(state);
          clearSelection();
          currentState = state;
        }
      } catch (e) {
        if (!isStale()) setAiError(errorMessage(e));
      } finally {
        setAiThinking(false);
        if (!cancelled) aiTriggeringRef.current = false;
      }
    }, 400);

    return () => {
      cancelled = true;
      clearTimeout(timer);
      aiTriggeringRef.current = false;
    };
    // 手番・対局・終局・エラー状態が変わったときだけ再評価する（盤面の更新ごとには再起動しない）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [screen, gameState?.game_id, gameState?.current_player, gameState?.game_over, gameState?.phase, aiError]);

  // AI同士: 対局はサーバーが最後まで進める（観戦している画面を閉じても・スマホがスリープしても止まらない）。
  // 画面は「次の手まで待つ」要求を繰り返し、届いた局面を映すだけ。アプリに戻ったら待ち直してすぐ最新にする
  useEffect(() => {
    if (screen !== "game" || !gameState || gameState.mode !== "ai_vs_ai" || gameState.game_over || aiError) return;
    const gameId = gameState.game_id;
    let cancelled = false;
    let waiting: AbortController | null = null;
    const isStale = () => cancelled || activeGameIdRef.current !== gameId;
    // スリープ・アプリ切替の後は通信が止まったままのことがあるので、戻ったら待ちをやめて取り直す
    const onVisible = () => { if (document.visibilityState === "visible") waiting?.abort(); };
    document.addEventListener("visibilitychange", onVisible);

    (async () => {
      setAiThinking(true);
      let plies = gameState.kifu?.plies ?? 0;
      let running = false;   // サーバーで進めているのを確かめたか
      let failures = 0;
      try {
        while (!isStale()) {
          let state: GameState;
          try {
            if (!running) {
              state = await api.startAutoplay(gameId);
            } else {
              const ctrl = new AbortController();
              waiting = ctrl;
              const timer = setTimeout(() => ctrl.abort(), 30_000);   // 応答が途切れたまま返らないときに備える
              try {
                state = await api.waitMove(gameId, plies, ctrl.signal);
              } finally {
                clearTimeout(timer);
                waiting = null;
              }
            }
          } catch (e) {
            if (isStale()) return;
            if (e instanceof DOMException && e.name === "AbortError") continue;   // アプリに戻った: すぐ待ち直す
            // 対局が消えた・混み合っている等はそのまま伝える。通信エラー（中継の 502/504 を含む）は少し待って 3 回まで自動でやり直す
            const transient = !(e instanceof ApiError) || e.status === 502 || e.status === 504;
            if (!transient || ++failures > 3) { setAiError(errorMessage(e)); return; }
            await sleep(1000 * failures);
            continue;
          }
          if (running) failures = 0;
          if (isStale()) return;
          const next = state.kifu?.plies ?? 0;
          if (next !== plies || state.game_over || !running) { setGameState(state); clearSelection(); }
          plies = next;
          if (state.game_over) return;
          if (state.autoplay?.error) { setAiError(state.autoplay.error); return; }
          const wasStart = !running;
          running = !!state.autoplay?.running;   // 止まっていたら（サーバーの事情で）次の周で進め直す
          if (wasStart && !running) {
            // 進め始めたのに止まっている（想定外）: 要求を繰り返し送り続けないよう、少し待って 3 回まで
            if (++failures > 3) { setAiError("サーバーで対局を進められませんでした。"); return; }
            await sleep(1000 * failures);
          }
        }
      } finally {
        if (!cancelled) setAiThinking(false);
      }
    })();

    return () => {
      cancelled = true;
      waiting?.abort();
      document.removeEventListener("visibilitychange", onVisible);
      setAiThinking(false);
    };
    // 対局・終局・エラー状態が変わったときだけ始め直す（局面が届くたびには再起動しない）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [screen, gameState?.game_id, gameState?.mode, gameState?.game_over, aiError]);

  /**
   * ユーザー操作を 1 つずつ実行する。送信中は次の操作を受け付けない（二重送信防止）。
   * 応答が届いた時点で別の対局に切り替わっていれば反映しない。
   */
  const runAction = useCallback(async (call: () => Promise<GameState>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setLoading(true);
    try {
      const state = await call();
      if (applyState(state)) clearAll();
    } catch (e) { setError(errorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
    // applyState / clearAll は state setter と ref だけを使うため再生成不要
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSelectLevel = useCallback(async (level: GameLevel) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setLoading(true); setError(null);
    try {
      // "random" の場合はここで解決する
      const resolvedHumanPlayer: Player | undefined =
        gameMode === "ai"
          ? humanPlayer === "random"
            ? (Math.random() < 0.5 ? "black" : "white")
            : humanPlayer
          : undefined;

      const state = await api.newGame(
        level,
        gameMode,
        gameMode === "ai" ? aiDifficulty : undefined,
        gameMode === "ai_vs_ai" ? aiDifficultyBlack : undefined,
        gameMode === "ai_vs_ai" ? aiDifficultyWhite : undefined,
        resolvedHumanPlayer,
        gameMode === "ai_vs_ai" ? thinkFactor : 1,
      );
      openGame(state);
    } catch (e) { setError(errorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
    // openGame は state setter と ref だけを使うため依存に含めない
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameMode, aiDifficulty, aiDifficultyBlack, aiDifficultyWhite, humanPlayer, thinkFactor]);

  // 対局中に決着したら、最後の一手を少し見せてからキャラのセリフをカットインで出す
  // （終局済みの対局を開き直したときは出さない）
  useEffect(() => {
    const prev = prevGameOverRef.current;
    prevGameOverRef.current = gameState ? { id: gameState.game_id, over: gameState.game_over } : null;
    if (!gameState?.game_over || !prev || prev.id !== gameState.game_id || prev.over) return;
    const quotes = endingQuotes(gameState, aiDifficulty);
    if (quotes.length === 0) return;
    const timer = setTimeout(() => setCutIns(quotes), 500);
    return () => clearTimeout(timer);
    // 決着の瞬間（対局ID・終局フラグの変化）だけを見る
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameState?.game_id, gameState?.game_over]);

  // AI同士の観戦中は画面がスリープしないようにする（スマホは画面が消えるとブラウザが止まり、対局も進まなくなるため）
  const watchingAiVsAi = screen === "game" && gameState?.mode === "ai_vs_ai" && !gameState.game_over;
  useEffect(() => {
    if (!watchingAiVsAi || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let disposed = false;
    const acquire = async () => {
      if (disposed || lock || document.visibilityState !== "visible") return;
      try {
        const l = await navigator.wakeLock.request("screen");
        if (disposed) { void l.release(); return; }
        lock = l;
        // 別のアプリに切り替えると自動で解除されるので、戻ってきたら取り直す
        l.addEventListener("release", () => { if (lock === l) lock = null; });
      } catch { /* 省電力モードなどで許可されなかった場合はそのまま */ }
    };
    const onVisibility = () => { void acquire(); };
    void acquire();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", onVisibility);
      void lock?.release();
      lock = null;
    };
  }, [watchingAiVsAi]);

  // 棋譜をこのブラウザに保存する。応答のたびに届く「ここまでの棋譜」を 1 手ごとに上書きするので、
  // 終局した対局だけでなく、途中で閉じた対局やサーバーの再起動で消えた対局も最後の局面まで残る
  // （チュートリアルは棋譜がない。途中の対局は一定の手数を超えてから残す: keepGameKifu）
  const gameKifu = gameState?.kifu ?? null;
  useEffect(() => {
    if (gameKifu && gameState) keepGameKifu(gameState.game_id, gameKifu);
    // 棋譜の文字列が変わったとき（1 手指したとき・対局を開いたとき）だけ保存する
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameKifu?.kifu]);

  // ─── チュートリアル ─────────────────────────────────────────────────
  /** チュートリアルの index ステップ目の局面を用意する（note: やり直し時の案内） */
  const startTutorialStep = useCallback(async (index: number, note: string | null = null) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setLoading(true); setError(null);
    try {
      const step = TUTORIAL_STEPS[index];
      const state = await api.newTutorialGame(step.pieces, step.handBlack);
      openGame(state, false);
      setTutorialStep(index); setTutorialNote(note);
    } catch (e) {
      setError(errorMessage(e));
      setNotice(`チュートリアルを開始できませんでした: ${errorMessage(e)}`);
    }
    finally { busyRef.current = false; setLoading(false); }
    // openGame は state setter と ref だけを使うため依存に含めない
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 課題と違う手を指したら、指した結果を少し見せてから同じ局面でやり直す
  useEffect(() => {
    if (!tutorialFailed || tutorialStep === null) return;
    const note = `おしい！ ${TUTORIAL_STEPS[tutorialStep].retryNote}`;
    const timer = setTimeout(() => { void startTutorialStep(tutorialStep, note); }, 900);
    return () => clearTimeout(timer);
  }, [tutorialFailed, tutorialStep, startTutorialStep]);

  /** チュートリアルを終えたら、そのまま入門編で AI と一局（既定はいちばん弱いゴン） */
  const startFirstAiGame = useCallback(async (diff: AiDifficulty) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setLoading(true); setError(null);
    try {
      const state = await api.newGame("nyumon", "ai", diff, undefined, undefined, "black");
      setTutorialStep(null); setTutorialNote(null);
      setGameMode("ai"); setAiDifficulty(diff); setHumanPlayer("black");
      openGame(state);
    } catch (e) { setError(errorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleResign = useCallback(async () => {
    if (!gameState || isAiTurn(gameState)) return;
    await runAction(() => api.resign(gameState.game_id));
  }, [gameState, runAction]);

  const executeMove = useCallback(async (
    fromRow: number, fromCol: number, toRow: number, toCol: number, action: MoveAction
  ) => {
    if (!gameState) return;
    setPendingChoice(null);
    await runAction(() => api.move(gameState.game_id, fromRow, fromCol, toRow, toCol, action));
  }, [gameState, runAction]);

  const executeArata = useCallback(async (toRow: number, toCol: number) => {
    if (!gameState || !selectedHandPiece) return;
    await runAction(() => api.arata(gameState.game_id, selectedHandPiece, toRow, toCol));
  }, [gameState, selectedHandPiece, runAction]);

  const executeSetupPlace = useCallback(async (toRow: number, toCol: number) => {
    if (!gameState || !selectedHandPiece) return;
    await runAction(() => api.setupPlace(gameState.game_id, selectedHandPiece, toRow, toCol));
  }, [gameState, selectedHandPiece, runAction]);

  const executeBoushou = useCallback(async (targetIndex: number) => {
    if (!gameState || !pendingChoice) return;
    setBoushouTargets(null);
    setPendingChoice(null);
    await runAction(() => api.boushou(
      gameState.game_id,
      pendingChoice.fromRow, pendingChoice.fromCol,
      pendingChoice.toRow, pendingChoice.toCol,
      targetIndex,
    ));
  }, [gameState, pendingChoice, runAction]);

  // 長押しでスタック確認（凝モード不要・モバイル向け）
  const handleCellLongPress = useCallback((row: number, col: number) => {
    if (!gameState) return;
    setInspectCell(gameState.board[row][col].stack.length > 0 ? [row, col] : null);
  }, [gameState]);

  const handleSetupDone = useCallback(async () => {
    if (!gameState || isAiTurn(gameState)) return;
    await runAction(() => api.setupDone(gameState.game_id));
  }, [gameState, runAction]);

  const handleUndo = useCallback(async () => {
    if (!gameState || isAiTurn(gameState)) return;
    await runAction(() => api.undo(gameState.game_id));
  }, [gameState, runAction]);

  const handleHandPieceClick = useCallback(async (type: PieceType) => {
    if (!gameState || busyRef.current) return;
    if (tutorialStep !== null && tutorialCleared) return; // 課題クリア後は「次へ」を待つ
    if (gameState.mode === "ai_vs_ai") return; // 観戦モードは操作不可
    if (isAiTurn(gameState)) return;           // AI の手番中は操作不可
    setError(null);
    if (selectedHandPiece === type) {
      setSelectedHandPiece(null); setArataHighlights([]); return;
    }
    if (gameState.phase === "setup") {
      const suiOnBoard = isSuiPlaced(gameState, gameState.current_player);
      if (!suiOnBoard && type !== "帥") { setError("帥を先に配置してください。"); return; }
    }
    setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
    setSelectedHandPiece(type);
    busyRef.current = true;
    setLoading(true);
    try {
      const endpoint = gameState.phase === "setup"
        ? api.getValidSetupPositions(gameState.game_id)
        : api.getValidArata(gameState.game_id);
      const { valid_positions } = await endpoint;
      setArataHighlights(valid_positions as [number, number][]);
    } catch (e) { setError(errorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
  }, [gameState, selectedHandPiece, tutorialStep, tutorialCleared]);

  const handleCellClick = useCallback(async (row: number, col: number) => {
    if (!gameState || busyRef.current) return;

    // 凝モード: 観戦中・相手の手番・終局後でもスタックを確認できる
    if (gizokuMode) {
      setInspectCell(gameState.board[row][col].stack.length > 0 ? [row, col] : null);
      return;
    }

    if (gameState.game_over) return;
    if (tutorialStep !== null && tutorialCleared) return; // 課題クリア後は「次へ」を待つ
    if (gameState.mode === "ai_vs_ai") return; // 観戦モードはクリック無効
    if (isAiTurn(gameState)) return;           // AI の手番中は人間が駒を動かせない
    setError(null);

    if (gameState.phase === "setup") {
      if (selectedHandPiece) {
        const isValid = arataHighlights.some(([r, c]) => r === row && c === col);
        if (isValid) { await executeSetupPlace(row, col); }
        else { setSelectedHandPiece(null); setArataHighlights([]); }
      }
      return;
    }

    if (selectedHandPiece) {
      const isValid = arataHighlights.some(([r, c]) => r === row && c === col);
      if (isValid) { await executeArata(row, col); }
      else { setSelectedHandPiece(null); setArataHighlights([]); }
      return;
    }

    if (selectedCell && highlights.some(([r, c]) => r === row && c === col)) {
      const isEnemyTsuke = enemyTsukeMoves.some(([r, c]) => r === row && c === col);
      const destStack = gameState.board[row][col].stack;
      const destIsEnemy = destStack.length > 0 && destStack[destStack.length - 1].owner !== gameState.current_player;
      if (isEnemyTsuke && destIsEnemy) {
        setPendingChoice({ fromRow: selectedCell[0], fromCol: selectedCell[1], toRow: row, toCol: col });
      } else {
        await executeMove(selectedCell[0], selectedCell[1], row, col, "auto");
      }
      return;
    }

    if (selectedCell && selectedCell[0] === row && selectedCell[1] === col) {
      setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]); return;
    }

    const stack = gameState.board[row][col].stack;
    if (!stack.length) {
      setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
      setEnemyPreviewCell(null); setEnemyPreviewMoves([]);
      return;
    }
    const topPiece = stack[stack.length - 1];

    if (topPiece.owner !== gameState.current_player) {
      // ── 相手駒タップ → 移動範囲プレビュー ────────────────────────────────
      if (enemyPreviewCell?.[0] === row && enemyPreviewCell?.[1] === col) {
        // 同じセルを再タップ → プレビュー解除
        setEnemyPreviewCell(null); setEnemyPreviewMoves([]);
      } else {
        setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]);
        setSelectedHandPiece(null); setArataHighlights([]);
        busyRef.current = true;
        setLoading(true);
        try {
          const { valid_moves } = await api.getValidMoves(gameState.game_id, row, col);
          setEnemyPreviewCell([row, col]);
          setEnemyPreviewMoves(valid_moves as [number, number][]);
        } catch (e) { setError(errorMessage(e)); }
        finally { busyRef.current = false; setLoading(false); }
      }
      return;
    }

    // ── 自駒タップ → 合法手表示（プレビューをクリア） ────────────────────
    busyRef.current = true;
    setLoading(true);
    try {
      const { valid_moves, enemy_tsuke_moves } = await api.getValidMoves(gameState.game_id, row, col);
      setSelectedCell([row, col]);
      setHighlights(valid_moves as [number, number][]);
      setEnemyTsukeMoves(enemy_tsuke_moves as [number, number][]);
      setSelectedHandPiece(null); setArataHighlights([]);
      setEnemyPreviewCell(null); setEnemyPreviewMoves([]);
    } catch (e) { setError(errorMessage(e)); }
    finally { busyRef.current = false; setLoading(false); }
  }, [
    gameState, selectedCell, highlights, enemyTsukeMoves,
    selectedHandPiece, arataHighlights, gizokuMode, enemyPreviewCell,
    executeMove, executeArata, executeSetupPlace, tutorialStep, tutorialCleared,
  ]);

  // ─── 共通: ホームボタン・確認モーダル・最終手ハイライト ──────────────
  const lastMoveHighlights: [number, number][] = (() => {
    const lm = gameState?.last_move;
    if (!lm) return [];
    const cells: [number, number][] = [[lm.to_row, lm.to_col]];
    if (lm.from_row >= 0) cells.push([lm.from_row, lm.from_col]);
    return cells;
  })();

  // 人間が後手（白）のとき盤を 180° 反転する
  // ai_player === "black" = AI が先手 = 人間が後手
  const boardFlipped = gameState?.mode === "ai" && gameState?.ai_player === "black";

  // チュートリアル: 次にタップする駒・マス・手駒を点滅枠で示す
  const tutorial = screen === "game" && tutorialStep !== null ? TUTORIAL_STEPS[tutorialStep] : null;
  const tutorialHint = tutorial && !tutorialCleared ? tutorial.hint : null;
  const hintCells: [number, number][] = (() => {
    if (!tutorialHint?.from) return [];
    const { from, to } = tutorialHint;
    const pickedHintPiece = selectedCell?.[0] === from[0] && selectedCell?.[1] === from[1];
    if (pickedHintPiece) return to ? [to] : [];
    return [from];
  })();
  const hintHandPiece = tutorialHint?.hand && selectedHandPiece !== tutorialHint.hand ? tutorialHint.hand : null;

  const homeBtn = (
    <button
      onClick={() => setShowHomeConfirm(true)}
      className="fixed top-3 right-3 z-40 px-3 py-1.5 bg-white/90 backdrop-blur-sm border border-gray-200 rounded-lg text-xs text-gray-500 hover:text-gray-800 hover:bg-white hover:border-gray-300 shadow-sm transition"
    >
      ← ホーム
    </button>
  );

  const homeConfirmModal = showHomeConfirm ? (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-[60]">
      <div className="bg-white rounded-2xl shadow-xl p-6 w-72 flex flex-col gap-4">
        <p className="text-center font-bold text-gray-800">タイトルに戻りますか？</p>
        <p className="text-center text-sm text-gray-500">
          {tutorialStep !== null
            ? "チュートリアルを中断します。"
            : screen === "game" && gameState && !gameState.game_over
              ? `対局が中断されます（続きからは指せません）。${MIN_UNFINISHED_MOVES} 手以上進んだ対局は「棋譜を見る」で途中まで振り返れます。`
              : "タイトル画面に移動します。"}
        </p>
        <div className="flex gap-3">
          <button
            onClick={() => setShowHomeConfirm(false)}
            className="flex-1 py-2.5 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 text-sm font-medium"
          >
            キャンセル
          </button>
          <button
            onClick={() => { setShowHomeConfirm(false); closeGame(); }}
            className="flex-1 py-2.5 bg-red-500 text-white rounded-lg hover:bg-red-600 text-sm font-medium"
          >
            戻る
          </button>
        </div>
      </div>
    </div>
  ) : null;

  const actionConfirmModal = confirmAction ? (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-[60]">
      <div role="dialog" aria-modal="true" aria-label={confirmAction === "undo" ? "待ったの確認" : "投了の確認"}
        className="bg-white rounded-2xl shadow-xl p-6 w-72 flex flex-col gap-4">
        <p className="text-center font-bold text-gray-800">
          {confirmAction === "undo" ? "待ったしますか？" : "投了しますか？"}
        </p>
        <p className="text-center text-sm text-gray-500">
          {confirmAction === "undo"
            ? (gameState?.mode === "ai" ? "直前の自分の手（と AI の応手）を取り消します。" : "直前の手を取り消します。")
            : "負けが確定し、対局が終了します。"}
        </p>
        <div className="flex gap-3">
          <button
            onClick={() => setConfirmAction(null)}
            className="flex-1 py-2.5 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 text-sm font-medium"
          >
            キャンセル
          </button>
          <button
            onClick={() => {
              const a = confirmAction;
              setConfirmAction(null);
              if (a === "undo") handleUndo(); else handleResign();
            }}
            className={`flex-1 py-2.5 text-white rounded-lg text-sm font-medium ${
              confirmAction === "undo" ? "bg-orange-500 hover:bg-orange-600" : "bg-red-500 hover:bg-red-600"
            }`}
          >
            {confirmAction === "undo" ? "待った" : "投了する"}
          </button>
        </div>
      </div>
    </div>
  ) : null;

  // ─── ルール選択画面（PvP/AI 共通） ──────────────────────────────────
  const renderRuleSelect = (backScreen: Screen) => (
    <>
    <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-5 p-4 overflow-x-hidden w-full">
      <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀</h1>
      <p className="text-lg text-gray-600">どのルールで遊びますか？</p>
      <div className="flex flex-col gap-3 w-full max-w-md">
        {LEVEL_INFO.map(({ key, label, placement, special, tsuke, suiTsuke }) => (
          <button
            key={key}
            onClick={() => handleSelectLevel(key)}
            disabled={loading}
            className="flex flex-col items-stretch text-left rounded-xl overflow-hidden border-2 border-blue-400 hover:border-blue-600 hover:shadow-lg transition disabled:opacity-50 focus:outline-none"
          >
            <div className="bg-blue-600 text-white px-4 py-2 font-bold text-base">{label}</div>
            <div className="bg-white px-4 py-3">
              <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm text-gray-700">
                <div><span className="text-gray-400">初期配置：</span><span className="font-medium">{placement}</span></div>
                <div><span className="text-gray-400">特殊駒：</span><span className="font-medium">{special}</span></div>
                <div><span className="text-gray-400">ツケ：</span><span className="font-medium">{tsuke}</span></div>
                <div><span className="text-gray-400">師ツケ：</span><span className="font-medium">{suiTsuke}</span></div>
              </div>
            </div>
          </button>
        ))}
      </div>
      <button onClick={() => setScreen(backScreen)} className="text-sm text-gray-400 hover:text-gray-600 underline mt-1">← 戻る</button>
      {error && <p className="text-red-500 text-sm">{error}</p>}
    </main>
    {homeBtn}{homeConfirmModal}
    </>
  );

  // ─── Screens ────────────────────────────────────────────────────────

  if (sharedKifu) {
    return (
      <>
      <KifuViewer
        key={sharedKifu}
        kifu={sharedKifu}
        onBack={clearSharedKifu}
        backLabel={screen === "game" && gameState ? "← 対局画面に戻る" : "← 閉じる"}
      />
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  if (screen === "online") {
    return (
      <OnlineScreen
        initialRoom={onlineRoom}
        onExit={() => { setOnlineRoom(null); setScreen("title"); }}
        onOpenProfile={() => { setProfileBack("online"); setScreen("profile"); }}
      />
    );
  }

  if (screen === "profile") {
    return (
      <ProfileScreen
        onBack={() => setScreen(profileBack)}
        backLabel={profileBack === "online" ? "← オンライン対戦に戻る" : "← 戻る"}
      />
    );
  }

  if (screen === "title") {
    return (
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-8 p-4 w-full">
        <h1 className="text-4xl sm:text-5xl font-bold tracking-widest text-gray-800">軍儀 <span className="text-lg font-normal text-gray-400">ver 26</span></h1>
        <p className="text-gray-500 text-sm">HUNTER×HUNTER の思考型ボードゲーム</p>
        {ONLINE_ENABLED && (
          <button
            onClick={() => { setNotice(null); setOnlineRoom(null); setScreen("online"); }}
            data-testid="title-online"
            className="w-72 max-w-full px-6 py-3 bg-green-600 text-white rounded-xl hover:bg-green-700 transition shadow-lg flex flex-col items-center"
          >
            <span className="text-xl">オンライン対戦</span>
            <span className="text-xs text-green-100">知らない人・友だちとネットで対局</span>
          </button>
        )}
        <button
          onClick={() => { setNotice(null); setScreen("mode_select"); }}
          className={`w-72 max-w-full px-6 py-4 bg-blue-600 text-white text-xl rounded-xl hover:bg-blue-700 transition shadow-lg ${ONLINE_ENABLED ? "-mt-4" : ""}`}
        >
          ゲームを始める
        </button>
        <button
          onClick={() => { setNotice(null); void startTutorialStep(0); }}
          className="-mt-4 px-6 py-2 bg-white border-2 border-blue-300 text-blue-700 rounded-xl hover:bg-blue-50 transition shadow-sm flex flex-col items-center"
        >
          <span className="text-[11px] text-blue-500">はじめての方へ</span>
          <span className="font-bold">チュートリアル（約3分）</span>
        </button>
        <button
          onClick={() => { setNotice(null); setScreen("kifu_list"); }}
          className="-mt-4 px-6 py-2 text-sm text-gray-600 hover:text-gray-900 underline underline-offset-4"
        >
          棋譜を見る（終わった対局の振り返り）
        </button>
        <button
          onClick={() => { setNotice(null); setProfileBack("title"); setScreen("profile"); }}
          data-testid="title-profile"
          className="-mt-4 flex items-center gap-2 max-w-full pl-1.5 pr-4 py-1.5 bg-white border-2 border-gray-200 rounded-full hover:bg-gray-50 transition shadow-sm"
        >
          <span className="w-7 h-7 rounded-full bg-blue-600 text-white text-sm font-bold flex items-center justify-center shrink-0" aria-hidden>
            {profileName ? [...profileName][0] : "？"}
          </span>
          <span className="text-sm text-gray-700 truncate">
            {profileName ? <>プロフィール：<b>{profileName}</b></> : "プロフィール（名前を決める）"}
          </span>
        </button>
        {notice && <p className="max-w-sm text-center text-sm text-red-500">{notice}</p>}
      </main>
    );
  }

  if (screen === "mode_select") {
    return (
      <>
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-8 p-4 overflow-x-hidden w-full">
        <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀</h1>
        <p className="text-lg text-gray-600">対戦モードを選択してください</p>
        <div className="flex flex-col gap-4 w-full max-w-xs">
          {ONLINE_ENABLED && (
            <button
              onClick={() => { setOnlineRoom(null); setScreen("online"); }}
              data-testid="mode-online"
              className="flex flex-col items-start px-6 py-5 bg-white border-2 border-green-600 rounded-xl hover:bg-green-50 transition shadow"
            >
              <span className="text-lg font-bold text-green-700">オンライン対戦</span>
              <span className="text-xs text-gray-500 mt-1">知らない人・友だちとネットで対局します</span>
            </button>
          )}
          <button
            onClick={() => { setGameMode("pvp"); setScreen("pvp_rule_select"); }}
            className="flex flex-col items-start px-6 py-5 bg-white border-2 border-blue-500 rounded-xl hover:bg-blue-50 transition shadow"
          >
            <span className="text-lg font-bold text-blue-700">プレイヤー同士で対戦</span>
            <span className="text-xs text-gray-500 mt-1">同じ画面で2人対戦します</span>
          </button>
          <button
            onClick={() => { setGameMode("ai"); setScreen("ai_difficulty_select"); }}
            className="flex flex-col items-start px-6 py-5 bg-white border-2 border-amber-500 rounded-xl hover:bg-amber-50 transition shadow"
          >
            <span className="text-lg font-bold text-amber-700">AIと対戦</span>
            <span className="text-xs text-gray-500 mt-1">コンピューターと対戦します（α版）</span>
          </button>
          <button
            onClick={() => { setGameMode("ai_vs_ai"); setScreen("ai_vs_ai_setup"); }}
            className="flex flex-col items-start px-6 py-5 bg-white border-2 border-purple-500 rounded-xl hover:bg-purple-50 transition shadow"
          >
            <span className="text-lg font-bold text-purple-700">AI同士対戦（観戦）</span>
            <span className="text-xs text-gray-500 mt-1">AI同士の対局を観戦します</span>
          </button>
        </div>
      </main>
      {homeBtn}{homeConfirmModal}
    </>
    );
  }

  if (screen === "pvp_rule_select") return renderRuleSelect("mode_select");

  if (screen === "kifu_list") {
    return (
      <>
      <KifuList onOpen={(kifu) => openKifu(kifu, "kifu_list")} onBack={() => setScreen("title")} />
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  if (screen === "kifu_view" && viewKifu) {
    return (
      <>
      <KifuViewer
        key={viewKifu.kifu}
        kifu={viewKifu.kifu}
        onBack={closeKifu}
        backLabel={viewKifu.back === "game" ? "← 対局画面に戻る" : viewKifu.back === "kifu_list" ? "← 棋譜の一覧へ" : "← タイトルへ"}
      />
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  // ── AI同士: 強さ設定画面 ────────────────────────────────────────────────────
  if (screen === "ai_vs_ai_setup") {
    const DIFF_OPTIONS: { key: AiDifficulty; label: string; desc: string }[] =
      (["hard", "normal", "easy"] as AiDifficulty[]).map((key) => ({
        key, label: DIFF_INFO[key].name, desc: DIFF_INFO[key].strength,
      }));
    return (
      <>
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-6 p-4 overflow-x-hidden w-full">
        <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀</h1>
        <p className="text-lg text-gray-600">AI同士の強さを設定してください</p>

        <div className="flex flex-col sm:flex-row gap-6 w-full max-w-lg">
          {/* 黒陣（先手） */}
          <div className="flex-1 bg-white rounded-xl border-2 border-gray-300 p-4 flex flex-col gap-3">
            <p className="text-center font-bold text-gray-800">黒陣（先手）</p>
            {DIFF_OPTIONS.map(({ key, label, desc }) => (
              <button
                key={key}
                onClick={() => setAiDifficultyBlack(key)}
                className={`w-full py-2.5 rounded-lg text-sm font-bold border-2 transition ${
                  aiDifficultyBlack === key
                    ? "bg-gray-900 text-white border-gray-900"
                    : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
                }`}
              >
                {label}
                <span className="ml-1 text-xs font-normal opacity-60">（{desc}）</span>
              </button>
            ))}
          </div>

          {/* 白陣（後手） */}
          <div className="flex-1 bg-white rounded-xl border-2 border-gray-300 p-4 flex flex-col gap-3">
            <p className="text-center font-bold text-gray-800">白陣（後手）</p>
            {DIFF_OPTIONS.map(({ key, label, desc }) => (
              <button
                key={key}
                onClick={() => setAiDifficultyWhite(key)}
                className={`w-full py-2.5 rounded-lg text-sm font-bold border-2 transition ${
                  aiDifficultyWhite === key
                    ? "bg-white text-gray-900 border-gray-900 shadow"
                    : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
                }`}
              >
                {label}
                <span className="ml-1 text-xs font-normal opacity-60">（{desc}）</span>
              </button>
            ))}
          </div>
        </div>

        {/* 思考時間（じっくり考えた対局は終わると棋譜に保存され、あとで振り返れる） */}
        <div className="w-full max-w-lg bg-white rounded-xl border-2 border-gray-300 p-4 flex flex-col gap-3" data-testid="think-time">
          <p className="text-center font-bold text-gray-800">思考時間</p>
          <div className="flex gap-2">
            {THINK_OPTIONS.map(({ factor, label, desc }) => (
              <button
                key={factor}
                onClick={() => setThinkFactor(factor)}
                className={`flex-1 py-2 rounded-lg border-2 transition flex flex-col items-center ${
                  thinkFactor === factor
                    ? "bg-purple-600 text-white border-purple-600"
                    : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
                }`}
              >
                <span className="text-sm font-bold">{label}</span>
                <span className="text-[10px] opacity-70">{desc}</span>
              </button>
            ))}
          </div>
          <p className="text-xs text-gray-500 text-center">
            1手 最大 {Math.max(THINK_SECONDS[aiDifficultyBlack], THINK_SECONDS[aiDifficultyWhite]) * thinkFactor} 秒
            {thinkFactor > 1 && "（長く考えるほど強くなるのは主にコムギ）"}
          </p>
          {thinkFactor > 1 && (
            <p className="text-xs text-purple-700 bg-purple-50 rounded-lg px-3 py-2 leading-relaxed">
              1局に長い時間がかかりますが、対局はサーバーで進むので、アプリを閉じてもスリープしても止まりません（開き直すと続きから観戦できます）。
              対局は自動で棋譜に保存され、タイトルの「棋譜を見る」からあとで振り返れます。
            </p>
          )}
        </div>

        <button
          onClick={() => setScreen("ai_vs_ai_rule_select")}
          className="px-10 py-3 bg-purple-600 text-white text-base font-bold rounded-xl hover:bg-purple-700 transition shadow-lg"
        >
          次へ → ルール選択
        </button>
        <button onClick={() => setScreen("mode_select")} className="text-sm text-gray-400 hover:text-gray-600 underline">← 戻る</button>
      </main>
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  if (screen === "ai_vs_ai_rule_select") return renderRuleSelect("ai_vs_ai_setup");

  if (screen === "ai_difficulty_select") {
    return (
      <>
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-8 p-4 overflow-x-hidden w-full">
        <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀</h1>
        <p className="text-lg text-gray-600">誰と対戦しますか？</p>
        <div className="flex flex-col gap-4 w-full max-w-xs">
          {(["hard", "normal", "easy"] as AiDifficulty[]).map((diff) => {
            const { name, strength } = DIFF_INFO[diff];
            return (
              <button key={diff} onClick={() => { setAiDifficulty(diff); setScreen("ai_player_select"); }}
                className="px-6 py-4 bg-white border-2 border-amber-500 rounded-xl hover:bg-amber-50 transition shadow font-bold text-amber-700 text-lg">
                {name}
                <span className="ml-1 text-sm font-normal opacity-70">（{strength}）</span>
              </button>
            );
          })}
        </div>
        <button onClick={() => setScreen("mode_select")} className="text-sm text-gray-400 hover:text-gray-600 underline">← 戻る</button>
      </main>
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  // ── AI vs Human: 先手/後手/ランダム 選択画面 ──────────────────────────────────
  if (screen === "ai_player_select") {
    const OPTIONS: { value: Player | "random"; label: string; sub: string; bg: string; border: string; text: string }[] = [
      {
        value: "black",
        label: "先手（黒陣）",
        sub: "あなたが最初に動きます",
        bg: "bg-gray-900", border: "border-gray-900", text: "text-white",
      },
      {
        value: "white",
        label: "後手（白陣）",
        sub: "AIが先に動きます",
        bg: "bg-white", border: "border-gray-400", text: "text-gray-900",
      },
      {
        value: "random",
        label: "ランダム",
        sub: "先手・後手をランダムで決定",
        bg: "bg-gradient-to-r from-gray-900 to-white", border: "border-amber-400", text: "text-amber-700",
      },
    ];
    return (
      <>
      <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-6 p-4 overflow-x-hidden w-full">
        <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀</h1>
        <p className="text-lg text-gray-600">先手・後手を選んでください</p>
        <div className="flex flex-col gap-4 w-full max-w-xs">
          {OPTIONS.map(({ value, label, sub, bg, border, text }) => (
            <button
              key={value}
              onClick={() => { setHumanPlayer(value); setScreen("ai_rule_select"); }}
              className={`
                flex flex-col items-start px-6 py-5 rounded-xl border-2 shadow transition
                hover:brightness-95
                ${humanPlayer === value ? "ring-4 ring-blue-400 scale-[1.02]" : ""}
                ${bg} ${border}
              `}
            >
              <span className={`text-lg font-bold ${text}`}>{label}</span>
              <span className="text-xs text-gray-400 mt-1">{sub}</span>
            </button>
          ))}
        </div>
        <button onClick={() => setScreen("ai_difficulty_select")} className="text-sm text-gray-400 hover:text-gray-600 underline">← 戻る</button>
      </main>
      {homeBtn}{homeConfirmModal}
      </>
    );
  }

  if (screen === "ai_rule_select") return renderRuleSelect("ai_player_select");

  // ─── ゲーム画面 ─────────────────────────────────────────────────────
  const inspectStack: Piece[] | null =
    inspectCell && gameState ? gameState.board[inspectCell[0]][inspectCell[1]].stack : null;

  // 謀の寝返り発動条件チェック: 動かす駒が謀で、ツケ先に手駒と同種の敵駒があるとき
  const pendingBoushouTargets: { index: number; piece: Piece }[] = (() => {
    if (!pendingChoice || !gameState) return [];
    const srcStack = gameState.board[pendingChoice.fromRow][pendingChoice.fromCol]?.stack ?? [];
    if (srcStack[srcStack.length - 1]?.type !== "謀") return [];
    const destStack = gameState.board[pendingChoice.toRow][pendingChoice.toCol]?.stack ?? [];
    const enemyPlayer = gameState.current_player === "black" ? "white" : "black";
    const handTypes = new Set((gameState.hand_pieces[gameState.current_player] ?? []).map(p => p.type));
    return destStack
      .map((piece, index) => ({ index, piece }))
      .filter(({ piece }) => piece.owner === enemyPlayer && handTypes.has(piece.type));
  })();

  return (
    <>
    <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center p-2 sm:p-4 gap-3 overflow-x-hidden w-full">
      <h1 className="text-xl sm:text-2xl font-bold tracking-widest text-gray-800">軍儀</h1>

      {gameState && (
        <>
          {/* チュートリアル: 説明と課題 */}
          {tutorial && tutorialStep !== null && (
            <div className="w-full max-w-md bg-white rounded-xl shadow border-2 border-blue-300 p-3 text-sm" data-testid="tutorial-panel">
              <div className="flex items-center justify-between gap-2">
                <p className="font-bold text-blue-700">{tutorialStep + 1}. {tutorial.title}</p>
                <div className="flex gap-1 shrink-0" aria-label={`${TUTORIAL_STEPS.length} ステップ中 ${tutorialStep + 1}`}>
                  {TUTORIAL_STEPS.map((_, i) => (
                    <span key={i} className={`w-2 h-2 rounded-full ${i < tutorialStep || (i === tutorialStep && tutorialCleared) ? "bg-blue-500" : i === tutorialStep ? "bg-blue-200 ring-1 ring-blue-500" : "bg-gray-200"}`} />
                  ))}
                </div>
              </div>
              {/* 案内役（コムギ）のセリフ: 説明 → 外したときの案内 → できたときのひとこと */}
              <div className="mt-2 flex items-start gap-2">
                <span className="shrink-0 w-11 h-11 rounded-full bg-amber-100 border-2 border-amber-400 flex items-center justify-center text-[10px] leading-none whitespace-nowrap font-bold text-amber-800">
                  {TUTORIAL_GUIDE}
                </span>
                <p className={`flex-1 rounded-2xl rounded-tl-sm border px-3 py-2 leading-relaxed ${
                  tutorialFailed || (!tutorialCleared && tutorialNote) ? "bg-rose-50 border-rose-200 text-rose-900" : "bg-amber-50 border-amber-200 text-gray-800"
                }`}>
                  {tutorialCleared
                    ? tutorial.success
                    : tutorialFailed
                      ? `おしい！ ${tutorial.retryNote}`
                      : tutorialNote ?? tutorial.lead}
                </p>
              </div>
              {!tutorialCleared ? (
                <p className="mt-2 font-bold text-gray-900">▶ {tutorial.task}</p>
              ) : tutorialStep + 1 < TUTORIAL_STEPS.length ? (
                <button
                  onClick={() => void startTutorialStep(tutorialStep + 1)}
                  className="mt-2 w-full py-2.5 bg-blue-600 text-white font-bold rounded-lg hover:bg-blue-700 transition"
                >
                  できた！ 次へ →
                </button>
              ) : (
                <div className="mt-2 flex flex-col gap-2">
                  <button
                    onClick={() => void startFirstAiGame("easy")}
                    className="w-full py-2.5 bg-amber-500 text-white font-bold rounded-lg hover:bg-amber-600 transition flex flex-col items-center"
                  >
                    <span className="text-base">早速一局！</span>
                    <span className="text-xs font-normal">相手：{DIFF_LABEL.easy}</span>
                  </button>
                  <button
                    onClick={() => void startFirstAiGame("hard")}
                    className="w-full py-2 bg-white border-2 border-amber-400 text-amber-700 text-sm font-bold rounded-lg hover:bg-amber-50 transition"
                  >
                    {DIFF_LABEL.hard}と打つ
                  </button>
                  <button onClick={closeGame} className="w-full py-1.5 text-gray-500 text-sm hover:text-gray-800">
                    タイトルへ戻る
                  </button>
                </div>
              )}
            </div>
          )}

          {/* ゲームオーバー表示（チュートリアル中は上のパネルで案内する） */}
          {gameState.game_over && !tutorial && (
            <div className="text-center bg-white rounded-xl shadow px-6 py-3">
              <p className="text-lg font-bold text-red-600">ゲーム終了</p>
              {gameState.winner
                ? <p className="text-sm mt-1"><span className="font-semibold">{gameState.winner === "black" ? "黒陣" : "白陣"}</span> の勝利！</p>
                : <p className="text-sm mt-1">
                    {gameState.end_reason === "move_limit"
                      ? `手数上限（${gameState.move_count}手）に達したため引き分け`
                      : "千日手（引き分け）"}
                  </p>
              }
              {gameKifu && gameKifu.plies > 0 && (
                <div className="mt-2 flex flex-wrap items-start justify-center gap-2">
                  <button
                    onClick={() => openKifu(gameKifu.kifu, "game")}
                    className="px-4 py-1.5 bg-purple-600 text-white text-sm font-bold rounded-lg hover:bg-purple-700 transition"
                  >
                    棋譜で振り返る・共有する
                  </button>
                  <FavoriteButton key={gameState.game_id} kifu={gameKifu} saveId={gameState.game_id} />
                </div>
              )}
            </div>
          )}

          {/* AI同士: 観戦バナー */}
          {gameState.mode === "ai_vs_ai" && !gameState.game_over && (
            <div className="bg-purple-50 border-2 border-purple-300 rounded-xl px-4 py-2 text-sm text-purple-700 font-medium text-center w-full">
              🤖 AI同士対戦 観戦中
              <span className="ml-3 text-xs text-purple-500 font-normal">
                黒: {gameState.ai_difficulty_black ? DIFF_LABEL[gameState.ai_difficulty_black] : "?"}　白: {gameState.ai_difficulty_white ? DIFF_LABEL[gameState.ai_difficulty_white] : "?"}
              </span>
              {thinkLabel(gameState.think_factor) && (
                <span className="ml-2 px-2 py-0.5 rounded-full bg-purple-600 text-white text-xs">{thinkLabel(gameState.think_factor)}</span>
              )}
            </div>
          )}

          {/* AI の通信エラー（自動再試行でも回復しなかった場合） */}
          {aiError && !gameState.game_over && (
            <div className="bg-red-50 border-2 border-red-300 rounded-xl px-4 py-2 text-sm text-red-700 w-full flex flex-col sm:flex-row items-center justify-between gap-2">
              <span className="text-center sm:text-left">AI の手を取得できませんでした: {aiError}</span>
              <button
                onClick={() => setAiError(null)}
                className="shrink-0 px-4 py-1.5 bg-red-600 text-white font-bold rounded-lg hover:bg-red-700 transition"
              >
                再試行
              </button>
            </div>
          )}

          {/* setup フェーズバナー */}
          {gameState.phase === "setup" && (
            <div className="bg-yellow-50 border-2 border-yellow-400 rounded-xl p-3 text-sm w-full">
              <p className="font-bold text-yellow-800 text-base mb-1">初期配置フェーズ</p>
              <p className="text-yellow-700 mb-2">
                {!isSuiPlaced(gameState, gameState.current_player)
                  ? "まず帥（スイ）を自陣に配置してください"
                  : "駒を選んで自陣（3列目まで）に配置してください"}
              </p>
              <div className="flex gap-4 text-xs font-medium">
                <span className={`px-2 py-0.5 rounded-full border ${gameState.setup_done.black ? "bg-green-100 border-green-400 text-green-700" : "bg-gray-100 border-gray-300 text-gray-500"}`}>
                  黒: {gameState.setup_done.black ? "済 ✓" : "配置中..."}
                </span>
                <span className={`px-2 py-0.5 rounded-full border ${gameState.setup_done.white ? "bg-green-100 border-green-400 text-green-700" : "bg-gray-100 border-gray-300 text-gray-500"}`}>
                  白: {gameState.setup_done.white ? "済 ✓" : "配置中..."}
                </span>
              </div>
            </div>
          )}

          {/*
            レイアウト（boardFlipped = 人間が後手のとき）:
            ・通常（先手/PvP）: 白パネル → ボード → 黒パネル
            ・反転（後手）:     黒パネル → ボード(反転) → 白パネル
              mobile 縦: 相手パネル(上) → ボード → 自分パネル(下)
              PC 横:     相手パネル(左) | ボード(反転) | 自分パネル(右)
          */}
          {(() => {
            const gizokuReset = () => { setGizokuMode(v => !v); setSelectedCell(null); setHighlights([]); setEnemyTsukeMoves([]); setSelectedHandPiece(null); setArataHighlights([]); setInspectCell(null); };

            const whitePanel = (
              <GameInfo
                state={gameState}
                player="white"
                flipped={!boardFlipped}  // PvP/先手時は lg:rotate-180、後手時は不要
                selectedHandPiece={gameState.current_player === "white" ? selectedHandPiece : null}
                gizokuMode={gizokuMode}
                onHandPieceClick={handleHandPieceClick}
                onGizokuToggle={gizokuReset}
                onResign={() => setConfirmAction("resign")}
                onSetupDone={handleSetupDone}
                onUndo={() => setConfirmAction("undo")}
                error={gameState.current_player === "white" ? error : null}
              />
            );

            const blackPanel = (
              <GameInfo
                state={gameState}
                player="black"
                flipped={false}
                selectedHandPiece={gameState.current_player === "black" ? selectedHandPiece : null}
                gizokuMode={gizokuMode}
                onHandPieceClick={handleHandPieceClick}
                onGizokuToggle={gizokuReset}
                onResign={() => setConfirmAction("resign")}
                onSetupDone={handleSetupDone}
                onUndo={() => setConfirmAction("undo")}
                error={gameState.current_player === "black" ? error : null}
                simple={!!tutorial}
                hintHandPiece={hintHandPiece}
              />
            );

            const boardEl = (
              <div className="flex justify-center items-start w-full lg:w-auto">
                <Board
                  state={gameState}
                  selectedCell={selectedCell}
                  highlights={highlights}
                  enemyTsukeMoves={enemyTsukeMoves}
                  arataHighlights={arataHighlights}
                  lastMoveHighlights={lastMoveHighlights}
                  gizokuMode={gizokuMode}
                  onCellClick={handleCellClick}
                  onCellLongPress={handleCellLongPress}
                  enemyPreviewCell={enemyPreviewCell}
                  enemyPreviewMoves={enemyPreviewMoves}
                  flipped={boardFlipped}
                  hintCells={hintCells}
                />
              </div>
            );

            return (
              <div className="flex flex-col lg:flex-row items-stretch lg:items-start lg:justify-center gap-3 w-full max-w-screen-xl">
                {tutorial ? (
                  // チュートリアル: 相手（白）のパネルは出さない
                  <>{boardEl}{blackPanel}</>
                ) : boardFlipped ? (
                  // 後手（白）視点: 相手(黒)パネルが上/左、自分(白)パネルが下/右
                  <>{blackPanel}{boardEl}{whitePanel}</>
                ) : (
                  // 先手（黒）視点 / PvP: 白パネルが上/左、黒パネルが下/右
                  <>{whitePanel}{boardEl}{blackPanel}</>
                )}
              </div>
            );
          })()}
        </>
      )}

      {/* 取る / ツケる / 謀る 選択モーダル */}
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
              <button
                onClick={() => setBoushouTargets(pendingBoushouTargets)}
                className="py-3 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition"
              >謀る（相手駒を寝返らせる）</button>
            )}
            <button onClick={() => setPendingChoice(null)} className="py-2 text-gray-500 text-sm hover:text-gray-800">キャンセル</button>
          </div>
        </div>
      )}

      {/* 謀り対象選択モーダル */}
      {pendingChoice && boushouTargets && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-2xl shadow-xl p-6 w-72 flex flex-col gap-4">
            <p className="text-center font-bold text-gray-800">どの駒を寝返らせますか？</p>
            <p className="text-center text-sm text-gray-500">選んだ敵駒と手駒の同種駒が入れ替わります</p>
            {boushouTargets.map(({ index, piece }) => (
              <button
                key={index}
                onClick={() => executeBoushou(index)}
                className="py-3 bg-purple-600 text-white font-bold rounded-lg hover:bg-purple-700 transition"
              >
                {index === 0 ? "最下段" : `下から${index + 1}段目`}の「{piece.type}」を寝返らせる
              </button>
            ))}
            <button onClick={() => setBoushouTargets(null)} className="py-2 text-gray-500 text-sm hover:text-gray-800">
              ← 戻る
            </button>
          </div>
        </div>
      )}

      {/* スタック確認モーダル（凝モードでのタップ or 長押しで表示） */}
      {inspectStack !== null && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" onClick={() => setInspectCell(null)}>
          <div className="bg-white rounded-2xl shadow-xl p-6 w-64 flex flex-col gap-3" onClick={e => e.stopPropagation()}>
            <p className="text-center font-bold text-gray-800">スタック確認</p>
            <p className="text-center text-[10px] text-gray-400">タップ外・閉じるで戻る</p>
            {inspectStack.length === 0 ? (
              <p className="text-center text-gray-400 text-sm">このマスは空です</p>
            ) : (
              <div className="flex flex-col gap-2">
                {[...inspectStack].reverse().map((piece, i) => (
                  <div key={i} className={`flex items-center gap-3 px-3 py-2 rounded-lg border ${piece.owner === "black" ? "bg-gray-900 text-white border-gray-700" : "bg-white text-gray-900 border-gray-300"}`}>
                    <div className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold border ${piece.owner === "black" ? "bg-gray-800 text-white border-gray-600" : "bg-gray-50 text-gray-900 border-gray-400"}`}>
                      {piece.type}
                    </div>
                    <div>
                      <p className="text-xs font-semibold">{piece.type}</p>
                      <p className="text-[10px] opacity-70">{i === 0 ? "最上段" : `下から ${inspectStack.length - i} 段目`} • {piece.owner === "black" ? "黒" : "白"}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <button onClick={() => setInspectCell(null)} className="py-2 bg-gray-100 text-gray-600 hover:bg-gray-200 rounded-lg text-sm font-medium transition">閉じる</button>
          </div>
        </div>
      )}

      {/* 観戦中は毎手画面が暗くならないよう、AI同士モードではオーバーレイを出さない */}
      {(loading || (aiThinking && gameState?.mode === "ai")) && (
        <div className="fixed inset-0 bg-black/10 flex items-center justify-center pointer-events-none">
          <div className="bg-white px-4 py-2 rounded shadow text-sm text-gray-600">
            {aiThinking ? "AI 思考中..." : "処理中..."}
          </div>
        </div>
      )}
    </main>
    {homeBtn}{homeConfirmModal}{actionConfirmModal}
    {cutIns.length > 0 && <CutIn key={cutIns.length} quote={cutIns[0]} onClose={closeCutIn} />}
    </>
  );
}
