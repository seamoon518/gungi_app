-- オンライン対戦のレーティングを残す表（PostgreSQL）。
-- サーバーは起動時にこのファイルを流す（何度流しても同じ。表がなければ作るだけ）。
-- 別のデータベースに移すときは、環境変数 DATABASE_URL を変えるだけでよい。
--
-- - 表は gungi スキーマにまとめる（同じデータベースをほかのアプリと分け合っても混ざらない。
--   Supabase の公開 API が出すのは public スキーマだけなので、ここはブラウザからは読めない）
-- - 対局者はトークン（端末の合言葉）の SHA-256 で見分ける。トークンそのものは残さない
-- - レーティングは pool ごとに持つ。今は 'all'（全ルール共通）だけ。ルールごとに分けるときは pool にルール名を入れる
--   （対局の記録 rated_games から、ルールごとのレーティングを計算し直せる）

create schema if not exists gungi;

create table if not exists gungi.players (
  id bigint generated always as identity primary key,
  token_hash text not null unique,
  name text,
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now()
);

create table if not exists gungi.ratings (
  player_id bigint not null references gungi.players (id) on delete cascade,
  pool text not null default 'all',
  rating double precision not null default 1500,
  games integer not null default 0,
  wins integer not null default 0,
  losses integer not null default 0,
  draws integer not null default 0,
  updated_at timestamptz not null default now(),
  primary key (player_id, pool)
);

create index if not exists ratings_pool_rating_idx on gungi.ratings (pool, rating desc);

-- レーティングを動かした対局（ランダム対局だけ。部屋の対局・不成立は入れない）
create table if not exists gungi.rated_games (
  match_id text primary key,
  pool text not null,
  level text not null,
  black_id bigint not null references gungi.players (id) on delete cascade,
  white_id bigint not null references gungi.players (id) on delete cascade,
  winner text check (winner in ('black', 'white')),   -- null = 引き分け
  reason text not null,
  black_before double precision not null,
  black_after double precision not null,
  white_before double precision not null,
  white_after double precision not null,
  moves integer not null,
  kifu text,
  finished_at timestamptz not null default now()
);

create index if not exists rated_games_black_idx on gungi.rated_games (black_id, finished_at desc);
create index if not exists rated_games_white_idx on gungi.rated_games (white_id, finished_at desc);

-- サーバーはデータベースの持ち主として接続する。それ以外（Supabase の anon など）からは読み書きさせない
alter table gungi.players enable row level security;
alter table gungi.ratings enable row level security;
alter table gungi.rated_games enable row level security;
