"use client";

import { useState } from "react";
import { KifuResponse } from "@/types/game";
import { findSavedKifu, saveKifu, setKifuFavorite } from "@/lib/kifu";

interface Props {
  kifu: KifuResponse;
  /** まだ保存していない棋譜をお気に入りにするときの保存名（対局ID。共有リンクの棋譜は棋譜の文字列） */
  saveId: string;
  /** お気に入りにした・外したとき（保存の状態が変わったことを親に知らせる） */
  onChange?: (favorite: boolean) => void;
  /** 横幅いっぱいに広げる */
  block?: boolean;
}

/** お気に入りにする・外すボタン（お気に入りの棋譜は保存数の上限で消えない） */
export default function FavoriteButton({ kifu, saveId, onChange, block = false }: Props) {
  // この部品は画面を操作した後（対局の終局・棋譜の再生）にだけ描画されるので、初期値で直接読み込む
  const [favorite, setFavorite] = useState(() => typeof window !== "undefined" && !!findSavedKifu(kifu.kifu)?.favorite);
  const [failed, setFailed] = useState(false);

  const toggle = () => {
    const next = !favorite;
    // まだ保存していなければ、お気に入りとして保存する
    const ok = findSavedKifu(kifu.kifu)
      ? !!setKifuFavorite(kifu.kifu, next).find(e => e.kifu === kifu.kifu && !!e.favorite === next)
      : saveKifu(saveId, kifu, next);
    setFailed(!ok);
    if (!ok) return;
    setFavorite(next);
    onChange?.(next);
  };

  return (
    <span className={`inline-flex flex-col items-center ${block ? "w-full" : ""}`}>
      <button
        onClick={toggle}
        aria-pressed={favorite}
        className={`rounded-lg font-bold border-2 transition ${block ? "w-full py-2.5" : "px-3 py-1.5 text-sm"} ${
          favorite
            ? "bg-amber-400 border-amber-400 text-white hover:bg-amber-500"
            : "bg-white border-amber-400 text-amber-600 hover:bg-amber-50"
        }`}
      >
        {favorite ? "★ お気に入り" : "☆ お気に入りに追加"}
      </button>
      {failed && <span className="text-[11px] text-red-500 mt-1">保存できませんでした（ブラウザの保存容量がいっぱいです）</span>}
    </span>
  );
}
