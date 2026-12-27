"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { GameLevel } from "@/types/game";
import KifuViewer from "@/components/KifuViewer";
import OnlineGame from "@/components/online/OnlineGame";
import { LEVEL_LABEL } from "@/lib/kifu";
import {
  OnlineConfig, OnlineError, RoomView, TimeControlId,
  clearRoomFromLocation, isRoomCode, normalizeRoomCode, online, onlineErrorMessage, roomInviteUrl,
} from "@/lib/online";
import { getProfileName, guestName, subscribeProfile } from "@/lib/profile";
import { resolvePendingMatches } from "@/lib/onlineRecord";
import { MyRating, rankLabel, ratingRecordText } from "@/lib/rating";

interface Props {
  initialRoom: string | null;   // 招待リンク（?room=）で開いたときの部屋の合言葉
  onExit: () => void;           // タイトルへ
  onOpenProfile?: () => void;   // プロフィール（名前を変える）へ
}

type View =
  | { kind: "loading" }
  | { kind: "lobby" }
  | { kind: "queue"; level: GameLevel; waiting: number }
  | { kind: "host"; room: RoomView }
  | { kind: "join"; code: string; room: RoomView | null }
  | { kind: "match"; matchId: string }
  | { kind: "kifu"; kifu: string; matchId: string };

const LEVELS: GameLevel[] = ["nyumon", "shokyuu", "chukyuu", "joukyuu"];
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

/**
 * オンライン対戦の入口（ロビー → 相手待ち → 対局）。
 * - ランダム対局: 同じルールで待っている人と組む（持ち時間は 1 種類）
 * - 部屋: 合言葉（6 文字）を作って相手に送る。相手が入ると対局が始まる
 */
export default function OnlineScreen({ initialRoom, onExit, onOpenProfile }: Props) {
  const [view, setView] = useState<View>({ kind: "loading" });
  const [config, setConfig] = useState<OnlineConfig | null>(null);
  const [level, setLevel] = useState<GameLevel>("nyumon");
  const [timeControl, setTimeControl] = useState<TimeControlId>("normal");
  const [codeInput, setCodeInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);   // 送信中は次の操作を受け付けない（素早い 2 度押しで部屋を 2 つ作らないように）
  const [copied, setCopied] = useState(false);
  // 名前（プロフィールで付けたもの。付けていなければ「ゲスト1234」）
  const profileName = useSyncExternalStore(subscribeProfile, getProfileName, () => "");
  const [guest, setGuest] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    void guestName().then(name => { if (!cancelled) setGuest(name); });
    return () => { cancelled = true; };
  }, []);
  const myName = profileName || guest || "ゲスト";

  // 自分のレーティング（ロビーに戻るたびに読み直す。対局で動いた分を見せるため）
  const [myRating, setMyRating] = useState<MyRating | null>(null);
  const inLobby = view.kind === "lobby" || view.kind === "join";
  useEffect(() => {
    if (!inLobby) return;
    let cancelled = false;
    online.me().then(r => { if (!cancelled) setMyRating(r); }).catch(() => { /* 古いサーバー・通信できない: 出さない */ });
    return () => { cancelled = true; };
  }, [inLobby]);

  /** 失敗したとき: 終わっていない対局があればそこへ戻す。それ以外はメッセージを出す */
  const fail = useCallback((e: unknown) => {
    if (e instanceof OnlineError && e.status === 409 && e.matchId) {
      setView({ kind: "match", matchId: e.matchId });
      return;
    }
    setError(onlineErrorMessage(e));
  }, []);

  // 開いたとき: 設定を読み、終わっていない対局があれば戻る。招待リンクならその部屋へ
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [cfg, active] = await Promise.all([online.config(), online.active()]);
        if (cancelled) return;
        setConfig(cfg);
        void resolvePendingMatches();   // 結果を見ないまま離れた対局を成績に入れる
        if (active.match_id) {
          clearRoomFromLocation();
          setView({ kind: "match", matchId: active.match_id });
        } else if (initialRoom) {
          setView({ kind: "join", code: initialRoom, room: null });
        } else {
          setView({ kind: "lobby" });
        }
      } catch (e) {
        if (cancelled) return;
        setError(onlineErrorMessage(e));
        setView({ kind: "lobby" });
      }
    })();
    return () => { cancelled = true; };
  }, [initialRoom]);

  const toLobby = useCallback((message: string | null = null) => {
    clearRoomFromLocation();
    setNotice(message);
    setError(null);
    setView({ kind: "lobby" });
  }, []);

  // ── ランダム対局: 相手が見つかるまで待つ ────────────────────────────────
  const queueActive = view.kind === "queue";
  useEffect(() => {
    if (!queueActive) return;
    let cancelled = false;
    let ctrl: AbortController | null = null;
    const onVisible = () => { if (document.visibilityState === "visible") ctrl?.abort(); };
    document.addEventListener("visibilitychange", onVisible);
    (async () => {
      let failures = 0;
      while (!cancelled) {
        const c = new AbortController();
        ctrl = c;
        const timer = setTimeout(() => c.abort(), 30_000);
        try {
          const q = await online.queueStatus(20, c.signal);
          if (cancelled) return;
          failures = 0;
          if (q.status === "matched") { setView({ kind: "match", matchId: q.match_id }); return; }
          if (q.status === "none") { toLobby("待ち時間が切れました（画面を離れていた間に待ちが外れました）。もう一度お試しください。"); return; }
          setView(v => (v.kind === "queue" ? { ...v, waiting: q.waiting } : v));
        } catch (e) {
          if (cancelled) return;
          if (e instanceof DOMException && e.name === "AbortError") continue;
          if (++failures > 3) { toLobby(onlineErrorMessage(e)); return; }
          await sleep(1000 * failures);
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
  }, [queueActive, toLobby]);

  // ── 部屋を作った人: 相手が入るまで待つ ──────────────────────────────────
  const hostCode = view.kind === "host" ? view.room.code : null;
  useEffect(() => {
    if (!hostCode) return;
    let cancelled = false;
    let ctrl: AbortController | null = null;
    const onVisible = () => { if (document.visibilityState === "visible") ctrl?.abort(); };
    document.addEventListener("visibilitychange", onVisible);
    (async () => {
      let failures = 0;
      while (!cancelled) {
        const c = new AbortController();
        ctrl = c;
        const timer = setTimeout(() => c.abort(), 30_000);
        try {
          const r = await online.room(hostCode, 20, c.signal);
          if (cancelled) return;
          failures = 0;
          if (r.status === "matched" && r.match_id) { setView({ kind: "match", matchId: r.match_id }); return; }
          if (r.status === "closed") { toLobby("部屋が閉じられました（長い間相手が来なかったか、画面を離れていました）。"); return; }
        } catch (e) {
          if (cancelled) return;
          if (e instanceof DOMException && e.name === "AbortError") continue;
          if (++failures > 3) { toLobby(onlineErrorMessage(e)); return; }
          await sleep(1000 * failures);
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
  }, [hostCode, toLobby]);

  // ── 部屋に入る人: 入る前に部屋の設定を見せる ────────────────────────────
  const joinCode = view.kind === "join" ? view.code : null;
  useEffect(() => {
    if (!joinCode) return;
    let cancelled = false;
    online.room(joinCode)
      .then(r => {
        if (cancelled) return;
        if (r.is_host) { setView({ kind: "host", room: r }); return; }   // 自分の部屋のリンクを開いた
        if (r.match_id) { setView({ kind: "match", matchId: r.match_id }); return; }
        setView(v => (v.kind === "join" && v.code === joinCode ? { ...v, room: r } : v));
      })
      .catch(e => { if (!cancelled) toLobby(onlineErrorMessage(e)); });
    return () => { cancelled = true; };
  }, [joinCode, toLobby]);

  const run = async (fn: () => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true); setError(null); setNotice(null);
    try { await fn(); } catch (e) { fail(e); } finally { busyRef.current = false; setBusy(false); }
  };

  const startRandom = () => run(async () => {
    const q = await online.enqueue(level, getProfileName());
    if (q.status === "matched") setView({ kind: "match", matchId: q.match_id });
    else if (q.status === "waiting") setView({ kind: "queue", level: q.level, waiting: q.waiting });
  });

  const cancelRandom = () => run(async () => {
    const q = await online.dequeue();
    if (q.status === "matched") setView({ kind: "match", matchId: q.match_id });   // 間に合わなかった: 相手が待っている
    else toLobby();
  });

  const createRoom = () => run(async () => {
    const room = await online.createRoom(level, timeControl, getProfileName());
    setCopied(false);
    setView({ kind: "host", room });
  });

  const closeRoom = (code: string) => run(async () => {
    const r = await online.closeRoom(code);
    if (r.match_id) setView({ kind: "match", matchId: r.match_id });
    else toLobby();
  });

  const openJoin = () => {
    const code = normalizeRoomCode(codeInput);
    if (!isRoomCode(code)) { setError("合言葉は 6 文字の英数字です。"); return; }
    setError(null); setNotice(null);
    setView({ kind: "join", code, room: null });
  };

  const joinRoom = (code: string) => run(async () => {
    const r = await online.joinRoom(code, getProfileName());
    clearRoomFromLocation();
    if (r.match_id) setView({ kind: "match", matchId: r.match_id });
  });

  const copyInvite = async (code: string) => {
    const url = roomInviteUrl(code);
    try {
      if (navigator.share) { await navigator.share({ title: "軍儀で対局しましょう", text: `合言葉: ${code}`, url }); return; }
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch { /* 共有をやめた・コピーできない: 合言葉を見て伝えてもらう */ }
  };

  // ── 表示 ──────────────────────────────────────────────────────────────────

  if (view.kind === "match") {
    return (
      <OnlineGame
        key={view.matchId}
        matchId={view.matchId}
        disconnectLossS={config?.disconnect_loss_s ?? 90}
        onLobby={() => toLobby()}
        onExit={onExit}
        onOpenKifu={(kifu) => setView({ kind: "kifu", kifu, matchId: view.matchId })}
      />
    );
  }

  if (view.kind === "kifu") {
    const matchId = view.matchId;
    return (
      <KifuViewer key={view.kifu} kifu={view.kifu} onBack={() => setView({ kind: "match", matchId })} backLabel="← 対局画面に戻る" />
    );
  }

  const backBtn = (onClick: () => void, label = "← 戻る") => (
    <button onClick={onClick} className="text-sm text-gray-400 hover:text-gray-600 underline">{label}</button>
  );

  const nameRow = (
    <div className="flex flex-col gap-0.5 w-full">
      <div className="flex items-center justify-between gap-2 w-full text-sm text-gray-600" data-testid="online-my-name">
        <p className="min-w-0 truncate">あなたの名前: <b className="text-gray-900" data-testid="online-my-name-value">{myName}</b></p>
        {onOpenProfile && (
          <button onClick={onOpenProfile} disabled={busy} data-testid="online-name-change"
            className="shrink-0 text-blue-600 hover:text-blue-800 underline disabled:opacity-50">
            名前を変える
          </button>
        )}
      </div>
      {myRating && (
        <p className="text-sm text-gray-600" data-testid="online-my-rating">
          レーティング <b className="font-mono text-gray-900 tabular-nums">R{myRating.rating}</b>
          <span className="ml-1 font-bold text-gray-900">{rankLabel(myRating.rating)}</span>
          <span className="ml-2 text-xs text-gray-500">{ratingRecordText(myRating)}</span>
        </p>
      )}
    </div>
  );

  const shell = (children: ReactNode) => (
    <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-5 p-4 w-full" data-testid="online-screen">
      <h1 className="text-3xl font-bold tracking-widest text-gray-800">軍儀 <span className="text-base font-normal text-gray-500">オンライン対戦</span></h1>
      {children}
      {notice && <p className="max-w-sm text-center text-sm text-orange-700">{notice}</p>}
      {error && <p className="max-w-sm text-center text-sm text-red-600" data-testid="online-error">{error}</p>}
    </main>
  );

  if (view.kind === "loading") return shell(<p className="text-gray-600">読み込んでいます…</p>);

  if (view.kind === "queue") {
    return shell(
      <div className="flex flex-col items-center gap-4 bg-white rounded-xl shadow p-6 w-full max-w-sm" data-testid="online-queue">
        <div className="w-10 h-10 rounded-full border-4 border-blue-200 border-t-blue-600 animate-spin" aria-hidden />
        <p className="font-bold text-gray-800">相手を探しています…</p>
        <p className="text-sm text-gray-500 text-center">
          {LEVEL_LABEL[view.level]}・{config?.random_time_control.label}
          <br />見つかると自動で対局が始まります。この画面を開いたままお待ちください。
        </p>
        <button onClick={cancelRandom} disabled={busy} className="px-6 py-2 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 disabled:opacity-50">
          探すのをやめる
        </button>
      </div>,
    );
  }

  if (view.kind === "host") {
    const { room } = view;
    return shell(
      <div className="flex flex-col items-center gap-3 bg-white rounded-xl shadow p-6 w-full max-w-sm" data-testid="online-host">
        <p className="text-sm text-gray-500">部屋の合言葉</p>
        <p className="text-4xl font-mono font-bold tracking-[0.3em] text-gray-900" data-testid="online-room-code">{room.code}</p>
        <p className="text-xs text-gray-500">{LEVEL_LABEL[room.level]}・{room.time_control.label}</p>
        <button onClick={() => void copyInvite(room.code)} className="w-full py-2.5 bg-green-600 text-white font-bold rounded-lg hover:bg-green-700">
          {copied ? "招待リンクをコピーしました" : "招待リンクを送る"}
        </button>
        <div className="flex items-center gap-2 text-sm text-gray-600">
          <span className="w-4 h-4 rounded-full border-2 border-blue-200 border-t-blue-600 animate-spin" aria-hidden />
          相手が入るのを待っています（入ると自動で始まります）
        </div>
        <p className="text-[11px] text-gray-500 text-center">
          招待リンクを送ったら、この画面に戻ってきてください。相手が先に入っても、あなたが戻るまで時計は動きません。
          （10 分以上この画面に戻らないと、部屋は閉じます）
        </p>
        <button onClick={() => closeRoom(room.code)} disabled={busy} className="px-6 py-2 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 disabled:opacity-50">
          部屋を閉じる
        </button>
      </div>,
    );
  }

  if (view.kind === "join") {
    const { room, code } = view;
    return shell(
      <div className="flex flex-col items-center gap-3 bg-white rounded-xl shadow p-6 w-full max-w-sm" data-testid="online-join">
        <p className="text-sm text-gray-500">部屋 <span className="font-mono font-bold text-gray-800">{code}</span></p>
        <div className="w-full border-y py-2">{nameRow}</div>
        {room ? (
          <>
            <p className="text-gray-800">{LEVEL_LABEL[room.level]}・{room.time_control.label}</p>
            {room.status === "waiting" ? (
              <button onClick={() => joinRoom(code)} disabled={busy} data-testid="online-join-confirm"
                className="w-full py-3 bg-blue-600 text-white font-bold rounded-lg hover:bg-blue-700 disabled:opacity-50">
                この部屋で対局する
              </button>
            ) : (
              <p className="text-sm text-red-600">{room.status === "closed" ? "この部屋は閉じられました。" : "この部屋はもう対局が始まっています。"}</p>
            )}
          </>
        ) : (
          <p className="text-gray-500 text-sm">部屋を確かめています…</p>
        )}
        {backBtn(() => toLobby(), "← やめる")}
      </div>,
    );
  }

  // ロビー
  return shell(
    <div className="flex flex-col gap-4 w-full max-w-sm" data-testid="online-lobby">
      <div className="bg-white rounded-xl shadow px-4 py-3">{nameRow}</div>

      <div className="bg-white rounded-xl shadow p-4">
        <p className="text-sm font-bold text-gray-700 mb-2">ルール</p>
        <div className="grid grid-cols-4 gap-1.5">
          {LEVELS.map(l => (
            <button key={l} onClick={() => setLevel(l)} aria-pressed={level === l}
              className={`py-2 rounded-lg text-sm font-bold border-2 transition ${level === l ? "bg-blue-600 text-white border-blue-600" : "bg-white text-blue-700 border-blue-300 hover:bg-blue-50"}`}>
              {LEVEL_LABEL[l]}
            </button>
          ))}
        </div>
      </div>

      <div className="bg-white rounded-xl shadow p-4 flex flex-col gap-2">
        <p className="text-sm font-bold text-gray-700">ランダム対局</p>
        <p className="text-xs text-gray-500">同じルールで待っている、レーティングの近い人と対局します。勝ち負けでレーティングが動きます（{config?.random_time_control.label ?? "10分・切れたら1手30秒"}）</p>
        <button onClick={startRandom} disabled={busy} data-testid="online-random-start"
          className="py-3 bg-blue-600 text-white font-bold rounded-lg hover:bg-blue-700 disabled:opacity-50">
          相手を探す
        </button>
      </div>

      <div className="bg-white rounded-xl shadow p-4 flex flex-col gap-2">
        <p className="text-sm font-bold text-gray-700">友だちと対局（部屋）</p>
        <p className="text-xs text-gray-500">フリー対局です（レーティングは変わりません）</p>
        <div className="flex flex-col gap-1">
          {(config?.time_controls ?? []).map(tc => (
            <label key={tc.id} className="flex items-center gap-2 text-sm text-gray-700">
              <input type="radio" name="tc" checked={timeControl === tc.id} onChange={() => setTimeControl(tc.id)} />
              {tc.label}
            </label>
          ))}
        </div>
        <button onClick={createRoom} disabled={busy} data-testid="online-room-create"
          className="py-2.5 bg-green-600 text-white font-bold rounded-lg hover:bg-green-700 disabled:opacity-50">
          部屋を作る
        </button>
        <div className="flex gap-2 mt-1">
          <input
            value={codeInput}
            onChange={e => setCodeInput(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") openJoin(); }}
            placeholder="合言葉（6文字）"
            maxLength={8}
            autoCapitalize="characters"
            autoComplete="off"
            data-testid="online-room-input"
            className="flex-1 min-w-0 px-3 py-2 border-2 border-gray-300 rounded-lg font-mono uppercase tracking-widest focus:border-blue-500 outline-none"
          />
          <button onClick={openJoin} disabled={busy} data-testid="online-room-join"
            className="px-4 py-2 bg-white border-2 border-green-600 text-green-700 font-bold rounded-lg hover:bg-green-50 disabled:opacity-50">
            入る
          </button>
        </div>
      </div>

      <p className="text-[11px] text-gray-500 leading-relaxed">
        ・名前は相手に表示されます。<br />
        ・対局中に画面を閉じても対局は続きます。自分の手番で {config?.disconnect_loss_s ?? 90} 秒以上戻らないと負けになります。<br />
        ・サーバーの更新中は、対局が消えることがあります（β版）。
      </p>
      <div className="text-center">{backBtn(onExit)}</div>
    </div>,
  );
}
