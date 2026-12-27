"""オンライン対戦のレーティング（online/rating.py）: 計算と、データベースへの保存"""

import os

import pytest

from online import rating
from online.rating import Rating, RatingBook


def test_expected_score():
    assert rating.expected(1500, 1500) == 0.5
    assert round(rating.expected(1700, 1500), 2) == 0.76
    assert round(rating.expected(1500, 1700), 2) == 0.24


def test_delta_uses_bigger_k_for_new_players():
    new, old = Rating(1500, 0), Rating(1500, 30)
    assert rating.delta(new, old, 1.0) == 20
    assert rating.delta(old, new, 0.0) == -10
    assert rating.delta(Rating(1500, 19), old, 1.0) == 20
    assert rating.delta(Rating(1500, 20), old, 1.0) == 10
    # 強い相手に勝つと大きく上がり、弱い相手に勝っても少ししか上がらない
    assert rating.delta(Rating(1500, 30), Rating(1700, 30), 1.0) > 15
    assert rating.delta(Rating(1700, 30), Rating(1500, 30), 1.0) < 5


def test_memory_book_records_results():
    book = RatingBook(None)
    seats = {"black": "tokB" * 5, "white": "tokW" * 5}
    ch = book.record("m1", "nyumon", seats, {"black": "くろ", "white": None}, "white", "resign", 10, "G1.n.pp.wr.")
    assert ch == {"black": {"before": 1500, "after": 1480, "delta": -20},
                  "white": {"before": 1500, "after": 1520, "delta": 20}}
    assert book.load(seats["white"]).view() == {"rating": 1520, "games": 1, "wins": 1, "losses": 0, "draws": 0}
    assert book.peek(seats["black"]).losses == 1
    assert not book.persistent


def test_token_is_hashed():
    h = rating.token_hash("abcdefghijklmnopqrst")
    assert len(h) == 64 and "abcdefghijklmnopqrst" not in h


# ── データベース（TEST_DATABASE_URL に、消してよいテスト用の PostgreSQL を指定したときだけ） ──

DB_URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL が未設定")


@pytest.fixture
def db_book():
    import psycopg
    book = RatingBook(DB_URL)
    book.load("x" * 20)   # 表を作る
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute("truncate gungi.rated_games, gungi.ratings, gungi.players restart identity cascade")
    book.reset()
    yield book
    book.flush()


def rows(sql, params=None):
    import psycopg
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


@needs_db
def test_db_saves_and_loads_ratings(db_book):
    seats = {"black": "B" * 20, "white": "W" * 20}
    db_book.record("m1", "nyumon", seats, {"black": "くろ", "white": "しろ"}, "black", "capture", 42, "G1.n.pp.bs.x")
    db_book.flush()
    assert rows("select name from gungi.players order by id") == [("くろ",), ("しろ",)]
    r = rows("select p.name, r.rating, r.games, r.wins, r.losses from gungi.ratings r "
             "join gungi.players p on p.id = r.player_id order by p.name")
    assert r == [("くろ", 1520.0, 1, 1, 0), ("しろ", 1480.0, 1, 0, 1)]
    g = rows("select winner, reason, black_before, black_after, moves, kifu from gungi.rated_games")
    assert g == [("black", "capture", 1500.0, 1520.0, 42, "G1.n.pp.bs.x")]
    # トークンそのものは残さない
    assert rows("select count(*) from gungi.players where token_hash like 'B%' or token_hash like 'W%'") == [(0,)]
    # 再起動したサーバー（キャッシュが空）でも読める
    fresh = RatingBook(DB_URL)
    assert fresh.load(seats["black"]).view() == {"rating": 1520, "games": 1, "wins": 1, "losses": 0, "draws": 0}


@needs_db
def test_db_adds_to_stored_value_and_counts_once(db_book):
    seats = {"black": "B" * 20, "white": "W" * 20}
    db_book.record("m1", "nyumon", seats, {}, "black", "resign", 5, "")
    db_book.flush()
    # データベースを読まないまま（1500 から数えて）記録したサーバーがあっても、保存された値に足す
    other = RatingBook(DB_URL)
    other.record("m2", "nyumon", seats, {}, "black", "resign", 5, "")
    other.record("m2", "nyumon", seats, {}, "black", "resign", 5, "")   # 同じ対局は 2 回数えない
    other.flush()
    r = rows("select r.rating, r.games from gungi.ratings r join gungi.players p on p.id = r.player_id "
             "where p.token_hash = %s", (rating.token_hash(seats["black"]),))
    assert r == [(1540.0, 2)]
    assert rows("select count(*) from gungi.rated_games") == [(2,)]


@needs_db
def test_db_down_keeps_playing():
    book = RatingBook("postgresql://nobody@127.0.0.1:1/none?connect_timeout=1")
    assert book.load("Z" * 20).rating == 1500        # 読めなくても初めての人として続ける
    assert book._down_until > 0                       # しばらくは読みに行かない（相手を探す人を待たせない）
    book._db_load = lambda token: pytest.fail("データベースが落ちている間は読みに行かない")
    assert book.load("X" * 20).rating == 1500
    ch = book.record("m1", "nyumon", {"black": "Z" * 20, "white": "Y" * 20}, {}, None, "move_limit", 500, "")
    assert ch["black"]["delta"] == 0
