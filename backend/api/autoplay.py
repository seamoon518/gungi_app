"""
AI同士の対局をサーバー側で最後まで進める（観戦している画面を閉じても・スマホがスリープしても止まらない）。

対局ごとに 1 本のスレッドが「AI に 1 手指させる → 少し待つ」を終局まで繰り返す。
画面は GET /game/{id}/wait で変化を待って映すだけで、手を進める要求は送らない。

- 指した直後の対局の状態（応答の形）を Runner.latest に置いておく。探索中は対局のロックを持ったままなので、
  観戦側はロックを取らずにこれを読む（思考時間を延ばした探索では 1 手 30 秒かかることがある）
- 同時に進める対局は MAX_RUNNERS 局まで（閉じた画面の対局も終局まで動き続けるため、サーバーの負荷に上限を設ける）
- 「← ホーム」で観戦をやめたときは止める（stop）。画面を閉じただけなら止めない
"""

import logging
import threading
import time
from contextlib import AbstractContextManager
from typing import Callable, Dict, Optional

from fastapi import HTTPException

from logic.ai.engine import get_ai_move_and_apply
from models.game_state import GameState

logger = logging.getLogger(__name__)

# 同時に進める AI同士の対局の上限
MAX_RUNNERS = 8
# 1 手ごとに最低これだけ間をあける（秒）。観戦のテンポのため（初期配置は駒を並べるだけなので短く）
MOVE_INTERVAL = {"setup": 0.3, "play": 0.6}

LockedGame = Callable[[str], "AbstractContextManager[GameState]"]
Respond = Callable[[GameState, str], dict]


class Runner:
    def __init__(self, game_id: str, latest: dict):
        self.game_id = game_id
        self.latest = latest              # 直近の対局の状態（応答の形）
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None


_runners: Dict[str, Runner] = {}
_errors: Dict[str, str] = {}              # 止まった理由（AI が手を返せなかった等）。次に start するまで残す
_MAX_ERRORS = 500                         # 止まった理由を覚えておく対局の数（古いものから忘れる）
_lock = threading.Lock()


def _set_error(game_id: str, message: str) -> None:
    with _lock:
        _errors.pop(game_id, None)
        _errors[game_id] = message
        while len(_errors) > _MAX_ERRORS:
            _errors.pop(next(iter(_errors)))


class TooManyRunners(Exception):
    pass


def status(game_id: str) -> dict:
    """応答に付ける進行状況: running = サーバーで進めている最中か / error = 止まった理由"""
    with _lock:
        return {"running": game_id in _runners, "error": _errors.get(game_id)}


def latest(game_id: str) -> Optional[dict]:
    """進めている最中の対局の直近の状態（進めていなければ None）"""
    with _lock:
        runner = _runners.get(game_id)
    return runner.latest if runner else None


def start(game_id: str, state: GameState, locked_game: LockedGame, respond: Respond) -> None:
    """対局を進め始める（すでに進めていれば何もしない）。呼び出し側は対局のロックを持っていること"""
    runner = Runner(game_id, respond(state, game_id))
    with _lock:
        if game_id in _runners:
            return
        if len(_runners) >= MAX_RUNNERS:
            raise TooManyRunners()
        _errors.pop(game_id, None)
        _runners[game_id] = runner
    runner.thread = threading.Thread(
        target=_run, args=(runner, locked_game, respond), name=f"autoplay-{game_id[:8]}", daemon=True)
    runner.thread.start()


def stop(game_id: str) -> None:
    """進めるのをやめる。枠はすぐに空ける（考え中の 1 手は指してから止まる。
    すぐに start し直されても、対局のロックで 1 手ずつ順に指すので二重には指さない）"""
    with _lock:
        runner = _runners.pop(game_id, None)
    if runner:
        runner.stop.set()


def _run(runner: Runner, locked_game: LockedGame, respond: Respond) -> None:
    game_id = runner.game_id
    try:
        while not runner.stop.is_set():
            started = time.monotonic()
            with locked_game(game_id) as state:
                if state.game_over or runner.stop.is_set():
                    break
                ok, error = get_ai_move_and_apply(state)
                if not ok:
                    _set_error(game_id, error)
                    break
                runner.latest = respond(state, game_id)
                if state.game_over:
                    break
                interval = MOVE_INTERVAL.get(state.phase, MOVE_INTERVAL["play"])
            rest = interval - (time.monotonic() - started)
            if rest > 0:
                runner.stop.wait(rest)
    except HTTPException:
        pass                              # 対局が消えた（メモリの上限で古い対局から削除された）
    except Exception:
        logger.exception("autoplay failed: %s", game_id)
        _set_error(game_id, "AI の手を決められませんでした。")
    finally:
        with _lock:
            if _runners.get(game_id) is runner:
                del _runners[game_id]


def stop_all_for_tests(timeout: float = 5.0) -> None:
    """テスト用: 進めている対局をすべて止めて、スレッドが終わるのを待つ"""
    with _lock:
        runners = list(_runners.values())
        _runners.clear()
    for r in runners:
        r.stop.set()
    for r in runners:
        if r.thread:
            r.thread.join(timeout)
