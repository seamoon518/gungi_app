"""オンライン対戦の API（/online/...）。今までの /game/... とは別に動き、互いのデータに触らない。

対局者は端末が作った合言葉（トークン）をヘッダー X-Online-Token で送る。
エラーの detail は {"message": 画面に出せる日本語, ...} の形（409 で対局中の対局があるときは match_id も付く）。
"""

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.schemas import ArataRequest, BoushouRequest, MoveRequest, SetupPlaceRequest
from online import core
from online.core import STORE, OnlineError

router = APIRouter(prefix="/online", tags=["online"])

POLL_INTERVAL_S = 0.2
Level = Literal["nyumon", "shokyuu", "chukyuu", "joukyuu"]


# name はプロフィールで付けた名前（なくてもよい）。整えるのは core.clean_name。ここでは長すぎる送信だけ断る
NAME_LIMIT = 100


class QueueRequest(BaseModel):
    level: Level
    name: Optional[str] = Field(None, max_length=NAME_LIMIT)


class RoomRequest(BaseModel):
    level: Level
    time_control: Literal["short", "normal", "long"] = "normal"
    name: Optional[str] = Field(None, max_length=NAME_LIMIT)


class JoinRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=NAME_LIMIT)


def _error(e: OnlineError) -> HTTPException:
    return HTTPException(status_code=e.status, detail={"message": e.message, **e.data})


def _token(x_online_token: Optional[str]) -> str:
    try:
        return core.check_token(x_online_token)
    except OnlineError as e:
        raise _error(e)


def _run(fn, *args):
    try:
        return fn(*args)
    except OnlineError as e:
        raise _error(e)


async def _run_async(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except OnlineError as e:
        raise _error(e)


TokenHeader = Header(None, alias="X-Online-Token")


async def _gone(request: Request) -> bool:
    """待ち受けの途中で画面が閉じられたか（閉じられたら待つのをやめる。
    続けると「待っている」「見に来ている」と記録し続け、いない人と組んでしまう）"""
    return await request.is_disconnected()


@router.get("/config")
def config():
    return core.config_view()


@router.get("/active")
def active(x_online_token: Optional[str] = TokenHeader):
    """終わっていない対局（画面を読み込み直したときに戻るため）"""
    return {"match_id": STORE.active_match(_token(x_online_token))}


@router.get("/me")
def me(x_online_token: Optional[str] = TokenHeader):
    """自分のレーティング（全ルール共通）。persistent: データベースに残しているか（false なら再起動で消える）"""
    r = STORE.ratings.load(_token(x_online_token))
    return {**r.view(), "pool": "all", "persistent": STORE.ratings.persistent}


def _prepare(token: str, name: Optional[str]) -> None:
    """相手を探す・部屋を作る・入る前に、レーティングをデータベースから読んでおく（対局のロックの中では読まない）"""
    STORE.ratings.load(token)
    STORE.ratings.set_name(token, core.clean_name(name))


# ── ランダム対局 ─────────────────────────────────────────────────────────────

@router.post("/queue")
def enqueue(req: QueueRequest, x_online_token: Optional[str] = TokenHeader):
    token = _token(x_online_token)
    _prepare(token, req.name)
    return _run(STORE.enqueue, token, req.level, req.name)


@router.get("/queue")
async def queue_status(
    request: Request,
    wait: float = Query(0.0, ge=0, le=25),
    x_online_token: Optional[str] = TokenHeader,
):
    """相手が見つかるか、待ちから外れるか、wait 秒たつまで待って状態を返す"""
    token = _token(x_online_token)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    retry_at = loop.time() + core.MATCH_RETRY_S
    while loop.time() < deadline:
        if STORE.peek_queue(token) is not None or token not in STORE.queue:
            break
        if loop.time() >= retry_at:
            # 待つほど組めるレーティングの幅が広がるので、ときどき相手を探し直す
            retry_at = loop.time() + core.MATCH_RETRY_S
            if await _run_async(STORE.try_match, token) is not None:
                break
        await asyncio.sleep(POLL_INTERVAL_S)
        if await _gone(request):
            return None   # 受け取る人がいない（最後に「来た」と記録しないよう、ここで終える）
    return await _run_async(STORE.queue_status, token)


@router.delete("/queue")
def dequeue(x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.dequeue, _token(x_online_token))


# ── 部屋 ────────────────────────────────────────────────────────────────────

@router.post("/rooms")
def create_room(req: RoomRequest, x_online_token: Optional[str] = TokenHeader):
    token = _token(x_online_token)
    _prepare(token, req.name)
    return _run(STORE.create_room, token, req.level, req.time_control, req.name)


@router.get("/rooms/{code}")
async def room_status(
    request: Request,
    code: str,
    wait: float = Query(0.0, ge=0, le=25),
    x_online_token: Optional[str] = TokenHeader,
):
    """部屋の状態。作った人は wait 秒まで、相手が入るのを待てる"""
    token = _token(x_online_token)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while loop.time() < deadline:
        if STORE.peek_room(code, token) != "waiting":
            break
        await asyncio.sleep(POLL_INTERVAL_S)
        if await _gone(request):
            return None   # 受け取る人がいない（最後に「来た」と記録しないよう、ここで終える）
    return await _run_async(STORE.room_status, token, code)


@router.post("/rooms/{code}/join")
def join_room(code: str, req: Optional[JoinRequest] = None, x_online_token: Optional[str] = TokenHeader):
    # 本文（名前）はなくてもよい
    token = _token(x_online_token)
    name = req.name if req else None
    _prepare(token, name)
    return _run(STORE.join_room, token, code, name)


@router.delete("/rooms/{code}")
def close_room(code: str, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.close_room, _token(x_online_token), code)


# ── 対局 ────────────────────────────────────────────────────────────────────

@router.get("/matches/{match_id}")
async def get_match(
    request: Request,
    match_id: str,
    since: Optional[int] = Query(None, ge=0),
    timeout: float = Query(20.0, ge=0, le=25),
    x_online_token: Optional[str] = TokenHeader,
):
    """対局の状態。since を付けると、版が since から変わるか timeout 秒たつまで待ってから返す
    （相手の手を待つ。待っている間、相手の時間切れ・切断も判定する）"""
    token = _token(x_online_token)
    if since is not None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            version, due = _run(STORE.peek_match, match_id, token)
            if due:
                await _run_async(STORE.sync_match, match_id, token)
                version, _ = _run(STORE.peek_match, match_id, token)
            if version != since or loop.time() >= deadline:
                break
            await asyncio.sleep(POLL_INTERVAL_S)
            if await _gone(request):
                return None   # 受け取る人がいない（最後に「来た」と記録しないよう、ここで終える）
    return await _run_async(STORE.match_view, match_id, token)


@router.get("/matches/{match_id}/valid-moves")
def valid_moves(match_id: str, row: int = Query(ge=0, le=8), col: int = Query(ge=0, le=8),
                x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.valid_moves, match_id, _token(x_online_token), row, col)


@router.get("/matches/{match_id}/valid-arata")
def valid_arata(match_id: str, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.valid_arata, match_id, _token(x_online_token))


@router.get("/matches/{match_id}/setup/valid-positions")
def setup_valid_positions(match_id: str, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.valid_setup_positions, match_id, _token(x_online_token))


@router.post("/matches/{match_id}/move")
def move(match_id: str, req: MoveRequest, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.move, match_id, _token(x_online_token),
                req.from_row, req.from_col, req.to_row, req.to_col, req.action)


@router.post("/matches/{match_id}/arata")
def arata(match_id: str, req: ArataRequest, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.arata, match_id, _token(x_online_token), req.piece_type, req.to_row, req.to_col)


@router.post("/matches/{match_id}/boushou")
def boushou(match_id: str, req: BoushouRequest, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.boushou, match_id, _token(x_online_token),
                req.from_row, req.from_col, req.to_row, req.to_col, req.target_index)


@router.post("/matches/{match_id}/setup/place")
def setup_place(match_id: str, req: SetupPlaceRequest, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.setup_place, match_id, _token(x_online_token), req.piece_type, req.to_row, req.to_col)


@router.post("/matches/{match_id}/setup/done")
def setup_done(match_id: str, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.setup_done, match_id, _token(x_online_token))


@router.post("/matches/{match_id}/resign")
def resign(match_id: str, x_online_token: Optional[str] = TokenHeader):
    return _run(STORE.resign, match_id, _token(x_online_token))


@router.post("/matches/{match_id}/abort")
def abort(match_id: str, x_online_token: Optional[str] = TokenHeader):
    """始まる前に取りやめる（もう始まっていたら 409。投了にはしない）"""
    return _run(STORE.abort, match_id, _token(x_online_token))
