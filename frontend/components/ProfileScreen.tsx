"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { EndReason } from "@/types/game";
import { LEVEL_LABEL } from "@/lib/kifu";
import {
  NAME_MAX, cleanName, getProfileName, guestName, nameLength, setProfileName, subscribeProfile,
} from "@/lib/profile";
import {
  OnlineRecordEntry, OnlineResult, OnlineSummary, clearOnlineRecord, getOnlineRecord, getServerOnlineRecord,
  resolvePendingMatches, subscribeOnlineRecord, summarize, totalOf,
} from "@/lib/onlineRecord";
import { online } from "@/lib/online";
import { MyRating, rankLabel, ratingRecordText, winsToNextKyu } from "@/lib/rating";

interface Props {
  onBack: () => void;
  backLabel?: string;
}

const RESULT_LABEL: Record<OnlineResult, string> = { win: "勝ち", loss: "負け", draw: "引分" };
const RESULT_STYLE: Record<OnlineResult, string> = {
  win: "bg-green-100 text-green-800",
  loss: "bg-red-100 text-red-700",
  draw: "bg-gray-100 text-gray-600",
};
const KIND_LABEL = { random: "ランダム", room: "部屋" } as const;
const RECENT_SHOWN = 10;

/** 終わり方（自分から見た短い言い方） */
function reasonLabel(reason: EndReason | null, result: OnlineResult): string {
  const won = result === "win";
  switch (reason) {
    case "sui": return won ? "帥を取った" : "帥を取られた";
    case "resign": return won ? "相手の投了" : "投了";
    case "timeout": return won ? "相手の時間切れ" : "時間切れ";
    case "disconnect": return won ? "相手の切断" : "切断";
    case "no_moves": return won ? "相手の指す手なし" : "指す手なし";
    case "sennichite": return "千日手";
    case "move_limit": return "手数の上限";
    default: return "";
  }
}

function formatDate(ms: number): string {
  const d = new Date(ms);
  return `${d.getMonth() + 1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** 「3勝2敗1分」 */
function tallyText(t: OnlineSummary): string {
  return `${t.win}勝${t.loss}敗${t.draw ? `${t.draw}分` : ""}`;
}

/** オンライン対戦のレーティング（サーバーに問い合わせる。つながらないときは出さない） */
function RatingSection() {
  const [rating, setRating] = useState<MyRating | null>(null);
  useEffect(() => {
    let cancelled = false;
    online.me().then(r => { if (!cancelled) setRating(r); }).catch(() => { /* 出さない */ });
    return () => { cancelled = true; };
  }, []);
  if (!rating) return null;
  return (
    <section className="bg-white rounded-xl shadow p-5 w-full max-w-sm flex flex-col gap-2" data-testid="profile-rating">
      <h2 className="text-sm font-bold text-gray-700">レーティング</h2>
      <div className="flex items-baseline gap-3">
        <p className="text-3xl font-black text-gray-900" data-testid="profile-rank">{rankLabel(rating)}</p>
        <p className="font-mono text-2xl font-bold text-blue-700 tabular-nums" data-testid="profile-rating-value">R{rating.rating}</p>
        <p className="text-sm text-gray-500" data-testid="profile-rating-record">{ratingRecordText(rating)}</p>
      </div>
      {winsToNextKyu(rating) !== null && (
        <p className="text-xs text-gray-600" data-testid="profile-next-rank">次の級まであと {winsToNextKyu(rating)} 勝</p>
      )}
      <ul className="text-[11px] text-gray-500 leading-relaxed list-disc pl-4">
        <li>レーティングはランダム対局の勝ち負けで動きます（1500 から。部屋の対局は動きません）。強い相手に勝つほど大きく上がり、近い人と組むのに使います。</li>
        <li>段級は 15級から。ランダム対局で勝つと上がります（10級までは 1 勝ごと、5級までは 2 勝ごと、1級までは 3 勝ごと。負けても級は下がりません）。</li>
        <li>1級になったら、レーティング 1600 で初段、そこから 100 ごとに昇段します（レーティングが下がると降段します）。</li>
        <li>この端末（ブラウザ）ごとに数えます。</li>
        {!rating.persistent && <li>今はサーバーを入れ直すと 1500 に戻ります。</li>}
      </ul>
    </section>
  );
}

/** オンライン対戦の成績（この端末で指した分） */
function OnlineRecordSection() {
  const record = useSyncExternalStore(subscribeOnlineRecord, getOnlineRecord, getServerOnlineRecord);
  useEffect(() => { void resolvePendingMatches(); }, []);   // 結果を見ないまま離れた対局を入れる

  const total = totalOf(record);
  const random = summarize(record.totals.random);
  const room = summarize(record.totals.room);

  const clear = () => {
    if (window.confirm("オンライン対戦の成績を消しますか？（元には戻せません）")) clearOnlineRecord();
  };

  return (
    <section className="bg-white rounded-xl shadow p-5 w-full max-w-sm flex flex-col gap-3" data-testid="profile-record">
      <h2 className="text-sm font-bold text-gray-700">オンライン対戦の成績</h2>
      {total.games === 0 ? (
        <p className="text-sm text-gray-500" data-testid="profile-record-empty">まだ記録がありません。</p>
      ) : (
        <>
          <div className="grid grid-cols-4 gap-1 text-center">
            {([
              ["対局", `${total.games}`, "text-gray-900", "games"],
              ["勝ち", `${total.win}`, "text-green-700", "win"],
              ["負け", `${total.loss}`, "text-red-600", "loss"],
              ["勝率", total.rate === null ? "—" : `${total.rate}%`, "text-blue-700", "rate"],
            ] as const).map(([label, value, color, id]) => (
              <div key={id} className="rounded-lg bg-gray-50 py-2">
                <p className={`text-xl font-bold tabular-nums ${color}`} data-testid={`profile-record-${id}`}>{value}</p>
                <p className="text-[11px] text-gray-500">{label}</p>
              </div>
            ))}
          </div>
          <p className="text-xs text-gray-500" data-testid="profile-record-detail">
            {total.draw > 0 && <>引き分け {total.draw}　</>}
            ランダム対局 {tallyText(random)}　部屋 {tallyText(room)}
          </p>

          <div>
            <p className="text-xs font-bold text-gray-600 mb-1">最近の対局</p>
            <ul className="flex flex-col divide-y divide-gray-100">
              {record.recent.slice(0, RECENT_SHOWN).map((e: OnlineRecordEntry) => (
                <li key={e.id} className="py-1.5 flex items-center gap-2" data-testid="profile-record-item">
                  <span className={`shrink-0 w-10 text-center text-xs font-bold rounded py-0.5 ${RESULT_STYLE[e.result]}`}>
                    {RESULT_LABEL[e.result]}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm text-gray-800 truncate">vs <b>{e.opponent}</b></p>
                    <p className="text-[11px] text-gray-500 truncate">
                      {[LEVEL_LABEL[e.level], KIND_LABEL[e.kind], reasonLabel(e.reason, e.result), e.moves ? `${e.moves}手` : ""]
                        .filter(Boolean).join("・")}
                    </p>
                  </div>
                  <span className="shrink-0 text-[11px] text-gray-400 tabular-nums">{formatDate(e.at)}</span>
                </li>
              ))}
            </ul>
          </div>
        </>
      )}
      <p className="text-[11px] text-gray-400 leading-relaxed">
        この端末（ブラウザ）で指したオンライン対戦の成績です。不成立になった対局は数えません。
        {total.games > 0 && (
          <button type="button" onClick={clear} data-testid="profile-record-clear" className="ml-1 underline hover:text-gray-600">
            成績を消す
          </button>
        )}
      </p>
    </section>
  );
}

/** プロフィール（名前・オンライン対戦の成績）。名前はこの端末に保存し、オンライン対戦で相手に見える */
export default function ProfileScreen({ onBack, backLabel = "← 戻る" }: Props) {
  const saved = useSyncExternalStore(subscribeProfile, getProfileName, () => "");
  const [draft, setDraft] = useState<string | null>(null);   // 入力中の名前（null: 保存した名前のまま）
  const [guest, setGuest] = useState<string | null>(null);   // 名前を付けていないときの名前（ゲスト1234）
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    void guestName().then(name => { if (!cancelled) setGuest(name); });
    return () => { cancelled = true; };
  }, []);

  const value = draft ?? saved;
  const clean = cleanName(value);
  const length = nameLength(clean);
  const tooLong = length > NAME_MAX;
  const changed = clean !== saved;
  const shown = saved || guest || "ゲスト";   // 今、相手に見える名前

  const save = (): boolean => {
    if (tooLong) return false;
    if (!setProfileName(clean)) {
      setMessage({ ok: false, text: "保存できませんでした（プライベートモードなどでは保存できません）。" });
      return false;
    }
    setDraft(null);
    setMessage({ ok: true, text: clean ? "保存しました。" : "名前を消しました（ゲスト名で表示されます）。" });
    return true;
  };

  const clear = () => {
    if (setProfileName("")) {
      setDraft(null);
      setMessage({ ok: true, text: "名前を消しました（ゲスト名で表示されます）。" });
    }
  };

  // 保存しないまま戻ったとき: 書いた名前が使える形なら保存しておく（書いたのに消えた、とならないように）
  const back = () => {
    if (changed && !tooLong) save();
    onBack();
  };

  return (
    <main className="min-h-screen bg-amber-50 flex flex-col items-center justify-center gap-5 p-4 w-full" data-testid="profile-screen">
      <h1 className="text-3xl font-bold tracking-widest text-gray-800">プロフィール</h1>

      <div className="bg-white rounded-xl shadow p-5 w-full max-w-sm flex flex-col gap-4">
        <div className="flex items-center gap-3">
          <div className="w-14 h-14 rounded-full bg-blue-600 text-white text-2xl font-bold flex items-center justify-center shrink-0" aria-hidden>
            {[...shown][0]}
          </div>
          <div className="min-w-0">
            <p className="text-xs text-gray-500">オンライン対戦で相手に見える名前</p>
            <p className="text-xl font-bold text-gray-900 break-all" data-testid="profile-shown-name">{shown}</p>
          </div>
        </div>

        <form onSubmit={e => { e.preventDefault(); save(); }} className="flex flex-col gap-1.5">
          <label htmlFor="profile-name" className="text-sm font-bold text-gray-700">名前</label>
          <div className="flex gap-2">
            <input
              id="profile-name"
              value={value}
              onChange={e => { setDraft(e.target.value); setMessage(null); }}
              placeholder={guest ?? "ゲスト1234"}
              maxLength={NAME_MAX * 4}
              autoComplete="nickname"
              enterKeyHint="done"
              data-testid="profile-name-input"
              className={`flex-1 min-w-0 px-3 py-2 border-2 rounded-lg outline-none ${tooLong ? "border-red-400" : "border-gray-300 focus:border-blue-500"}`}
            />
            <button
              type="submit"
              disabled={!changed || tooLong}
              data-testid="profile-save"
              className="px-4 py-2 bg-blue-600 text-white font-bold rounded-lg hover:bg-blue-700 disabled:opacity-40 transition"
            >
              保存
            </button>
          </div>
          <p className={`text-xs text-right ${tooLong ? "text-red-600 font-bold" : "text-gray-400"}`}>
            {tooLong ? `${NAME_MAX} 文字までです（今 ${length} 文字）` : `${length} / ${NAME_MAX} 文字`}
          </p>
          {message && (
            <p role="status" data-testid="profile-message" className={`text-sm ${message.ok ? "text-green-700" : "text-red-600"}`}>
              {message.text}
            </p>
          )}
        </form>

        {saved && (
          <button type="button" onClick={clear} className="self-start text-xs text-gray-500 hover:text-gray-700 underline">
            名前を消して「{guest ?? "ゲスト"}」に戻す
          </button>
        )}

        <ul className="text-[11px] text-gray-500 leading-relaxed list-disc pl-4">
          <li>名前を付けないと「{guest ?? "ゲスト1234"}」になります。</li>
          <li>この端末（ブラウザ）にだけ保存されます。別の端末では、そちらでも付けてください。</li>
          <li>対局中に変えた名前は、次の対局から使われます。</li>
          <li>本名や連絡先、人がいやな思いをする名前は付けないでください。</li>
        </ul>
      </div>

      <RatingSection />
      <OnlineRecordSection />

      <button onClick={back} data-testid="profile-back" className="text-sm text-gray-400 hover:text-gray-600 underline">{backLabel}</button>
    </main>
  );
}
