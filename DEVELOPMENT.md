# 開発進捗サマリー

**最終更新**: 2026-05-18（セッション3終了時点）

---

## 📌 プロジェクト概要

**アプリ名**: gungi_app  
**説明**: HUNTER×HUNTERに登場する思考型ボードゲーム「軍儀」のWebアプリ  
**デプロイ**:
- フロントエンド: https://gungi-app.vercel.app（Vercel）
- バックエンド: https://gungiapp-production.up.railway.app（Railway）

### テックスタック
| 層 | 技術 |
|---|---|
| フロントエンド | Next.js (App Router), TypeScript, TailwindCSS |
| バックエンド | Python 3.10, FastAPI, Pydantic v2 |
| デプロイ | Vercel（FE）, Railway（BE）|

### 起動方法
```bash
# バックエンド（ポート8002 ※8000/8001は他アプリが使用中）
cd backend && uvicorn main:app --reload --port 8002

# フロントエンド
cd frontend && npm run dev
# → http://localhost:3000
```

---

## ✅ 実装済み機能（全体）

### ゲームルール
| ルール | 状態 |
|--------|------|
| 駒の移動（全14種類） | ✅ |
| ツケ（スタック）・段数制限 | ✅ |
| 取る（捕獲・スタック処理） | ✅ |
| 飛び越し（砲・筒・弓） | ✅ |
| 手駒配置（新・あらた） | ✅ |
| 師ツケ制限（入門/初級:なし, 中級/上級:あり） | ✅ |
| 初期配置フェーズ（中級/上級）| ✅ |
| 千日手 | ✅ |
| 謀（ぼう）の寝返り | ✅ |
| 勝利・投了判定 | ✅ |

### レベル別ルール
| レベル | 初期配置 | 特殊駒 | ツケ段数 | 師ツケ |
|--------|---------|--------|---------|--------|
| 入門編 | 確定 | なし | 2段 | なし |
| 初級編 | 確定 | 弓のみ | 2段 | なし |
| 中級編 | 自由 | あり | 2段 | あり |
| 上級編 | 自由 | あり | 3段 | あり |

### フロントエンド
- ✅ タイトル → モード選択 → 難易度選択 → ルール選択 → ゲーム画面
- ✅ PvP / AI対戦モード
- ✅ レスポンシブUI（スマホ対応：セルサイズ可変）
- ✅ 駒の向き表示（白駒180°回転）
- ✅ 最終手ハイライト（水色）
- ✅ タイトルに戻るボタン（全画面・確認モーダル）
- ✅ 両プレイヤーパネル（白:左/回転, 黒:右）
- ✅ 謀る選択モーダル（3択: 取る/ツケる/謀る）
- ✅ 棋譜（終わった対局の振り返り・共有）: 下の「棋譜」を参照

### AI
- ✅ Alpha-beta探索（反復深化）
- ✅ 置換表（Transposition Table）
- ✅ 静止探索（Quiescence Search）
- ✅ Killer Heuristic + MVV-LVA
- ✅ 評価関数: 駒得 + 位置 + 帅安全度 + スタック価値
- ✅ 全12パターン（4レベル × 3難易度）動作確認済み
- ✅ 高速探索エンジン（Numba、`backend/logic/ai/fast/`）: Python 版と同じ探索・評価を約80倍の速さで実行
  - 起動時にバックグラウンドで準備（コンパイルは別プロセス、キャッシュがあれば約1秒）。準備完了までは Python 版で応答
  - `GUNGI_FAST_ENGINE=0` で無効化（Python 版のみで動作）
  - Railway ではビルド時に `fast.warmup()` でキャッシュを作成（`railway.toml`）。メモリは約200MB

---

## 🚀 残タスク（次セッション向け）

### 1. フロントエンド改修（詳細: `HANDOFF_FRONTEND.md`）
- UI/UX改善（アニメーション、ゲーム終了演出など）
- モバイルUI継続改善
- アクセシビリティ

### 2. AI強化① 評価関数チューニング（詳細: `HANDOFF_AI_EVAL.md`）
- Phase D: 評価関数パラメータ調整
- Phase F: 人間対局による棋力検証
- 評価項目の追加（機動力・駒の連携・脅威評価）

### 3. AI強化② 機械学習アプローチ（詳細: `HANDOFF_AI_ML.md`）
- AlphaZero型（自己対戦 + NN）の設計
- 長期プロジェクト（GPU費・実装コスト考慮）

---

## 📂 ディレクトリ構造（現在）

```
gungi_app/
├── backend/
│   ├── main.py                    # FastAPI アプリ
│   ├── Procfile                   # Railway起動コマンド
│   ├── railway.toml               # Railway設定
│   ├── requirements.txt
│   ├── test_ai.py                 # AI動作確認スクリプト
│   ├── api/
│   │   ├── router.py              # エンドポイント（11個）
│   │   └── schemas.py             # Pydanticスキーマ
│   ├── models/
│   │   ├── game_state.py          # GameState, GameRules
│   │   └── piece.py               # PieceType enum, Piece
│   └── logic/
│       ├── game_engine.py         # コアロジック（移動・配置・寝返り）
│       ├── movement.py            # 合法手生成（ルール別パラメータ対応）
│       ├── piece_moves.py         # 駒別移動パターン定義
│       ├── arata.py               # 手駒配置ロジック
│       ├── rules.py               # apply_capture/tsuke/plain_move
│       ├── setup.py               # 初期配置フェーズ
│       └── ai/
│           ├── engine.py          # AI入口（難易度・レベル別パラメータ）
│           ├── evaluate.py        # 評価関数（Phase C）
│           └── search.py          # Alpha-beta + TT + Quiescence
│
├── frontend/
│   ├── app/
│   │   └── page.tsx               # メインページ（全画面・ゲームロジック）
│   ├── components/
│   │   ├── Board.tsx              # 9×9ボード
│   │   ├── Cell.tsx               # セル（レスポンシブサイズ）
│   │   └── GameInfo.tsx           # 手駒・ボタンパネル
│   ├── lib/
│   │   └── api.ts                 # APIクライアント
│   └── types/
│       └── game.ts                # TypeScript型定義
│
├── DEVELOPMENT.md                 # このファイル
├── HANDOFF_FRONTEND.md            # フロントエンドセッション引継ぎ
├── HANDOFF_AI_EVAL.md             # AI評価関数セッション引継ぎ
├── HANDOFF_AI_ML.md               # AI機械学習セッション引継ぎ
├── gungi_rule.md                  # ゲームルール仕様書
└── .gitignore
```

---

## ⚠️ 重要な実装上の注意点

1. **帅（スイ）の上に他の駒は積めない**（絶対ルール）
2. **捕獲した駒はゲームから除外**（手駒に入らない。将棋と異なる）
3. **謀の寝返り**: tsuke_enemy後のスタックで、手駒と同種の敵駒を置き換える
4. **ポート**: ローカルはバックエンド8002（8000/8001は他アプリが使用）
5. **Railway Root Directory**: `backend` に設定必須（プッシュ後にリセットされることあり）
6. **対局データはバックエンドのメモリ上のみ**: 再起動すると消える。保持数は最大 500 局（古い順に削除）
7. **同じ対局への更新リクエストは 1 つずつ処理**（`api/router.py` の対局ごとのロック）
8. **AI同士対戦は 300 手で引き分け**（`MAX_PLIES_AI_VS_AI`。終局理由は `end_reason` で返す）
9. **再読み込み・アプリ切替後の復帰**: フロントは対局IDを localStorage（`gungi:lastGameId`）に保存し、起動時に `/state` で復帰する
10. **棋譜はブラウザに保存**（サーバーには残らない）: 下の「棋譜」を参照

---

## 📜 棋譜（終わった対局の振り返り・共有）

- **記録**: バックエンドは指した手を `GameState.kifu` に 1 手ずつ記録する（`logic/game_engine.py` の各 `apply_*`）。待ったをすると棋譜も一緒に戻る。チュートリアル（指定局面から開始）は棋譜を出さない
- **形式**: 対局全体を英数字と `.` だけの 1 本の文字列で表す（`logic/kifu.py` の先頭に仕様）。例 `G1.n.ph.bs.m6050m2030...`
  - 保存済みの棋譜・共有リンクで使われ続けるため、形式を変えるときは版（`G1`）を上げて古い版も読めるようにする
- **API**: 対局の状態の応答には毎回 `kifu`（ここまでの棋譜の文字列と対局情報。チュートリアルは null）が付く。`GET /game/{id}/kifu` でも同じものを返す / `POST /game/replay`（棋譜を指し直して 1 手ごとの局面を返す。`logic/replay.py`）
  - 再生結果は数百 KB になるため、`main.py` で gzip 圧縮して返す（300 手でも十数 KB）
- **保存**: フロントは応答に付いた棋譜を 1 手ごとに localStorage（`gungi:kifu`、最新 50 局）へ上書き保存する（`frontend/lib/kifu.ts` の `keepGameKifu`）。
  終局した対局は 1 手でもあれば、途中の対局は 10 手（`MIN_UNFINISHED_MOVES`）からで、一覧には「途中まで」と出る。
  - **お気に入り**（`SavedKifu.favorite`）: 終局パネル・一覧・再生画面の「☆ お気に入りに追加」で付け外しする。お気に入りは 50 局の上限に数えず、自分で削除するまで消えない
    （上限で消すのはお気に入り以外の古いものから: `trimSaved`。ブラウザの保存容量を超えたときも、お気に入り以外の古いものから消して入れ直す）
  - 一覧は「すべて / ★ お気に入り」で絞り込める。保存し直しても（1 手ごとの上書き・共有リンクからの保存）お気に入りは引き継ぐ
  終局時に別途取りに行く方式だと、観戦の途中で閉じた対局・サーバーの再起動で消えた対局・終局の瞬間の通信失敗で何も残らないため
- **画面**: タイトルの「棋譜を見る」→ 一覧（`components/KifuList.tsx`）→ 再生（`components/KifuViewer.tsx`）。終局パネルの「棋譜で振り返る・共有する」からも開ける
  - 再生: 1 手ずつ・自動再生（速さ 3 段階）・スライダー・手順一覧・盤の反転・凝・マスのタップで重なり確認・PC は ← → / Home / End / スペース
- **共有**: URL の `?k=<共有用の短い形>` で開くと誰でも再生できる。開いた側は「この棋譜を保存」で自分の一覧に入れられる
  - 共有用の短い形は `logic/kifu.py` の `pack` / `unpack`（指し手をビット列にして英数字と `-` `_` で表す。ふつうの形の半分ほどの長さ）。再生 API の応答の `share` に入る
  - 英数字と `-` `_` だけで `#` も `.` も使わないのは、LINE などのアプリに貼ると `#` 以降が落ちたり、リンクが途中で切れたりするため
  - 以前の `#kifu=<棋譜>` のリンクも開ける（`parse` はどちらの形も読める）
- **注意**: ルールの判定を変えると、古い棋譜が同じ手順で再生できなくなることがある（再生できない手があると「N 手目を再生できません」と表示する）

### AI同士の思考時間（じっくり・とことん）
- AI同士の設定画面で「標準（×1）/ じっくり（×3）/ とことん（×6）」を選べる（`think_factor`。AI同士以外は常に 1）
  - 難易度ごとの思考時間（`_DIFFICULTY_PARAMS` の `time_limit`）に掛ける。ゴン・メルエムは読む深さの上限があるので、長くして強くなるのは主にコムギ
  - 棋譜の見出しに `t3` / `t6` として残り、一覧・再生画面に「じっくり」などと表示される
- サーバーへの負荷対策（`logic/ai/engine.py`）
  - 長い探索は同時に 1 局だけ（`_LONG_THINK_SEM`）。高速エンジンの同時探索は `GUNGI_FAST_POOL`（既定 2）局までなので、残りの枠を通常の対局用に空けておく。2 局目の長い探索は 1 局目が終わるまで待つ
  - 高速エンジンの準備中（デプロイ直後の約 1 分）は標準の時間で指す（Python 版の探索はほかのリクエストを止めてしまうため）
- 対局はサーバーが進めるので、観戦画面を閉じても止まらない（下の「AI同士はサーバーが進める」）。観戦中は Screen Wake Lock で画面のスリープを止める（対応ブラウザのみ）
- 表示用の秒数（`frontend/lib/characters.ts` の `THINK_SECONDS`）は `time_limit` と合わせておく

### AI同士はサーバーが進める（画面を閉じても・スリープしても止まらない）
- `POST /game/{id}/autoplay` で、サーバーが対局ごとのスレッドで終局まで「AI に 1 手指させる → 少し待つ」を繰り返す（`api/autoplay.py`）。すでに進めていれば今の状態を返すだけなので、画面を開くたびに呼んでよい
- 画面は `GET /game/{id}/wait?since=<棋譜の手数>` で次の手を待って映すだけ（最大 20 秒で今の状態が返る）。アプリに戻ったときは待ち直してすぐ最新にする
  - 探索中は対局のロックを持ったままなので、観戦側はロックを取らず、指した直後に置いた状態（`Runner.latest`）を読む
- 「← ホーム」で観戦をやめたら `POST /game/{id}/autoplay/stop` で止める。画面を閉じただけなら止めない（開き直すと続きから観戦でき、棋譜もその時点まで保存される）
- 同時に進める対局は `MAX_RUNNERS`（8）局まで。超えたら 503「混み合っています」。1 手ごとの間隔は `MOVE_INTERVAL`（対局 0.6 秒・初期配置 0.3 秒）
- サーバーで進めている対局に `POST /ai-move`（古い版の画面）が来たら 409 で断る（二重に指さない）
- E2E は `tests/helpers.ts` の `test` を使うと、テスト中に始まった AI同士の対局をテスト後に止める（止めないと後のテストが上限に当たる）

### 形勢解析（再生画面の「AIで形勢を解析する」）
- 将棋の解析ソフトと同じ方式: どの局面も同じ条件（上級AI・1 局面 `ANALYSIS_TIME` 秒・ランダムなし）で読み、手番側から見た評価値を黒から見た値に直して勝率に換算する（`logic/analysis.py`）
  - 勝率 = 1 / (1 + exp(-v / `WIN_SCALE`))（v = 黒から見た評価値）。`WIN_SCALE`（175 点）は AI同士の対局 60 局（序盤だけ散らし、あとは解析と同じ条件で指す）で
    「その評価値の局面から実際に黒が勝った割合」に合わせた（+300 点で 85%、+600 点で 97%）。つまり「上級AI同士で続きを指したら」の勝率
  - 手番の補正はしない: AI 自身の最善手を指し続けた対局では、続く 2 局面の評価値の和は中央値 21 点で、手番による偏りはほとんどない。
    手ごとにグラフが上下するのは、指した手が AI の最善手より悪かった分（形勢の本当の変化）
  - 悪手・疑問手: 指した手が AI のすすめる手と違い、指した側の勝率が `BAD_DROP`（30%）/ `DUBIOUS_DROP`（15%）以上下がった手。評価値ではなく勝率の下がり幅で決める（大差の局面で評価値が少し動いても勝敗には響かないため）
    - 最善手を指しても読みの揺れで勝率が下がって見えることがある（95% は 15% 未満、99% は 32% 未満）ので、それを超える幅にした
  - 帥を取り切る手順まで読めた局面は、その側の勝率を 100% にする
- API（`api/analysis.py`）: `POST /analysis {kifu}` で始め、`GET /analysis/{id}?since=n` で増えた結果を受け取る（最大 20 秒待つ。結果は再生の局面と同じ番号）
  - 解析は 1 局 1 スレッド。読むのは同時に 1 局面だけ（`_SEARCH_SEM`）なので、ほかの人の対局の AI を長く待たせない。同時に解析する棋譜は `MAX_JOBS` 局まで（超えたら 503）
  - 画面を閉じて `POLL_GRACE` 秒問い合わせがなければやめる。解析し終えた結果は棋譜ごとに `MAX_DONE` 局ぶん覚えておき、同じ棋譜はすぐ返す
  - 高速エンジンの準備中（デプロイ直後の約 1 分）は 503「AIの準備中」
- 画面（`components/KifuViewer.tsx`・`WinRateGraph.tsx`）: 黒の勝率のグラフ（タップ・ドラッグでその局面へ）・いまの局面の勝率・この局面に来た手の判定・AI のすすめる手（盤に緑で表示）・手順一覧の勝率と悪手の印
  - 解析し終えた結果は保存済みの棋譜に付けて localStorage に残す（`SavedKifu.analysis`。局面ごとの値を文字列に縮めた形で 1 局数 KB。`frontend/lib/analysis.ts`）。読みの条件を変えたら `VERSION`（フロントは `ANALYSIS_VERSION`）を上げ、古い結果を使わないようにする

---

## 🧪 テスト

### バックエンド（pytest）
```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest -m "not slow"   # ルール・API・AI探索の速いテスト（約10秒）
python -m pytest                 # 全ルール×全難易度で AI 同士を指させるテストを含む（数分）
```

### AI同士の通し対局シミュレーション（強さ・思考時間の確認）
```bash
cd backend
python -m tests.sim_ai_vs_ai --out /tmp/sim.jsonl --workers 3 --max-plies 150 \
  --match nyumon:easy:easy:2 --match chukyuu:hard:easy:1
```

### AI の強さ比較（arena: エンジン同士の自動対局・Elo 算出）
```bash
cd backend
# 現在のコード(hard) vs 別ツリー(例: main の worktree)の hard、各ルール・先後入替で 120 局
python -m scripts.arena --a diff=hard,time=0.5 --b tree=/path/to/other/backend,diff=hard,time=0.5 \
  --games 120 --workers 3 --seed 1 --out /tmp/arena.jsonl
```
- 指定できる項目: `tree, diff, time, depth, noise, weights, moves`（候補手数）
- 結果は勝敗・引分・Elo と 95% 信頼区間。結果は `AI_TUNING_LOG.md` に記録

### 評価関数の自動調整（Texel 法、高速エンジン使用）
```bash
cd backend
python -m scripts.tune_fast gen --games 600 --out /tmp/pos.npz
python -m scripts.tune_fast tune --positions /tmp/pos.npz --base tier2 --out /tmp/tier3.yaml
```
- 採用は必ず arena で判断する（2026-10 の試行では不採用）

### E2E（Playwright・PC/スマホ）
```bash
cd e2e
npm install
npx playwright install chromium   # 初回のみ
npm test          # backend(:8002)・frontend(:3000) を自動起動し、PC 2 サイズ・スマホ 4 サイズで実行
npm run test:pc   # PC（1366×768 / 1920×1080）のみ
npm run test:sp   # スマホ（320 / 375 / 390 / 412px 幅、タッチ操作）のみ
E2E_BASE_URL=https://gungi-app.vercel.app npm test   # デプロイ済み環境に対して実行
```
- 機能テストは PC 1366px とスマホ 390px、レイアウト（`@layout`）は全サイズで実行する
- `screenshots/` に各画面サイズのスクリーンショットが保存される（git 管理外）
