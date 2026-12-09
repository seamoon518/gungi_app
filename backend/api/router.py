import asyncio
import threading
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from typing import Dict, Iterator

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from models.game_state import GameState
from logic.game_engine import (
    create_initial_state, create_tutorial_state, apply_move, apply_arata,
    apply_setup_place, apply_setup_done, apply_boushou,
)
from logic.ai.engine import get_ai_move_and_apply
from logic.movement import get_valid_moves
from logic.arata import get_valid_arata_positions
from logic.setup import get_valid_setup_positions
from logic import kifu as kifu_format
from logic.replay import replay
from api import autoplay
from api.schemas import (
    NewGameRequest, TutorialGameRequest, MoveRequest, ValidMovesResponse,
    ArataRequest, ValidArataResponse, SetupPlaceRequest, BoushouRequest,
    ReplayRequest,
)

router = APIRouter(prefix="/game", tags=["game"])

# メモリに保持する対局数の上限。超えたら最も長く使われていない対局から削除する
# （対局はメモリ上にしかないため、削除しないとサーバーのメモリを使い切ってしまう）
MAX_GAMES = 500

_games: "OrderedDict[str, GameState]" = OrderedDict()
# 対局ごとのロック: 同じ対局への更新を 1 つずつ処理し、二重送信や同時アクセスで状態が壊れるのを防ぐ
_locks: Dict[str, threading.Lock] = {}
_registry_lock = threading.Lock()


@contextmanager
def _locked_game(game_id: str) -> Iterator[GameState]:
    with _registry_lock:
        lock = _locks.get(game_id)
    if lock is None:
        raise HTTPException(status_code=404, detail="Game not found.")
    with lock:
        yield _get_or_404(game_id)


def _register_game(state: GameState) -> str:
    """対局をメモリに登録して ID を返す（上限を超えたら古い対局から削除）。"""
    game_id = str(uuid.uuid4())
    with _registry_lock:
        _games[game_id] = state
        _locks[game_id] = threading.Lock()
        while len(_games) > MAX_GAMES:
            old_id, _ = _games.popitem(last=False)
            _locks.pop(old_id, None)
    return game_id


def _kifu_of(state: GameState) -> "dict | None":
    """対局の棋譜（logic/kifu.py の形式の文字列）と対局情報。決まった局面から始めた対局（チュートリアル）は None"""
    if state.custom_start:
        return None
    kifu = kifu_format.from_state(state)
    return {"kifu": kifu.encode(), **kifu.meta()}


def _respond(state: GameState, game_id: str) -> dict:
    """対局の状態の応答。棋譜も毎回付ける（フロントは 1 手ごとにブラウザへ保存するので、
    途中でやめた対局やサーバーの再起動で消えた対局も、最後に届いた局面までは残る）"""
    return {**state.to_dict(game_id), "kifu": _kifu_of(state)}


@router.post("/new")
def new_game(req: NewGameRequest):
    state = create_initial_state(
        req.level, req.mode, req.ai_difficulty,
        req.ai_difficulty_black, req.ai_difficulty_white,
        req.human_player,
        req.think_factor,
    )
    return _respond(state, _register_game(state))


@router.post("/tutorial")
def new_tutorial_game(req: TutorialGameRequest):
    """チュートリアル用: 指定局面（入門編・黒の手番・AIなし）から対局を始める。"""
    try:
        state = create_tutorial_state(
            [(p.row, p.col, p.owner, p.type.value) for p in req.pieces],
            [t.value for t in req.hand_black],
            [t.value for t in req.hand_white],
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _respond(state, _register_game(state))


@router.get("/{game_id}/state")
def get_state(game_id: str):
    snap = autoplay.latest(game_id)      # サーバーで進めている AI同士の対局は、指した直後の状態を返す
    state = _get_or_404(game_id)         # （最近使った対局として扱う: メモリの上限で消されないように）
    return {**(snap if snap is not None else _respond(state, game_id)), "autoplay": autoplay.status(game_id)}


# ── AI同士: サーバーで最後まで進める（観戦している画面を閉じても止まらない。api/autoplay.py） ──

@router.post("/{game_id}/autoplay")
def start_autoplay(game_id: str):
    """AI同士の対局をサーバーで進め始める。すでに進めていれば今の状態を返すだけ（再読み込み・アプリ復帰のたびに呼んでよい）"""
    snap = autoplay.latest(game_id)
    if snap is not None:
        return {**snap, "autoplay": autoplay.status(game_id)}
    with _locked_game(game_id) as state:
        if state.mode != "ai_vs_ai":
            raise HTTPException(status_code=400, detail="AI同士の対局ではありません。")
        if not state.game_over:
            try:
                autoplay.start(game_id, state, _locked_game, _respond)
            except autoplay.TooManyRunners:
                raise HTTPException(
                    status_code=503,
                    detail="AI同士の対局が混み合っています。しばらくしてからもう一度お試しください。")
        return {**_respond(state, game_id), "autoplay": autoplay.status(game_id)}


@router.post("/{game_id}/autoplay/stop")
def stop_autoplay(game_id: str):
    """進めるのをやめる（「← ホーム」で観戦をやめたとき。考え中の 1 手は指してから止まる）"""
    autoplay.stop(game_id)
    return autoplay.status(game_id)


@router.get("/{game_id}/wait")
async def wait_for_move(
    game_id: str,
    since: int = Query(ge=0),
    timeout: float = Query(20.0, gt=0, le=25),
):
    """観戦用: 棋譜の手数が since から変わるか、終局するか、timeout 秒たつまで待って対局の状態を返す。
    サーバーで進めていない対局（終局後・停止後）はすぐに今の状態を返す"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        snap = autoplay.latest(game_id)
        if snap is None:
            return await run_in_threadpool(_state_with_autoplay, game_id)
        if snap["kifu"]["plies"] != since or snap["game_over"] or loop.time() >= deadline:
            _get_or_404(game_id)
            return {**snap, "autoplay": autoplay.status(game_id)}
        await asyncio.sleep(0.1)


def _state_with_autoplay(game_id: str) -> dict:
    with _locked_game(game_id) as state:
        return {**_respond(state, game_id), "autoplay": autoplay.status(game_id)}


# ── 棋譜 ─────────────────────────────────────────────────────────────────────

@router.get("/{game_id}/kifu")
def get_kifu(game_id: str):
    """対局の棋譜（logic/kifu.py の形式の文字列）と対局情報。フロントはこれをブラウザに保存・共有する"""
    with _locked_game(game_id) as state:
        kifu = _kifu_of(state)
        if kifu is None:
            raise HTTPException(status_code=400, detail="この対局は棋譜を保存できません。")
        return kifu


@router.post("/replay")
def replay_kifu(req: ReplayRequest):
    """棋譜を指し直して 1 手ごとの局面を返す（対局データは作らない）"""
    try:
        return replay(req.kifu)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{game_id}/valid-moves")
def valid_moves(game_id: str, row: int, col: int) -> ValidMovesResponse:
    state = _get_or_404(game_id)
    if state.phase == "setup":
        return ValidMovesResponse(valid_moves=[], enemy_tsuke_moves=[])
    if not (0 <= row < 9 and 0 <= col < 9):
        raise HTTPException(status_code=400, detail="Row/col out of bounds.")
    options = get_valid_moves(
        state.board, row, col,
        state.rules.max_stack, state.rules.sui_can_tsuke,
    )
    return ValidMovesResponse(
        valid_moves=[[r, c] for r, c in options.valid_moves],
        enemy_tsuke_moves=[[r, c] for r, c in options.enemy_tsuke_moves],
    )


@router.get("/{game_id}/valid-arata")
def valid_arata(game_id: str) -> ValidArataResponse:
    state = _get_or_404(game_id)
    if state.phase == "setup":
        return ValidArataResponse(valid_positions=[])
    positions = get_valid_arata_positions(
        state.board, state.current_player, state.rules.max_stack
    )
    return ValidArataResponse(valid_positions=[[r, c] for r, c in positions])


@router.post("/{game_id}/move")
def make_move(game_id: str, req: MoveRequest):
    with _locked_game(game_id) as state:
        success, error = apply_move(
            state, req.from_row, req.from_col, req.to_row, req.to_col, req.action
        )
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


@router.post("/{game_id}/arata")
def place_arata(game_id: str, req: ArataRequest):
    with _locked_game(game_id) as state:
        success, error = apply_arata(state, req.piece_type, req.to_row, req.to_col)
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


@router.post("/{game_id}/resign")
def resign(game_id: str):
    with _locked_game(game_id) as state:
        if state.game_over:
            raise HTTPException(status_code=400, detail="Game is already over.")
        # AI 対戦では投了できるのは人間だけ（AI の手番中に届いても人間側の負けにする）
        if state.mode == "ai" and state.ai_player in ("black", "white"):
            loser = "white" if state.ai_player == "black" else "black"
        else:
            loser = state.current_player
        state.game_over = True
        state.winner = "white" if loser == "black" else "black"
        state.end_reason = "resign"
        return _respond(state, game_id)


# ── Setup phase endpoints (中級/上級) ───────────────────────────────────────────

@router.get("/{game_id}/setup/valid-positions")
def setup_valid_positions(game_id: str) -> ValidArataResponse:
    state = _get_or_404(game_id)
    if state.phase != "setup":
        return ValidArataResponse(valid_positions=[])
    positions = get_valid_setup_positions(
        state.board, state.current_player, state.rules.max_stack
    )
    return ValidArataResponse(valid_positions=[[r, c] for r, c in positions])


@router.post("/{game_id}/setup/place")
def setup_place(game_id: str, req: SetupPlaceRequest):
    with _locked_game(game_id) as state:
        success, error = apply_setup_place(state, req.piece_type, req.to_row, req.to_col)
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


@router.post("/{game_id}/setup/done")
def setup_done(game_id: str):
    with _locked_game(game_id) as state:
        success, error = apply_setup_done(state)
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


@router.post("/{game_id}/ai-move")
def ai_move(game_id: str):
    """AI の手番を処理する（setup / play 両フェーズ対応、AI同士モードにも対応）"""
    if autoplay.latest(game_id) is not None:
        raise HTTPException(status_code=409, detail="この対局はサーバーで進めています。")
    with _locked_game(game_id) as state:
        if state.mode not in ("ai", "ai_vs_ai"):
            raise HTTPException(status_code=400, detail="AI対戦モードではありません。")
        if state.game_over:
            raise HTTPException(status_code=400, detail="ゲームは終了しています。")
        # AI同士の場合は常に手番側がAIなので手番チェック不要
        if state.ai_player != "both" and state.current_player != state.ai_player:
            raise HTTPException(status_code=400, detail="AI の手番ではありません。")
        success, error = get_ai_move_and_apply(state)
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


@router.post("/{game_id}/undo")
def undo(game_id: str):
    """待った: 直前の手を取り消す。
    - PvP: 1手前に戻す
    - AI vs Human: 人間が最後に指した直前のターン（人間の手番）まで戻す。
      AIの応手も含めてまとめて取り消すため、常に人間のターンへ復元される。
    """
    with _locked_game(game_id) as state:
        return _undo(game_id, state)


def _undo(game_id: str, state: GameState) -> dict:
    if state.game_over:
        raise HTTPException(status_code=400, detail="ゲームは終了しています。")

    snapshots = state.state_snapshots
    if not snapshots:
        raise HTTPException(status_code=400, detail="これ以上待ったできません。")

    if state.mode == "ai" and state.ai_player and state.ai_player != "both":
        # AI vs Human: 後ろから「人間のターン」のスナップショットを探して戻す。
        # こうすることで必ず human 視点のターンに復元され、
        # AI が即座に再行動して「待ったが効かない」ように見える問題を防ぐ。
        ai_player_val = state.ai_player
        target_idx = None
        for i in range(len(snapshots) - 1, -1, -1):
            if snapshots[i].current_player != ai_player_val:
                target_idx = i
                break
        if target_idx is None:
            raise HTTPException(status_code=400, detail="これ以上待ったできません。")
        target = snapshots[target_idx]
        remaining = snapshots[:target_idx]
    else:
        # PvP / AI同士: 1手だけ戻す
        target = snapshots[-1]
        remaining = snapshots[:-1]

    target.state_snapshots = remaining
    with _registry_lock:
        if game_id in _games:
            _games[game_id] = target
    return _respond(target, game_id)


@router.post("/{game_id}/boushou")
def boushou(game_id: str, req: BoushouRequest):
    """謀（ぼう）の寝返りを実行する"""
    with _locked_game(game_id) as state:
        success, error = apply_boushou(
            state,
            req.from_row, req.from_col,
            req.to_row, req.to_col,
            req.target_index,
        )
        if not success:
            raise HTTPException(status_code=400, detail=error)
        return _respond(state, game_id)


def _get_or_404(game_id: str) -> GameState:
    with _registry_lock:
        state = _games.get(game_id)
        if state is not None:
            _games.move_to_end(game_id)   # 最近使った対局として扱う
    if state is None:
        raise HTTPException(status_code=404, detail="Game not found.")
    return state
