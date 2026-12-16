"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import {
  NAME_MAX, cleanName, getProfileName, guestName, nameLength, setProfileName, subscribeProfile,
} from "@/lib/profile";

interface Props {
  onBack: () => void;
  backLabel?: string;
}

/** プロフィール（名前）。名前はこの端末に保存し、オンライン対戦で相手に見える */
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

      <button onClick={back} data-testid="profile-back" className="text-sm text-gray-400 hover:text-gray-600 underline">{backLabel}</button>
    </main>
  );
}
