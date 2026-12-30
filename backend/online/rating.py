"""オンライン対戦のレーティング（イロレーティング）。

- 初めての人は INITIAL（1500）。ランダム対局の勝ち・負け・引き分けで動く（部屋の対局・不成立では動かない）
- 1 局で動く幅は K ×（結果 − 期待した結果）。結果は勝ち 1・引き分け 0.5・負け 0、
  期待した結果 = 1 / (1 + 10^((相手 − 自分) / 400))（相手より 200 高ければ 0.76）
  - K は最初の PROVISIONAL_GAMES 局は 40（早く実力の近くへ動く）、その後は 20
  - 同じくらいの相手に勝てば +10 前後（最初のうちは +20 前後）
- 全ルール共通（pool = "all"）。ルールごとに分けるときは pool にルール名を入れる（schema.sql）
- 保存先: 環境変数 DATABASE_URL があれば PostgreSQL（schema.sql の gungi スキーマ）、なければメモリだけ（再起動で消える）
  - 画面に返す値はメモリ（キャッシュ）から返す。データベースへの書き込みは 1 本のスレッドで順に行い、対局を待たせない
  - 書き込みは「今の値 + 増えた分」の形にする。データベースが一時的に読めず 1500 から数えた人がいても、
    データベースの値を上書きして消すことはない（次に読めたときに正しい値に戻る）
- 対局者はトークン（端末の合言葉）の SHA-256 で見分ける。トークンそのものはデータベースに残さない
"""

import hashlib
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

INITIAL = 1500.0
PROVISIONAL_GAMES = 20
K_PROVISIONAL = 40.0
K_NORMAL = 20.0
POOL = "all"

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
DB_DOWN_S = 30.0          # データベースに届かなかったら、この秒数は読みに行かない（相手を探す人を待たせない）
LOAD_LOCK_WAIT_S = 3.0    # 読むときに、書き込み中の接続が空くのを待つ上限


@dataclass
class Rating:
    rating: float = INITIAL
    games: int = 0
    wins: int = 0
    losses: int = 0
    draws: int = 0

    def view(self) -> dict:
        return {"rating": round(self.rating), "games": self.games,
                "wins": self.wins, "losses": self.losses, "draws": self.draws}


def expected(r: float, opp: float) -> float:
    """r の人が opp の人と指したときに期待される結果（0〜1）"""
    return 1.0 / (1.0 + 10.0 ** ((opp - r) / 400.0))


def k_factor(games: int) -> float:
    return K_PROVISIONAL if games < PROVISIONAL_GAMES else K_NORMAL


def delta(me: Rating, opp: Rating, score: float) -> float:
    """1 局で動く幅（score: 勝ち 1・引き分け 0.5・負け 0）"""
    return k_factor(me.games) * (score - expected(me.rating, opp.rating))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _after(r: Rating, d: float, score: float) -> Rating:
    return Rating(r.rating + d, r.games + 1, r.wins + (score == 1.0), r.losses + (score == 0.0), r.draws + (score == 0.5))


@dataclass
class _Job:
    match_id: str
    level: str
    winner: Optional[str]
    reason: str
    moves: int
    kifu: str
    players: Dict[str, Tuple[str, Optional[str], Rating, float, float]]   # 色 → (トークン, 名前, 前の値, 増えた分, 結果)


class RatingBook:
    """レーティングの置き場所（メモリのキャッシュ + あればデータベース）"""

    def __init__(self, db_url: Optional[str] = None):
        self.db_url = db_url or None
        self.lock = threading.Lock()
        self.cache: Dict[str, Rating] = {}
        self.loaded: set = set()             # データベースから読めた（か、データベースを使わない）人のトークン
        self.names: Dict[str, str] = {}
        self._conn = None
        self._conn_lock = threading.Lock()
        self._schema_ready = False
        self._down_until = 0.0
        self._jobs: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self._writer: Optional[threading.Thread] = None
        if self.db_url:
            self._writer = threading.Thread(target=self._write_loop, name="rating-writer", daemon=True)
            self._writer.start()

    @property
    def persistent(self) -> bool:
        return self.db_url is not None

    # ── 読む ────────────────────────────────────────────────────────────────

    def peek(self, token: str) -> Rating:
        """キャッシュの値（なければ初めての人の値）。データベースは読まない（対局のロックの中で使う）"""
        with self.lock:
            return replace(self.cache.get(token, Rating()))

    def load(self, token: str) -> Rating:
        """データベースから読んでキャッシュに入れる（読めなければキャッシュの値のまま）。相手を探す・部屋に入る前に呼ぶ"""
        with self.lock:
            if not self.persistent or token in self.loaded or time.monotonic() < self._down_until:
                return replace(self.cache.get(token, Rating()))
        try:
            found = self._db_load(token)
        except Exception:
            logger.exception("rating load failed")
            self._down_until = time.monotonic() + DB_DOWN_S
            return self.peek(token)
        with self.lock:
            if token not in self.loaded:     # 読んでいる間に対局が終わってキャッシュが進んでいたら、そちらを残す
                self.cache[token] = found or Rating()
                self.loaded.add(token)
            return replace(self.cache[token])

    def set_name(self, token: str, name: Optional[str]) -> None:
        if name:
            with self.lock:
                self.names[token] = name

    # ── 対局の結果 ──────────────────────────────────────────────────────────

    def record(self, match_id: str, level: str, seats: Dict[str, str], names: Dict[str, Optional[str]],
               winner: Optional[str], reason: str, moves: int, kifu: str) -> dict:
        """終局した対局でレーティングを動かし、{色: {before, after, delta}} を返す（データベースへは後で書く）"""
        with self.lock:
            before = {c: replace(self.cache.get(seats[c], Rating())) for c in ("black", "white")}
            score = {c: 0.5 if winner is None else (1.0 if winner == c else 0.0) for c in ("black", "white")}
            d = {"black": delta(before["black"], before["white"], score["black"]),
                 "white": delta(before["white"], before["black"], score["white"])}
            for c in ("black", "white"):
                self.cache[seats[c]] = _after(before[c], d[c], score[c])
            job = _Job(match_id, level, winner, reason, moves, kifu, {
                c: (seats[c], names.get(c) or self.names.get(seats[c]), before[c], d[c], score[c])
                for c in ("black", "white")})
        if self.persistent:
            self._jobs.put(job)
        return {c: {"before": round(before[c].rating), "after": round(before[c].rating + d[c]),
                    "delta": round(before[c].rating + d[c]) - round(before[c].rating)}
                for c in ("black", "white")}

    # ── テスト用 ────────────────────────────────────────────────────────────

    def reset(self) -> None:
        """メモリのキャッシュを空にする（データベースは消さない）"""
        self.flush()
        with self.lock:
            self.cache.clear()
            self.loaded.clear()
            self.names.clear()

    def flush(self, timeout: float = 10.0) -> None:
        """データベースへの書き込みが終わるまで待つ"""
        if not self.persistent:
            return
        end = time.monotonic() + timeout
        while self._jobs.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.02)

    # ── データベース ────────────────────────────────────────────────────────

    def _connect(self):
        import psycopg   # データベースを使うときだけ読み込む
        # prepare_threshold=None: Supabase の接続プール（pgbouncer 互換）でも動くよう、名前付きの準備文を使わない
        return psycopg.connect(self.db_url, autocommit=True, prepare_threshold=None, connect_timeout=5)

    def _run(self, fn, lock_wait: Optional[float] = None):
        """接続を 1 本使い回して fn(conn) を実行する。切れていたら 1 回だけつなぎ直す。
        lock_wait: ほかの人が接続を使っているとき、空くのを待つ上限（None: いつまでも待つ）"""
        if not self._conn_lock.acquire(timeout=-1 if lock_wait is None else lock_wait):
            raise TimeoutError("rating database is busy")
        try:
            for attempt in range(2):
                try:
                    if self._conn is None or self._conn.closed:
                        self._conn = self._connect()
                    if not self._schema_ready:
                        self._conn.execute(SCHEMA_PATH.read_text())
                        self._schema_ready = True
                    return fn(self._conn)
                except Exception:
                    try:
                        if self._conn is not None:
                            self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if attempt == 1:
                        raise
        finally:
            self._conn_lock.release()

    def _db_load(self, token: str) -> Optional[Rating]:
        def q(conn):
            row = conn.execute(
                "select r.rating, r.games, r.wins, r.losses, r.draws from gungi.players p "
                "join gungi.ratings r on r.player_id = p.id and r.pool = %s where p.token_hash = %s",
                (POOL, token_hash(token))).fetchone()
            return Rating(float(row[0]), row[1], row[2], row[3], row[4]) if row else None
        return self._run(q, lock_wait=LOAD_LOCK_WAIT_S)

    def _db_write(self, job: _Job) -> None:
        def q(conn):
            with conn.transaction():
                ids = {}
                for c, (token, name, _, _, _) in job.players.items():
                    ids[c] = conn.execute(
                        "insert into gungi.players (token_hash, name) values (%s, %s) "
                        "on conflict (token_hash) do update set name = coalesce(excluded.name, gungi.players.name), "
                        "last_seen_at = now() returning id", (token_hash(token), name)).fetchone()[0]
                b, w = job.players["black"], job.players["white"]
                inserted = conn.execute(
                    "insert into gungi.rated_games (match_id, pool, level, black_id, white_id, winner, reason, "
                    "black_before, black_after, white_before, white_after, moves, kifu) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "on conflict (match_id) do nothing returning match_id",
                    (job.match_id, POOL, job.level, ids["black"], ids["white"], job.winner, job.reason,
                     b[2].rating, b[2].rating + b[3], w[2].rating, w[2].rating + w[3], job.moves, job.kifu),
                ).fetchone()
                if inserted is None:
                    return   # もう書いた対局（2 回数えない）
                for c, (_, _, _, d, score) in job.players.items():
                    win, loss, draw = int(score == 1.0), int(score == 0.0), int(score == 0.5)
                    conn.execute(
                        "insert into gungi.ratings (player_id, pool, rating, games, wins, losses, draws) "
                        "values (%s, %s, %s, 1, %s, %s, %s) "
                        "on conflict (player_id, pool) do update set rating = gungi.ratings.rating + %s, "
                        "games = gungi.ratings.games + 1, wins = gungi.ratings.wins + %s, "
                        "losses = gungi.ratings.losses + %s, draws = gungi.ratings.draws + %s, updated_at = now()",
                        (ids[c], POOL, INITIAL + d, win, loss, draw, d, win, loss, draw))
        self._run(q)

    def _write_loop(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                if job is None:
                    return
                for attempt in range(3):
                    try:
                        self._db_write(job)
                        break
                    except Exception:
                        logger.exception("rating write failed (match %s, attempt %d)", job.match_id, attempt + 1)
                        time.sleep(1.0 * (attempt + 1))
            finally:
                self._jobs.task_done()


def _book_from_env() -> RatingBook:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        logger.warning("DATABASE_URL is not set: online ratings are kept in memory only")
    return RatingBook(url or None)


BOOK = _book_from_env()
