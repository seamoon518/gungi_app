"use client";

import { useState } from "react";
import { thinkLabel } from "@/lib/characters";
import {
  LEVEL_LABEL, MAX_SAVED_KIFU, MIN_UNFINISHED_MOVES, MODE_LABEL, SavedKifu,
  deleteSavedKifu, loadSavedKifu, matchTitle, resultLabel, setKifuFavorite,
} from "@/lib/kifu";

interface Props {
  onOpen: (kifu: string) => void;
  onBack: () => void;
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("ja-JP", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

/** 保存した棋譜の一覧（このブラウザに保存されたもの。新しい順） */
export default function KifuList({ onOpen, onBack }: Props) {
  // この画面はタイトルから開いたときだけ描画される（サーバー側では描画しない）ので、初期値で直接読み込む
  const [list, setList] = useState<SavedKifu[]>(() => (typeof window === "undefined" ? [] : loadSavedKifu()));
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [onlyFavorites, setOnlyFavorites] = useState(false);
  const favorites = list.filter(e => e.favorite).length;
  const shown = onlyFavorites ? list.filter(e => e.favorite) : list;

  const tab = (active: boolean) =>
    `flex-1 py-1.5 rounded-lg text-sm font-bold transition ${active ? "bg-white shadow text-gray-800" : "text-gray-500 hover:text-gray-800"}`;

  return (
    <main className="min-h-screen bg-amber-50 flex flex-col items-center gap-4 p-4 pt-14 w-full overflow-x-hidden" data-testid="kifu-list">
      <h1 className="text-3xl font-bold tracking-widest text-gray-800">棋譜</h1>
      <p className="text-sm text-gray-500 text-center max-w-sm">
        対局は自動でこのブラウザに保存されます（途中でやめた対局も {MIN_UNFINISHED_MOVES} 手からは途中まで）。
        残るのは新しい順に {MAX_SAVED_KIFU} 局までですが、<span className="text-amber-600 font-semibold">★ お気に入り</span>にした棋譜はいくつでも残ります。
        選ぶと 1 手ずつ振り返ったり、URL で共有したりできます。
      </p>

      {list.length > 0 && (
        <div className="flex gap-1 p-1 bg-gray-200/70 rounded-xl w-full max-w-md" role="tablist">
          <button role="tab" aria-selected={!onlyFavorites} onClick={() => setOnlyFavorites(false)} className={tab(!onlyFavorites)}>
            すべて（{list.length}）
          </button>
          <button role="tab" aria-selected={onlyFavorites} onClick={() => setOnlyFavorites(true)} className={tab(onlyFavorites)}>
            ★ お気に入り（{favorites}）
          </button>
        </div>
      )}

      {list.length === 0 ? (
        <p className="mt-6 text-gray-400 text-sm">保存された棋譜はまだありません。</p>
      ) : shown.length === 0 ? (
        <p className="mt-6 text-gray-400 text-sm text-center">お気に入りの棋譜はまだありません。<br />棋譜の ☆ を押すとお気に入りになります。</p>
      ) : (
        <ul className="flex flex-col gap-3 w-full max-w-md">
          {shown.map(e => (
            <li key={e.id} className="bg-white rounded-xl shadow border border-gray-200 overflow-hidden">
              <button onClick={() => onOpen(e.kifu)} className="w-full text-left px-4 py-3 hover:bg-amber-50 transition">
                <div className="flex justify-between text-[11px] text-gray-400">
                  <span>{formatDate(e.savedAt)}</span>
                  <span>
                    {MODE_LABEL[e.meta.mode]} · {LEVEL_LABEL[e.meta.level]}
                    {thinkLabel(e.meta.think_factor) && <> · <span className="text-purple-600 font-semibold">{thinkLabel(e.meta.think_factor)}</span></>}
                  </span>
                </div>
                <p className="font-bold text-gray-800 mt-0.5">{matchTitle(e.meta)}</p>
                <p className="text-sm text-gray-600">{resultLabel(e.meta)} · {e.meta.moves ?? e.meta.plies} 手</p>
              </button>
              <div className="border-t border-gray-100 px-4 py-1.5 flex items-center justify-end gap-3 text-xs">
                {confirmId !== e.id && (
                  <button
                    onClick={() => setList(setKifuFavorite(e.kifu, !e.favorite))}
                    aria-pressed={!!e.favorite}
                    className={`mr-auto font-bold ${e.favorite ? "text-amber-500 hover:text-amber-600" : "text-gray-400 hover:text-amber-500"}`}
                  >
                    {e.favorite ? "★ お気に入り" : "☆ お気に入りに追加"}
                  </button>
                )}
                {confirmId === e.id ? (
                  <>
                    <span className="text-gray-500">{e.favorite ? "お気に入りの棋譜です。削除しますか？" : "この棋譜を削除しますか？"}</span>
                    <button onClick={() => setConfirmId(null)} className="text-gray-500 hover:text-gray-800">やめる</button>
                    <button
                      onClick={() => { setList(deleteSavedKifu(e.id)); setConfirmId(null); }}
                      className="px-2 py-0.5 bg-red-500 text-white rounded hover:bg-red-600"
                    >
                      削除する
                    </button>
                  </>
                ) : (
                  <button onClick={() => setConfirmId(e.id)} className="text-gray-400 hover:text-red-500">削除</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      <button onClick={onBack} className="text-sm text-gray-400 hover:text-gray-600 underline mt-2">← 戻る</button>
    </main>
  );
}
