"use client";

import { GameState, PieceType, Player } from "@/types/game";
import { HandPieces } from "@/components/GameInfo";
import { PlayerRating, rankLabel } from "@/lib/rating";

interface Props {
  state: GameState;
  player: Player;              // このパネルの対局者
  isMe: boolean;               // 自分の側か（相手の側は手駒を押せない・ボタンを出さない）
  started: boolean;            // 2 人がそろって対局が始まったか（始まるまでは指せない）
  name: string;
  rating?: PlayerRating | null;   // 対局を始めたときのレーティング
  connected: boolean;
  clockText: string;
  clockWarn: boolean;          // 残りわずか（赤で表示）
  selectedHandPiece: PieceType | null;
  gizokuMode: boolean;
  onHandPieceClick: (type: PieceType) => void;
  onGizokuToggle: () => void;
  onSetupDone: () => void;
  onResign: () => void;
  error?: string | null;
}

const PLAYER_LABEL: Record<Player, string> = { black: "黒陣", white: "白陣" };

/** オンライン対戦の対局者パネル（名前・持ち時間・手駒・ボタン）。ローカル対局の GameInfo とは別に持つ */
export default function OnlinePlayerPanel({
  state, player, isMe, started, name, rating, connected, clockText, clockWarn,
  selectedHandPiece, gizokuMode, onHandPieceClick, onGizokuToggle, onSetupDone, onResign, error,
}: Props) {
  const isActive = started && state.current_player === player && !state.game_over;
  const isSetup = state.phase === "setup";

  return (
    <div className="flex flex-col gap-2 p-3 bg-white rounded-xl shadow w-full lg:w-48" data-testid={`panel-${player}`}>
      <div className="text-center">
        <p className={`text-base font-bold ${isActive ? "text-blue-600" : "text-gray-600"}`}>
          {PLAYER_LABEL[player]}
          <span className={`ml-1 text-xs font-normal ${isMe ? "text-blue-500" : "text-gray-500"}`}>
            {isMe ? "あなた" : name}
          </span>
        </p>
        {rating && (
          <p className="text-[11px] text-gray-500" data-testid={`online-rating-${player}`}>
            {rankLabel(rating.rating)} <span className="font-mono tabular-nums">R{rating.rating}</span>
          </p>
        )}
        {!isMe && started && !state.game_over && !connected && (
          <p className="text-[10px] text-orange-500 font-semibold">通信が途切れています</p>
        )}
        <p
          data-testid={`online-clock-${player}`}
          className={`mt-1 font-mono text-lg tabular-nums ${clockWarn ? "text-red-600 font-bold" : isActive ? "text-gray-900" : "text-gray-400"}`}
        >
          {clockText}
        </p>
        {!state.game_over && (
          <p className={`text-[10px] mt-0.5 ${isActive ? "text-blue-400 font-semibold" : "text-gray-300"}`}>
            {!started
              ? (isMe || connected ? "開始を待っています" : "まだ来ていません")
              : isActive ? (isMe ? (isSetup ? "あなたの配置" : "▶ あなたの手番") : "相手が考え中...") : "待機中"}
          </p>
        )}
        {state.game_over && state.winner === player && (
          <p className="text-xs text-green-600 font-bold mt-0.5">勝利！</p>
        )}
      </div>

      {isMe && error && <p className="text-[10px] text-red-500 text-center break-words">{error}</p>}

      <div className="border-t pt-2">
        <p className="text-xs font-semibold text-gray-500 mb-1">
          手駒
          {isMe && isActive && selectedHandPiece && <span className="ml-1 text-yellow-600">（{selectedHandPiece}）</span>}
        </p>
        <HandPieces
          pieces={state.hand_pieces?.[player] ?? []}
          player={player}
          currentPlayer={state.current_player}
          interactive={isMe && !state.game_over}
          selectedHandPiece={isMe ? selectedHandPiece : null}
          onHandPieceClick={isMe ? onHandPieceClick : () => {}}
        />
      </div>

      <div className="border-t pt-2 flex flex-col gap-1.5">
        <button
          onClick={onGizokuToggle}
          className={`w-full py-1.5 rounded-lg text-xs font-bold border-2 transition-all ${
            gizokuMode ? "bg-indigo-600 text-white border-indigo-600" : "bg-white text-indigo-600 border-indigo-400 hover:bg-indigo-50"
          }`}
        >
          {gizokuMode ? "凝 ON" : "凝"}
        </button>
        {isMe && isSetup && !state.game_over && !state.setup_done[player] && (
          <button
            onClick={isActive ? onSetupDone : undefined}
            disabled={!isActive}
            className={`w-full py-1.5 text-xs font-bold rounded-lg transition ${
              isActive ? "bg-green-600 text-white hover:bg-green-700" : "bg-gray-200 text-gray-400 cursor-default"
            }`}
          >
            済を宣言
          </button>
        )}
        {/* 投了は相手の手番でもできる（始まる前は「← 退出」で取りやめる） */}
        {isMe && started && !state.game_over && (
          <button
            onClick={onResign}
            className="w-full py-1.5 bg-gray-200 text-gray-700 text-xs rounded-lg hover:bg-gray-300 transition"
          >
            投了
          </button>
        )}
      </div>

      <div className="text-[9px] text-gray-400 border-t pt-1.5 space-y-0.5">
        <p>緑=移動可 紫=手駒配置 橙=ツケ可</p>
        <p>赤=相手の移動範囲 青枠=2段 赤枠=3段</p>
      </div>
    </div>
  );
}
