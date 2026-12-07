# 学習型評価（NNUE 型）・探索の実験用スクリプト

2026-12-04 の調査（リポジトリ直下の `AI_STRENGTH_PLAN.md`）で使ったもの。本番のエンジンには、
効果が確認できた 3 つ（QFIX: 静止探索の帥取り / INCHECK: 王手局面の受け / KINGORD: 帥の近くへ行く手を優先）だけを入れた。
学習型評価などは、実験用の差分（`fast_engine_experiments.patch`）として残している。
学習型評価は、53 万局面で学習した版が修正後のエンジンどうしの対局で +28（1 手 0.1 秒、474 局、95% 信頼区間 +4〜+52）。18 万局面では差がなかった。

| ファイル | 内容 |
|---|---|
| `gen_selfplay_data.py` | 自己対戦で学習データ（局面・読んだ評価値・指した手・勝敗）を作る |
| `train_nn_eval.py` | 学習型評価（入力 約 1.4 万＋利きの特徴 414 → 32 → 32 → 1）を学習する（PyTorch CPU 版が必要） |
| `nn_features.py` | 学習型評価の入力特徴（Numba 側の `nn_eval_stm` と同じ並び） |
| `analyze_mate_claims.py` | 「勝ち確定」の的中率を調べる（探索の読み落としの検出） |
| `train_order.py` | 学習した手の並べ替え（GUNGI_LORD、2026-12-05 に既定で有効）の重みを自己対戦データから作る。作った重みは `logic/ai/fast/tables.py` の `_DEFAULT_ORDW` |
| `nn_eval_att.patch` | 学習型評価をエンジンで使う差分（利きの特徴 ATT=1/2、帥の周りの広さ ATT_R=1〜3、マスの持ち主 ATT_OCC に対応。帥の周りの特徴 SW には未対応）。commit c8a04ac（0c59da3 とエンジンは同じ）にそのまま当たる。`GUNGI_NN=net.npz` のときだけ働き、付けなければ従来と同じ探索（同じ局面で同じノード数）になる |
| `fast_engine_experiments.patch` | 実験用のエンジン改造（学習型評価・候補手の並べ方・全幅探索・置換表の持ち越し・Lazy SMP・寄せの評価項目）。commit 205d944 のコードに対する差分 |

## 手順（backend/ で実行）

```bash
pip install -r requirements-dev.txt torch      # numba と PyTorch（CPU 版）

# 1. 自己対戦データ（4 コアなら 3〜4 本同時。1 本あたり 1 時間に約 2.5 万局面）
python -m scripts.ml.gen_selfplay_data data/sp1 2.5 0.08 1 > data/gen1.log &
python -m scripts.ml.gen_selfplay_data data/sp2 2.5 0.08 2 > data/gen2.log &

# 2. 「勝ち確定」の的中率（探索の健全性チェック）
python -m scripts.ml.analyze_mate_claims 'data/sp*_*.npz'

# 3. 学習（手作り評価＋補正。TARGET=sym で探索の手番側への偏りを打ち消す）
TARGET=sym NT=4 WD=0.1 python -m scripts.ml.train_nn_eval 'data/sp*_*.npz' data/net.npz 64 1.0 4 1

# 4. 対局で確認（実験用の差分を当てた作業ツリーで。GUNGI_* の環境変数は arena の大文字キーで渡せる）
python -m scripts.arena --a "tree=../wt/backend,diff=hard,time=0.1,QFIX=1,INCHECK=1,ORD=3,NN=$PWD/data/net.npz" \
    --b "tree=../wt/backend,diff=hard,time=0.1,QFIX=1,INCHECK=1,ORD=3" --games 400 --workers 4 --opening-plies 4 --out data/arena_nn.jsonl
```

実験用の差分は commit 205d944（修正前）のコードに対するもので、ノブ（環境変数）はすべて既定で無効:
`GUNGI_QFIX=1` / `GUNGI_INCHECK=1`（本体に反映済みの修正と同じもの）、`GUNGI_ORD`（1/2/3: 候補手の並べ方。3 が本体の KINGORD と同じ）、
`GUNGI_NN`（学習型評価のファイル）、`GUNGI_FULLW=1`（全幅＋LMR/LMP）、`GUNGI_KEEPTT=1`（置換表の持ち越し）、
`GUNGI_THREADS`（Lazy SMP のスレッド数）、`GUNGI_TROP` / `GUNGI_TRADE`（寄せの評価項目の重み）、
`GUNGI_DANGER=N` / `GUNGI_DANGERMM`（帥の周りに相手の手が N 本以上届く局面で候補手の上限を外す。偽の勝ち確定は減るが読みが浅くなる）、
`GUNGI_NULLTHREAT=1`（パスの結果で詰めろを検出。効果なし）。
当てるには `git worktree add ../wt 205d944 && cd ../wt && git apply <このファイル>`。

## 2026-12-05: 利きの特徴と「取り合いの局面を外す学習」（ATT / QUIET）

手作り評価が数えている「各マスへ動ける手の数（利き）」を学習型評価の入力に足し（ATT=1）、
指した手が「取る手」だった局面（駒の取り合いの途中。約 13%）を学習から外す（QUIET=1）と、従来の探索（2026-12-05 の既定）に対して
1 手 0.1 秒で大きく勝ち越した（詳しい数字はリポジトリ直下の `AI_TUNING_LOG.md`）。
取り合いの途中の局面は、探索の静止探索が取り合いを最後まで読むので、評価に覚えさせると同じ得を二重に数えてしまうのが原因と考えている。

さらに、利きの特徴で見る帥の周りを 5×5 に広げ（`ATT_R=2`）、そのマスが「空き/手番側の駒/相手の駒」のどれかも区別する（`ATT_OCC=1`）と、
学習に使っていない局面での誤差が 11% 減った（3×3 のときの 0.00189 → 0.00168）。書き出した `.npz` に `att_r` / `att_occ` が入り、エンジン側はそれを読んで合わせる。

```bash
# 学習（約 70 万局面、H=32、4 周。2 コアで 15 分ほど）
ATT_R=2 ATT_OCC=1 TARGET=sym WD=0.1 python -m scripts.ml.train_nn_eval 'data/sp*_*.npz' data/net.npz 32 1.0 4 1

# エンジンに組み込んだ作業ツリーで対局（GUNGI_NN を渡した側だけが学習型評価を使う）
git worktree add ../wt HEAD && (cd ../wt && git apply backend/scripts/ml/nn_eval_att.patch)
python -m scripts.arena --a "tree=../wt/backend,diff=hard,time=0.1,NN=$PWD/data/net.npz" \
    --b "tree=../wt/backend,diff=hard,time=0.1" --games 300 --workers 3 --out data/arena_nn.jsonl
```

## 2026-12-07: 本番（hard）の学習型評価と、自己対戦での学び直し

ver 13 から、hard は学習型評価（手作り評価＋補正、`logic/ai/weights/nn_hard.npz`、入力→32→32→1）を使う。
easy・normal は今までどおり手作り評価だけ。環境変数 `GUNGI_NN=0` で学習型評価を止められる。

重みは「学習型評価を入れたエンジンで自己対戦してデータを作り、学び直す」を繰り返して作った（第 1 世代は手作り評価のエンジンのデータ）。
世代が進むごとに、学習に使っていない対局（その世代のエンジンの自己対戦）での誤差が下がり、対局でも勝ち越した（数字は `AI_TUNING_LOG.md`）。

| 世代 | 学習データ | 1 つ前の世代との対局 |
|---|---|---|
| 第 2 世代 | 第 1 世代のエンジンの自己対戦を足して約 96 万局面 | 1 手 0.1 秒 +29、1 秒 +80 |
| 第 3 世代 | 第 2 世代のエンジンの自己対戦を足す | 1 手 0.1 秒 +19、1 秒 +49 |
| 第 4 世代 | 第 3 世代のエンジン（CHKX あり）の自己対戦と対局テストの局面を足して 163 万局面 | 1 手 0.1 秒 +101（400 局）、1 秒 +90（150 局） |
| 第 5 世代 | 第 4 世代のエンジンの自己対戦と対局テストの局面を足して 192 万局面 | 1 手 0.1 秒 +38（400 局） |
| 第 6 世代（ver 13 の `nn_hard.npz`） | 第 5 世代のエンジンの自己対戦と対局テストの局面を足して 227 万局面 | 1 手 0.1 秒 +43（400 局）、本番のコードで 1 秒 +47（150 局） |

```bash
# 1. データ作り（学習型評価を入れたエンジンで。深さ 5 まで・1 手 1 秒まで。4 コアなら 3〜4 本同時）
GUNGI_NN=$PWD/logic/ai/weights/nn_hard.npz GUNGI_CHKX=2 python -m scripts.ml.gen_selfplay_data data/v21a 10 1.0 130 5 > data/gen_v21a.log &

# 2. 学習（ver 13 の重みと同じ設定。学習に使わない対局のファイルを 1 つ以上残して、誤差を比べる）
ATT=1 ATT_R=2 ATT_OCC=1 QUIET=1 TARGET=sym WD=0.1 LR=3e-4 python -m scripts.ml.train_nn_eval 'data/*_[0-9][0-9][0-9].npz' data/net.npz 32 1.0 5 1

# 3. 対局で確かめる（GUNGI_* の環境変数は arena の大文字キーで渡せる）
python -m scripts.arena --a "tree=.,diff=hard,time=0.1,NN=$PWD/data/net.npz" --b "tree=.,diff=hard,time=0.1" \
    --games 400 --workers 3 --opening-plies 4 --out data/arena_net.jsonl
```

学習には `QUIET=1`（取る手を指した局面を外す）と `TARGET=sym`（手番側と次の手番側の評価値の平均を教師にする）が欠かせない。
データが増えたら学習率を下げて読む回数を増やす（約 160 万〜190 万局面で 3e-4×5 回、227 万局面で 3e-4×8 回が最良）。網を小さくする（隠れ層 16）と対局で負け、大きくしても（64）誤差は変わらなかった。
