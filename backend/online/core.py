"""オンライン対戦の中身: 対局・部屋・ランダム対局の待ち行列・持ち時間（すべてメモリ上）。

- 対局者は端末が作った合言葉（トークン）で見分ける。アカウントは作らない。
  トークンは本人の端末にだけあり、相手には見せない。
- 名前は本人がプロフィールで付けたもの（相手を探す・部屋を作る・部屋に入るときに送ってくる）。
  付けていなければトークンから作った「ゲスト1234」。
- 持ち時間はサーバーが測る。手番の人が指したときに使った時間を引き、
  持ち時間を使い切ったら 1 手ごとに秒読みの秒数以内に指す。過ぎたら時間切れ負け。
- 手番の人が長く通信してこなければ（アプリを閉じた・電波が切れた）切断負け。
- 時計は 2 人とも対局画面を開いてから動き出す（部屋を作った人は、招待リンクを LINE などで送っている間は
  ブラウザが止まっていて、相手が入ってもすぐには戻れないため）。決まった時間内に来なければ不成立（勝ち負けなし）。
- 時間切れ・切断は、だれかが問い合わせたとき（相手の待ち受けは 0.2 秒ごと）と sweep() で判定する。
- レーティング（online/rating.py）: ランダム対局はレーティングの近い人と組む（待つほど幅を広げる）。
  終局したランダム対局でレーティングを動かす（部屋の対局・不成立では動かさない）。
- 2 人がそろったら、対局開始の画面（相手の名前・レーティング）を見せる INTRO_S 秒のあとで時計を動かす。

時刻はすべて now()（テストで差し替える）。
"""

import hashlib
import random
import re
import secrets
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from models.game_state import GameState
from logic.game_engine import (
    create_initial_state, apply_move, apply_arata, apply_setup_place,
    apply_setup_done, apply_boushou,
)
from logic.movement import get_valid_moves
from logic.arata import get_valid_arata_positions
from logic.setup import get_valid_setup_positions
from logic import kifu as kifu_format
from online import rating as rating_mod
from online.rating import RatingBook

LEVELS = ("nyumon", "shokyuu", "chukyuu", "joukyuu")
COLORS = ("black", "white")


@dataclass(frozen=True)
class TimeControl:
    id: str
    label: str
    main_s: int       # 持ち時間（秒）
    byoyomi_s: int    # 持ち時間を使い切った後、1 手ごとに使える秒数


TIME_CONTROLS: Dict[str, TimeControl] = {
    "short":  TimeControl("short",  "5分・切れたら1手20秒",  5 * 60, 20),
    "normal": TimeControl("normal", "10分・切れたら1手30秒", 10 * 60, 30),
    "long":   TimeControl("long",   "30分・切れたら1手60秒", 30 * 60, 60),
}
# ランダム対局の持ち時間（人が少ないうちは分けると相手が見つからないので 1 種類だけ）
RANDOM_TIME_CONTROL = "normal"

GRACE_S = 1.5              # 通信の遅れの分、時間切れの判定を少し待つ
DISCONNECT_LOSS_S = 90     # 手番の人がこの秒数通信してこなければ切断負け
CONNECTED_S = 30           # 最後の通信からこの秒数以内なら「接続中」と表示する
QUEUE_STALE_S = 30         # ランダム対局の待ちで、この秒数問い合わせがなければ待ちから外す
# 部屋を作った人がこの秒数問い合わせてこなければ部屋を閉じる（招待リンクを LINE などで送っている間は
# ブラウザが止まって問い合わせが来ないので長めにする）
ROOM_HOST_STALE_S = 10 * 60
# 対局が決まってから、2 人とも対局画面を開くまで待つ時間。過ぎたら不成立（"aborted"・勝ち負けなし）
JOIN_TIMEOUT_S = {"random": 30, "room": 3 * 60}
ROOM_TTL_S = 30 * 60       # 相手が来ないまま部屋を残しておく時間
FINISHED_TTL_S = 30 * 60   # 終局した対局を残しておく時間（結果・棋譜を受け取れるように）
MATCHED_NOTICE_TTL_S = 10 * 60   # 「相手が見つかった」の知らせを残しておく時間
SWEEP_INTERVAL_S = 5
MAX_MOVES = 500            # 対局の手数の上限（初期配置を除く）。超えたら引き分け
INTRO_S = 4.0              # 2 人がそろってから時計を動かすまで（対局開始の画面を見せる間）
# ランダム対局で組む相手のレーティングの差の上限: 待ち始めは RATING_WINDOW_BASE、1 秒待つごとに RATING_WINDOW_GROW 広げ、
# RATING_WINDOW_ANY_S 秒待ったらだれとでも組む（人が少ないうちに待たせ続けないため）
RATING_WINDOW_BASE = 150.0
RATING_WINDOW_GROW = 25.0
RATING_WINDOW_ANY_S = 30.0
MATCH_RETRY_S = 1.0        # 待っている間、この秒数ごとに相手を探し直す（待つほど幅が広がるため）
MAX_MATCHES = 500
MAX_ROOMS = 500
MAX_QUEUE = 500

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
NAME_MAX = 10              # 名前の長さの上限（文字。画面の lib/profile.ts と同じ）
ROOM_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 見間違えやすい 0 O 1 I は使わない
ROOM_CODE_LEN = 6


def now() -> float:
    return time.monotonic()


class OnlineError(Exception):
    """画面に出せる日本語のエラー（status は HTTP のステータス）"""

    def __init__(self, status: int, message: str, data: Optional[dict] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data or {}


def _other(color: str) -> str:
    return "white" if color == "black" else "black"


def check_token(token: Optional[str]) -> str:
    if not token or not TOKEN_RE.match(token):
        raise OnlineError(401, "端末の識別子がありません。画面を読み込み直してください。")
    return token


def guest_name(token: str) -> str:
    """名前を付けていない人の表示名（トークンから決まる。画面の lib/profile.ts の guestName と同じ計算）"""
    n = int(hashlib.sha256(token.encode()).hexdigest(), 16) % 9000 + 1000
    return f"ゲスト{n}"


def clean_name(raw: Optional[str]) -> Optional[str]:
    """本人が付けた名前を整える。制御文字・見えない文字を除き、空白は 1 つにまとめ、NAME_MAX 文字で切る。
    何も残らなければ None（「ゲスト1234」を使う）"""
    if not raw:
        return None
    s = "".join(" " if ch.isspace() else ch for ch in raw)    # 改行・タブなどは空白に
    s = "".join(ch for ch in s if not unicodedata.category(ch).startswith("C"))
    s = " ".join(s.split())[:NAME_MAX].strip()
    return s or None


def normalize_room_code(code: str) -> str:
    return code.strip().upper()


@dataclass
class Match:
    id: str
    kind: str                       # "random" / "room"
    room_code: Optional[str]
    state: GameState
    seats: Dict[str, str]           # 色 → トークン
    tc: TimeControl
    main_left: Dict[str, float]     # 残りの持ち時間（秒）。手番の人の分は turn_started からの経過をまだ引いていない
    turn_started: float
    last_seen: Dict[str, float]
    created: float
    # 本人が付けた名前（色 → 名前。付けていなければ None で「ゲスト1234」を出す）
    names: Dict[str, Optional[str]] = field(default_factory=lambda: {"black": None, "white": None})
    # 対局を始めたときのレーティング（色 → Rating.view()）。対局開始の画面と対局者の欄に出す
    ratings: Dict[str, dict] = field(default_factory=dict)
    rated: bool = False             # レーティングを動かす対局か（ランダム対局だけ）
    rating_change: Optional[Dict[str, dict]] = None   # 終局で動いたレーティング（色 → {before, after, delta}）
    # 対局画面を開いたか。2 人とも開いたら started になり、時計が動き出す
    joined: Dict[str, bool] = field(default_factory=lambda: {"black": False, "white": False})
    started: bool = False
    ended_at: Optional[float] = None
    version: int = 1                # 変わるたびに 1 増える（待ち受けている画面に知らせる）

    def color_of(self, token: str) -> Optional[str]:
        for c in COLORS:
            if self.seats[c] == token:
                return c
        return None

    def deadline(self) -> float:
        """手番の人が時間切れになる時刻"""
        p = self.state.current_player
        return self.turn_started + self.main_left[p] + self.tc.byoyomi_s

    def join_deadline(self) -> float:
        """2 人がそろわないまま、この時刻を過ぎたら不成立"""
        return self.created + JOIN_TIMEOUT_S[self.kind]


@dataclass
class QueueEntry:
    token: str
    level: str
    enqueued: float
    last_poll: float
    name: Optional[str] = None
    rating: float = rating_mod.INITIAL


def rating_window(waited_s: float) -> float:
    """待ち始めてから waited_s 秒の人が組めるレーティングの差の上限"""
    if waited_s >= RATING_WINDOW_ANY_S:
        return float("inf")
    return RATING_WINDOW_BASE + RATING_WINDOW_GROW * max(0.0, waited_s)


@dataclass
class Room:
    code: str
    host: str
    level: str
    tc: TimeControl
    created: float
    host_seen: float
    host_name: Optional[str] = None
    match_id: Optional[str] = None
    closed: bool = False


@dataclass
class Store:
    matches: Dict[str, Match] = field(default_factory=dict)
    rooms: Dict[str, Room] = field(default_factory=dict)
    queue: Dict[str, QueueEntry] = field(default_factory=dict)
    # ランダム対局で相手が見つかった人への知らせ（トークン → (対局ID, 時刻)）
    matched: Dict[str, Tuple[str, float]] = field(default_factory=dict)
    # 終局していない対局（トークン → 対局ID）。1 人が同時に 2 局指さないように使う
    active: Dict[str, str] = field(default_factory=dict)
    last_sweep: float = 0.0
    lock: threading.RLock = field(default_factory=threading.RLock)
    ratings: RatingBook = field(default_factory=lambda: rating_mod.BOOK)

    # ── 共通 ────────────────────────────────────────────────────────────────

    def reset(self) -> None:
        with self.lock:
            self.matches.clear(); self.rooms.clear(); self.queue.clear()
            self.matched.clear(); self.active.clear()
            self.last_sweep = 0.0
        self.ratings.reset()

    def _maybe_sweep(self, t: float) -> None:
        if t - self.last_sweep >= SWEEP_INTERVAL_S:
            self.sweep(t)

    def sweep(self, t: Optional[float] = None) -> None:
        """時間切れ・切断の判定と、古いデータの片付け"""
        t = now() if t is None else t
        with self.lock:
            self.last_sweep = t
            for m in list(self.matches.values()):
                self._check_time(m, t)
                if m.ended_at is not None and t - m.ended_at > FINISHED_TTL_S:
                    del self.matches[m.id]
            for token, e in list(self.queue.items()):
                if t - e.last_poll > QUEUE_STALE_S:
                    del self.queue[token]
            for code, r in list(self.rooms.items()):
                if t - r.created > ROOM_TTL_S + FINISHED_TTL_S:
                    del self.rooms[code]
                elif r.match_id is None and not r.closed and (
                        t - r.created > ROOM_TTL_S or t - r.host_seen > ROOM_HOST_STALE_S):
                    r.closed = True
            for token, (mid, at) in list(self.matched.items()):
                if t - at > MATCHED_NOTICE_TTL_S or mid not in self.matches:
                    del self.matched[token]
            for token, mid in list(self.active.items()):
                m = self.matches.get(mid)
                if m is None or m.state.game_over:
                    del self.active[token]

    def _ensure_free(self, token: str) -> None:
        """対局中の人は新しい対局を始められない（終わっていない対局の ID を知らせる）"""
        mid = self.active.get(token)
        if mid is not None:
            m = self.matches.get(mid)
            if m is not None and not m.state.game_over:
                raise OnlineError(409, "まだ終わっていない対局があります。", {"match_id": mid})
            del self.active[token]

    def _busy(self, token: str) -> bool:
        mid = self.active.get(token)
        m = self.matches.get(mid) if mid else None
        return m is not None and not m.state.game_over

    def _close_waiting_rooms(self, token: str) -> None:
        for r in self.rooms.values():
            if r.host == token and r.match_id is None:
                r.closed = True

    def _new_match(self, kind: str, room_code: Optional[str], level: str, tc: TimeControl,
                   a: str, b: str, t: float,
                   name_a: Optional[str] = None, name_b: Optional[str] = None) -> Match:
        if len(self.matches) >= MAX_MATCHES:
            raise OnlineError(503, "オンライン対戦が混み合っています。しばらくしてからもう一度お試しください。")
        (black, name_black), (white, name_white) = (
            ((a, name_a), (b, name_b)) if random.random() < 0.5 else ((b, name_b), (a, name_a)))
        state = create_initial_state(level, "pvp")
        m = Match(
            id=str(uuid.uuid4()), kind=kind, room_code=room_code, state=state,
            seats={"black": black, "white": white}, tc=tc,
            main_left={"black": float(tc.main_s), "white": float(tc.main_s)},
            turn_started=t, last_seen={"black": t, "white": t}, created=t,
            names={"black": name_black, "white": name_white},
            ratings={"black": self.ratings.peek(black).view(), "white": self.ratings.peek(white).view()},
            rated=kind == "random",
        )
        self.matches[m.id] = m
        self.active[a] = m.id
        self.active[b] = m.id
        return m

    def active_match(self, token: str) -> Optional[str]:
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            mid = self.active.get(token)
            m = self.matches.get(mid) if mid else None
            if m is None:
                return None
            self._check_time(m, t)
            return None if m.state.game_over else m.id

    # ── ランダム対局 ─────────────────────────────────────────────────────────

    def enqueue(self, token: str, level: str, name: Optional[str] = None) -> dict:
        if level not in LEVELS:
            raise OnlineError(400, "ルールが正しくありません。")
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            self._ensure_free(token)
            self._close_waiting_rooms(token)   # ランダム対局を待つなら、作った部屋は閉じる
            self.matched.pop(token, None)
            self.queue.pop(token, None)
            me = QueueEntry(token, level, t, t, clean_name(name), self.ratings.peek(token).rating)
            m = self._pair(me, t)
            if m is not None:
                return {"status": "matched", "match_id": m.id}
            if len(self.queue) >= MAX_QUEUE:
                raise OnlineError(503, "オンライン対戦が混み合っています。しばらくしてからもう一度お試しください。")
            self.queue[token] = me
            return {"status": "waiting", "level": level, "waiting": self._waiting_count(level)}

    def _pair(self, me: QueueEntry, t: float) -> Optional[Match]:
        """me と組める人のうち、レーティングがいちばん近い人（同じなら長く待っている人）と対局を作る。
        組めるのは、差がどちらかの上限（rating_window）以内の人"""
        best = None
        for e in self.queue.values():
            if (e.level != me.level or e.token == me.token or t - e.last_poll > QUEUE_STALE_S
                    or self._busy(e.token)):
                continue
            diff = abs(e.rating - me.rating)
            if diff > max(rating_window(t - e.enqueued), rating_window(t - me.enqueued)):
                continue
            key = (diff, e.enqueued)
            if best is None or key < best[0]:
                best = (key, e)
        if best is None:
            return None
        partner = best[1]
        self.queue.pop(partner.token, None)
        self.queue.pop(me.token, None)
        m = self._new_match("random", None, me.level, TIME_CONTROLS[RANDOM_TIME_CONTROL],
                            partner.token, me.token, t, partner.name, me.name)
        self.matched[partner.token] = (m.id, t)
        self.matched[me.token] = (m.id, t)
        return m

    def try_match(self, token: str) -> Optional[str]:
        """待っている人の相手を探し直す（待つほど組める幅が広がるため）。組めたら対局 ID"""
        t = now()
        with self.lock:
            hit = self.matched.get(token)
            if hit is not None and hit[0] in self.matches:
                return hit[0]
            e = self.queue.get(token)
            if e is None:
                return None
            e.last_poll = t
            m = self._pair(e, t)
            return m.id if m is not None else None

    def _waiting_count(self, level: str) -> int:
        return sum(1 for e in self.queue.values() if e.level == level)

    def queue_status(self, token: str) -> dict:
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            hit = self.matched.get(token)
            if hit is not None and hit[0] in self.matches:
                return {"status": "matched", "match_id": hit[0]}
            e = self.queue.get(token)
            if e is None:
                return {"status": "none"}
            e.last_poll = t
            m = self._pair(e, t)
            if m is not None:
                return {"status": "matched", "match_id": m.id}
            return {"status": "waiting", "level": e.level, "waiting": self._waiting_count(e.level)}

    def dequeue(self, token: str) -> dict:
        """待つのをやめる。もう相手が見つかっていたら、その対局を返す（相手を待たせないため）"""
        with self.lock:
            self.queue.pop(token, None)
            hit = self.matched.get(token)
            if hit is not None and hit[0] in self.matches:
                return {"status": "matched", "match_id": hit[0]}
            return {"status": "none"}

    # ── 部屋 ────────────────────────────────────────────────────────────────

    def create_room(self, token: str, level: str, tc_id: str, name: Optional[str] = None) -> dict:
        if level not in LEVELS:
            raise OnlineError(400, "ルールが正しくありません。")
        tc = TIME_CONTROLS.get(tc_id)
        if tc is None:
            raise OnlineError(400, "持ち時間が正しくありません。")
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            self._ensure_free(token)
            self.queue.pop(token, None)
            self._close_waiting_rooms(token)   # 1 人 1 部屋（前に作った待ちの部屋は閉じる）
            if sum(1 for r in self.rooms.values() if not r.closed and r.match_id is None) >= MAX_ROOMS:
                raise OnlineError(503, "オンライン対戦が混み合っています。しばらくしてからもう一度お試しください。")
            for _ in range(20):
                code = "".join(secrets.choice(ROOM_CODE_CHARS) for _ in range(ROOM_CODE_LEN))
                if code not in self.rooms:
                    break
            else:
                raise OnlineError(503, "部屋を作れませんでした。もう一度お試しください。")
            self.rooms[code] = Room(code, token, level, tc, t, t, clean_name(name))
            return self._room_view(self.rooms[code], token)

    def _room_view(self, r: Room, token: str) -> dict:
        if r.match_id is not None:
            status = "matched"
        elif r.closed:
            status = "closed"
        else:
            status = "waiting"
        view = {
            "code": r.code, "status": status, "level": r.level,
            "time_control": tc_view(r.tc), "is_host": r.host == token,
        }
        # 対局 ID は部屋の 2 人にだけ知らせる
        m = self.matches.get(r.match_id) if r.match_id else None
        if m is not None and m.color_of(token) is not None:
            view["match_id"] = m.id
        return view

    def room_status(self, token: str, code: str) -> dict:
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            r = self.rooms.get(normalize_room_code(code))
            if r is None:
                raise OnlineError(404, "部屋が見つかりません。合言葉を確かめてください。")
            if r.host == token:
                r.host_seen = t
            return self._room_view(r, token)

    def join_room(self, token: str, code: str, name: Optional[str] = None) -> dict:
        t = now()
        with self.lock:
            self._maybe_sweep(t)
            r = self.rooms.get(normalize_room_code(code))
            if r is None:
                raise OnlineError(404, "部屋が見つかりません。合言葉を確かめてください。")
            if r.match_id is not None:
                m = self.matches.get(r.match_id)
                if m is not None and m.color_of(token) is not None:
                    return self._room_view(r, token)    # 2 回押した・読み込み直した
                raise OnlineError(409, "この部屋はもう対局が始まっています。")
            if r.closed:
                raise OnlineError(410, "この部屋は閉じられました。")
            if r.host == token:
                raise OnlineError(400, "自分で作った部屋には入れません。相手に合言葉を送ってください。")
            if t - r.host_seen > ROOM_HOST_STALE_S:
                r.closed = True
                raise OnlineError(410, "部屋を作った人が見つかりません。もう一度部屋を作ってもらってください。")
            if self._busy(r.host):
                r.closed = True
                raise OnlineError(410, "部屋を作った人は別の対局を始めました。")
            self._ensure_free(token)
            self.queue.pop(token, None)
            self._close_waiting_rooms(token)
            m = self._new_match("room", r.code, r.level, r.tc, r.host, token, t, r.host_name, clean_name(name))
            r.match_id = m.id
            return self._room_view(r, token)

    def close_room(self, token: str, code: str) -> dict:
        with self.lock:
            r = self.rooms.get(normalize_room_code(code))
            if r is None:
                raise OnlineError(404, "部屋が見つかりません。")
            if r.host != token:
                raise OnlineError(403, "部屋を閉じられるのは作った人だけです。")
            if r.match_id is None:
                r.closed = True
            return self._room_view(r, token)

    # ── 対局 ────────────────────────────────────────────────────────────────

    def _get_match(self, match_id: str, token: str) -> Tuple[Match, str]:
        m = self.matches.get(match_id)
        if m is None:
            raise OnlineError(404, "対局が見つかりません（終わってから時間がたったか、サーバーが再起動されました）。")
        color = m.color_of(token)
        if color is None:
            raise OnlineError(403, "この対局の対局者ではありません。")
        return m, color

    def _end(self, m: Match, winner: Optional[str], reason: str, t: float) -> None:
        if m.started and not m.state.game_over:
            # 手番の人の使った時間を残りから引いておく（終局後の表示用）
            p = m.state.current_player
            m.main_left[p] = max(0.0, m.main_left[p] - max(0.0, t - m.turn_started))
        m.state.game_over = True
        m.state.winner = winner
        m.state.end_reason = reason
        self._finished(m, t)

    def _finished(self, m: Match, t: float) -> None:
        """終局の後始末: 対局中の印を外し、ランダム対局ならレーティングを動かす"""
        m.ended_at = t
        m.version += 1
        for c in COLORS:
            if self.active.get(m.seats[c]) == m.id:
                del self.active[m.seats[c]]
        if m.rated and m.started and m.state.end_reason != "aborted" and m.rating_change is None:
            s = m.state
            m.rating_change = self.ratings.record(
                m.id, s.level, m.seats, m.names, s.winner, s.end_reason or "", len(s.move_history),
                kifu_format.from_state(s).encode())

    def _check_time(self, m: Match, t: float) -> bool:
        """手番の人の時間切れ・切断を判定する。終局させたら True"""
        if m.state.game_over:
            return False
        if not m.started:
            if t > m.join_deadline():
                self._end(m, None, "aborted", t)
                return True
            return False
        p = m.state.current_player
        if t > m.deadline() + GRACE_S:
            self._end(m, _other(p), "timeout", t)
            return True
        if t - max(m.last_seen[p], m.turn_started) > DISCONNECT_LOSS_S:
            self._end(m, _other(p), "disconnect", t)
            return True
        return False

    def _touch(self, m: Match, color: str, t: float) -> None:
        """対局者が来たことを記録する。2 人目が初めて来たら対局を始める（時計を動かす）"""
        m.last_seen[color] = t
        if not m.joined[color]:
            m.joined[color] = True
            if not m.started and all(m.joined.values()) and not m.state.game_over:
                m.started = True
                m.turn_started = t + INTRO_S    # 対局開始の画面を見せている間は時計を動かさない
                m.version += 1

    def match_view(self, match_id: str, token: str) -> dict:
        t = now()
        with self.lock:
            m, color = self._get_match(match_id, token)
            self._touch(m, color, t)      # 片付けより先に「来た」ことを記録する（来た人を切断負けにしない）
            self._maybe_sweep(t)
            self._check_time(m, t)
            return self._view(m, color, t)

    # 待ち受け（ロングポーリング）用。0.2 秒ごとに呼ばれるので、ロックを取らずに読む
    # （辞書の読み書き 1 回ずつは Python では途中の状態にならない。読み違えても、時間切れの最終判定は
    #   ロックを取る check_time で行うので、結果が変わるのは「気づくのが 1 回遅れる」だけ）

    def peek_match(self, match_id: str, token: str) -> Tuple[int, bool]:
        """(今の版, 時間切れ・切断の判定が要りそうか)。見に来たことも記録する"""
        t = now()
        m = self.matches.get(match_id)
        if m is None:
            raise OnlineError(404, "対局が見つかりません（終わってから時間がたったか、サーバーが再起動されました）。")
        color = m.color_of(token)
        if color is None:
            raise OnlineError(403, "この対局の対局者ではありません。")
        m.last_seen[color] = t
        due = not m.joined[color]     # まだ対局画面を開いたことになっていない → ロックを取って記録する
        if not m.state.game_over:
            if not m.started:
                due = due or t > m.join_deadline()
            else:
                p = m.state.current_player
                due = due or (t > m.deadline() + GRACE_S
                              or t - max(m.last_seen[p], m.turn_started) > DISCONNECT_LOSS_S)
        return m.version, due

    def sync_match(self, match_id: str, token: str) -> None:
        """ロックを取って、来たことの記録と時間切れ・切断・不成立の判定をする"""
        t = now()
        with self.lock:
            m, color = self._get_match(match_id, token)
            self._touch(m, color, t)
            self._check_time(m, t)

    def peek_queue(self, token: str) -> Optional[str]:
        """ランダム対局の待ち: 相手が見つかっていればその対局 ID。待ちを続けていることも記録する"""
        hit = self.matched.get(token)
        if hit is not None:
            return hit[0]
        e = self.queue.get(token)
        if e is not None:
            e.last_poll = now()
        return None

    def peek_room(self, code: str, token: str) -> Optional[str]:
        """部屋の状態（"waiting" / "matched" / "closed"、部屋がなければ None）。作った人が見に来たことも記録する"""
        r = self.rooms.get(normalize_room_code(code))
        if r is None:
            return None
        if r.host == token:
            r.host_seen = now()
        if r.match_id is not None:
            return "matched"
        return "closed" if r.closed else "waiting"

    def _view(self, m: Match, you: str, t: float) -> dict:
        s = m.state
        running = None if s.game_over or not m.started else s.current_player
        main_ms = {}
        for c in COLORS:
            left = m.main_left[c] - (max(0.0, t - m.turn_started) if c == running else 0.0)
            main_ms[c] = int(max(0.0, left) * 1000)
        kifu = kifu_format.from_state(s)
        return {
            "match_id": m.id,
            "version": m.version,
            "kind": m.kind,
            "room_code": m.room_code,
            "you": you,
            "started": m.started,
            # 2 人がそろうのを待っている間: 不成立になるまでの時間
            "join_deadline_ms": (int(max(0.0, m.join_deadline() - t) * 1000)
                                 if not m.started and not s.game_over else None),
            # 時計が動き出すまで（対局開始の画面を見せている間）
            "intro_ms": (int((m.turn_started - t) * 1000)
                         if m.started and not s.game_over and not s.move_history and t < m.turn_started else 0),
            "players": {
                c: {"name": m.names[c] or guest_name(m.seats[c]),
                    "connected": m.joined[c] and t - m.last_seen[c] <= CONNECTED_S,
                    "rating": m.ratings.get(c)}
                for c in COLORS
            },
            "rated": m.rated,
            "rating_change": m.rating_change,
            "clock": {
                "time_control": tc_view(m.tc),
                "main_ms": main_ms,
                "running": running,
                # 手番の人が時間切れになるまでの時間（持ち時間 + 秒読み）
                "deadline_ms": None if running is None else int(max(0.0, m.deadline() - t) * 1000),
            },
            "state": {**s.to_dict(m.id), "kifu": {"kifu": kifu.encode(), **kifu.meta()}},
        }

    def _act(self, match_id: str, token: str,
             action: Callable[[GameState], Tuple[bool, str]]) -> dict:
        """手番の人の操作を 1 つ行う（持ち時間を引き、手番が変わったら相手の時計を動かす）"""
        t = now()
        with self.lock:
            m, color = self._get_match(match_id, token)
            self._touch(m, color, t)      # 片付けより先に「来た」ことを記録する（来た人を切断負けにしない）
            self._maybe_sweep(t)
            if self._check_time(m, t):
                raise OnlineError(409, "対局は終わっています。")
            s = m.state
            if s.game_over:
                raise OnlineError(409, "対局は終わっています。")
            if not m.started:
                raise OnlineError(409, "相手が対局画面を開くのを待っています。")
            if s.current_player != color:
                raise OnlineError(409, "相手の手番です。")
            ok, error = action(s)
            if not ok:
                raise OnlineError(400, error)
            # 待った用の記録はオンラインでは使わない（メモリを抑える）
            s.state_snapshots.clear()
            used = max(0.0, t - m.turn_started)
            m.main_left[color] = max(0.0, m.main_left[color] - used)
            m.turn_started = t
            m.version += 1
            if not s.game_over and s.phase == "play" and len(s.move_history) >= MAX_MOVES:
                self._end(m, None, "move_limit", t)
            elif s.game_over:
                self._finished(m, t)
            return self._view(m, color, t)

    def move(self, match_id: str, token: str, fr: int, fc: int, tr: int, tc: int, action: str) -> dict:
        return self._act(match_id, token, lambda s: apply_move(s, fr, fc, tr, tc, action))

    def arata(self, match_id: str, token: str, piece_type: str, tr: int, tc: int) -> dict:
        return self._act(match_id, token, lambda s: apply_arata(s, piece_type, tr, tc))

    def boushou(self, match_id: str, token: str, fr: int, fc: int, tr: int, tc: int, idx: int) -> dict:
        return self._act(match_id, token, lambda s: apply_boushou(s, fr, fc, tr, tc, idx))

    def setup_place(self, match_id: str, token: str, piece_type: str, tr: int, tc: int) -> dict:
        return self._act(match_id, token, lambda s: apply_setup_place(s, piece_type, tr, tc))

    def setup_done(self, match_id: str, token: str) -> dict:
        return self._act(match_id, token, apply_setup_done)

    def resign(self, match_id: str, token: str) -> dict:
        """投了（自分の手番でなくてもできる）。始まる前（相手がまだ来ていない）なら取りやめ（不成立）"""
        t = now()
        with self.lock:
            m, color = self._get_match(match_id, token)
            self._touch(m, color, t)
            if not self._check_time(m, t):
                if m.state.game_over:
                    raise OnlineError(409, "対局は終わっています。")
                if m.started:
                    self._end(m, _other(color), "resign", t)
                else:
                    self._end(m, None, "aborted", t)
            return self._view(m, color, t)

    def abort(self, match_id: str, token: str) -> dict:
        """始まる前に取りやめる（不成立・勝ち負けなし）。もう始まっていたら 409（取りやめのつもりで負けにしない）"""
        t = now()
        with self.lock:
            m, color = self._get_match(match_id, token)
            m.last_seen[color] = t   # 「開いた」とは記録しない（記録すると、相手が来ていれば対局が始まってしまう）
            if self._check_time(m, t) or m.state.game_over:
                return self._view(m, color, t)    # もう終わっている（不成立になった・相手が取りやめた）
            if m.started:
                raise OnlineError(409, "相手が来たので、対局が始まりました。")
            self._end(m, None, "aborted", t)
            return self._view(m, color, t)

    # ── 指せる手（画面の緑のマス） ─────────────────────────────────────────

    def valid_moves(self, match_id: str, token: str, row: int, col: int) -> dict:
        with self.lock:
            m, _ = self._get_match(match_id, token)
            s = m.state
            if s.phase == "setup":
                return {"valid_moves": [], "enemy_tsuke_moves": []}
            o = get_valid_moves(s.board, row, col, s.rules.max_stack, s.rules.sui_can_tsuke)
            return {
                "valid_moves": [[r, c] for r, c in o.valid_moves],
                "enemy_tsuke_moves": [[r, c] for r, c in o.enemy_tsuke_moves],
            }

    def valid_arata(self, match_id: str, token: str) -> dict:
        with self.lock:
            m, color = self._get_match(match_id, token)
            s = m.state
            if s.phase == "setup":
                return {"valid_positions": []}
            pos = get_valid_arata_positions(s.board, color, s.rules.max_stack)
            return {"valid_positions": [[r, c] for r, c in pos]}

    def valid_setup_positions(self, match_id: str, token: str) -> dict:
        with self.lock:
            m, color = self._get_match(match_id, token)
            s = m.state
            if s.phase != "setup":
                return {"valid_positions": []}
            pos = get_valid_setup_positions(s.board, color, s.rules.max_stack)
            return {"valid_positions": [[r, c] for r, c in pos]}


def tc_view(tc: TimeControl) -> dict:
    return {"id": tc.id, "label": tc.label, "main_s": tc.main_s, "byoyomi_s": tc.byoyomi_s}


def config_view() -> dict:
    return {
        "levels": list(LEVELS),
        "time_controls": [tc_view(tc) for tc in TIME_CONTROLS.values()],
        "random_time_control": tc_view(TIME_CONTROLS[RANDOM_TIME_CONTROL]),
        "disconnect_loss_s": DISCONNECT_LOSS_S,
        "name_max": NAME_MAX,
    }


STORE = Store()
