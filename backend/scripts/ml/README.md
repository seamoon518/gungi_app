# 学習型評価（NNUE 型）・探索の実験用スクリプト

2026-12-04 の調査（リポジトリ直下の `AI_STRENGTH_PLAN.md`）で使ったもの。本番のエンジンには、
効果が確認できた 3 つ（QFIX: 静止探索の帥取り / INCHECK: 王手局面の受け / KINGORD: 帥の近くへ行く手を優先）だけを入れた。
学習型評価などは、実験用の差分（`fast_engine_experiments.patch`）として残している。
学習型評価は、53 万局面で学習した版が修正後のエンジンどうしの対局で +28（1 手 0.1 秒、474 局、95% 信頼区間 +4〜+52）。18 万局面では差がなかった。

| ファイル | 内容 |
|---|---|
| `gen_selfplay_data.py` | 自己対戦で学習データ（局面・読んだ評価値・指した手・勝敗）を作る |
| `train_nn_eval.py` | 学習型評価（入力 約 1.4 万 → 64 → 32 → 1）を学習する（PyTorch CPU 版が必要） |
| `nn_features.py` | 学習型評価の入力特徴（Numba 側の `nn_eval_stm` と同じ並び） |
| `analyze_mate_claims.py` | 「勝ち確定」の的中率を調べる（探索の読み落としの検出） |
| `train_order.py` | 学習した手の並べ替え（GUNGI_LORD、2026-12-05 に既定で有効）の重みを自己対戦データから作る。作った重みは `logic/ai/fast/tables.py` の `_DEFAULT_ORDW` |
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
