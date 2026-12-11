"""
棋譜の形勢解析の API（logic/analysis.py を 1 局面ずつ進め、途中の結果を画面に返す）。

    POST /analysis           {kifu, mode}  解析を始める（同じ棋譜・同じ mode を解析中・解析済みならそれを返す）
                             → {id, mode, total, done, error, since, results, verify, unjudged}
    GET  /analysis/{id}?since=n      結果が n 個より増えるか、確かめ直しが進むか、終わるか、timeout 秒たつまで待って results[n:] を返す

- results は局面ごとの結果を届いた順に並べたもの。悪手の確かめ直しで同じ局面の結果がもう一度来たら、後のもので置き換える
  （logic/analysis.py の analyze）。verify = 確かめ直しの進み具合 {done, total}（始まる前は None）、
  unjudged = 悪手の印を付けない側（解析より長く考えたコムギの側）
- 解析は 1 局ごとに 1 本のスレッドで進める。1 局面ごとに _SEARCH_SEM を取るので、同時に読むのは 1 局面だけ
  （高速エンジンの作業領域は GUNGI_FAST_POOL 組しかないため。ほかの人の対局の AI を待たせない）
- 同時に解析する棋譜は MAX_JOBS 局まで、そのうち「じっくり」は MAX_DEEP_JOBS 局まで。
  画面が POLL_GRACE 秒問い合わせてこなければ（閉じたまま）やめる。少しのあいだ閉じても、開き直せば続きから受け取れる
- 解析し終えた結果は棋譜ごとに MAX_DONE 局ぶん覚えておく（同じ棋譜を別の人が開いてもすぐ返す）
"""

import asyncio
import hashlib
import logging
import threading
import time
from collections import OrderedDict
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from logic import analysis
from logic import kifu as kifu_format
from api.schemas import AnalysisRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/analysis", tags=["analysis"])

MAX_JOBS = 3          # 同時に解析する棋譜の数
MAX_DEEP_JOBS = 1     # そのうち「じっくり」の数（数分かかるので、ほかの人の解析を長く待たせない）
MAX_DONE = 100        # 解析し終えた結果を覚えておく棋譜の数
POLL_GRACE = 300.0    # 画面からの問い合わせがこれだけ途絶えたら解析をやめる（秒。スマホを少し閉じたくらいでは止めない）

_SEARCH_SEM = threading.Semaphore(1)


class Job:
    def __init__(self, job_id: str, kifu: kifu_format.Kifu, mode: str):
        self.id = job_id
        self.kifu = kifu
        self.mode = mode
        self.unjudged = [s for s in ("black", "white") if s not in analysis.judged_sides(kifu, analysis.MODES[mode])]
        self.verify: Optional[dict] = None
        self.total = analysis.frame_count(kifu)
        self.results: List[dict] = []
        self.done = False
        self.error: Optional[str] = None
        self.last_poll = time.monotonic()
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "version": analysis.VERSION, "mode": self.mode, "total": self.total,
                "done": self.done, "error": self.error, "since": since, "results": self.results[since:],
                "verify": self.verify, "unjudged": self.unjudged}


_jobs: Dict[str, Job] = {}                       # 解析中
_done: "OrderedDict[str, Job]" = OrderedDict()   # 解析し終えた（古いものから忘れる）
_lock = threading.Lock()


def _job_id(kifu: kifu_format.Kifu, mode: str) -> str:
    # 対局の結果の欄（u=対局中 など）が違っても指し手が同じなら局面は同じだが、終局の局面の扱いが変わるので棋譜全体で区別する
    return hashlib.sha1(f"{mode}|{kifu.encode()}".encode()).hexdigest()[:20]


def _find(job_id: str) -> Optional[Job]:
    with _lock:
        job = _jobs.get(job_id) or _done.get(job_id)
        if job is not None:
            job.last_poll = time.monotonic()
        return job


def _run(job: Job) -> None:
    try:
        def progress(done: int, total: int) -> None:
            job.verify = {"done": done, "total": total}
        for res in analysis.analyze(job.kifu, mode=job.mode, search=_search, progress=progress):
            if job.stop.is_set() or time.monotonic() - job.last_poll > POLL_GRACE:
                job.error = "解析を中断しました。"
                return
            job.results.append(res)
        job.done = True
    except Exception:
        logger.exception("analysis failed: %s", job.id)
        job.error = "解析できませんでした。"
    finally:
        with _lock:
            if _jobs.get(job.id) is job:
                del _jobs[job.id]
            if job.done:
                _done[job.id] = job
                _done.move_to_end(job.id)
                while len(_done) > MAX_DONE:
                    _done.popitem(last=False)


def _search(state, time_limit: float):
    with _SEARCH_SEM:
        return analysis.search_position(state, time_limit)


@router.post("")
def start_analysis(req: AnalysisRequest):
    try:
        kifu = kifu_format.parse(req.kifu)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    job_id = _job_id(kifu, req.mode)
    job = _find(job_id)
    if job is not None:
        return job.view()
    if not analysis.engine_ready():
        raise HTTPException(status_code=503, detail="AIの準備中です。1分ほどしてからもう一度お試しください。")
    job = Job(job_id, kifu, req.mode)
    with _lock:
        existing = _jobs.get(job_id) or _done.get(job_id)
        if existing is not None:
            return existing.view()
        if len(_jobs) >= MAX_JOBS:
            raise HTTPException(status_code=503, detail="解析が混み合っています。しばらくしてからもう一度お試しください。")
        if req.mode == "deep" and sum(1 for j in _jobs.values() if j.mode == "deep") >= MAX_DEEP_JOBS:
            raise HTTPException(status_code=503, detail="じっくり解析が混み合っています。しばらくしてからもう一度お試しください（ふつうの解析はすぐ始められます）。")
        _jobs[job_id] = job
    job.thread = threading.Thread(target=_run, args=(job,), name=f"analysis-{job_id[:8]}", daemon=True)
    job.thread.start()
    return job.view()


@router.get("/{job_id}")
async def get_analysis(
    job_id: str,
    since: int = Query(0, ge=0),
    timeout: float = Query(20.0, ge=0, le=25),
):
    """結果が since 個より増えるか、確かめ直しが進むか、終わる（中断も含む）か、timeout 秒たつまで待って results[since:] を返す"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    seen_verify: object = ...
    while True:
        job = _find(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="解析が見つかりません。もう一度「形勢を解析」を押してください。")
        if seen_verify is ...:
            seen_verify = job.verify
        failed = job.error is not None and job.id not in _jobs
        # 確かめ直しが始まった・進んだときも返す（局面の結果が増えなくても進み具合を画面に出す）
        if len(job.results) > since or job.done or failed or job.verify != seen_verify or loop.time() >= deadline:
            return job.view(since)
        await asyncio.sleep(0.1)


def stop_all_for_tests(timeout: float = 10.0) -> None:
    """テスト用: 解析中のものを止めてスレッドが終わるのを待ち、覚えている結果も忘れる"""
    with _lock:
        jobs = list(_jobs.values())
    for j in jobs:
        j.stop.set()
    for j in jobs:
        if j.thread:
            j.thread.join(timeout)
    with _lock:
        _jobs.clear()
        _done.clear()
