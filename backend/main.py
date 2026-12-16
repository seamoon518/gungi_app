import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from api.router import router
from api.analysis import router as analysis_router

app = FastAPI(title="軍儀 API", version="0.1.0")

allowed_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:3000,http://localhost:3001,https://gungi-app.vercel.app",
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 棋譜の再生結果（1 手ごとの盤面）は数百 KB になるため圧縮して返す（盤面の JSON は 1/10 以下に縮む）。
# 対局中の応答（数 KB）は圧縮しない（20 KB 以上の応答だけが対象）
app.add_middleware(GZipMiddleware, minimum_size=20_000)

app.include_router(router)
app.include_router(analysis_router)

# オンライン対戦（/online/...）。ONLINE_ENABLED=0 で止められる（止めても今までの機能には影響しない）
if os.getenv("ONLINE_ENABLED", "1") != "0":
    from online.router import router as online_router
    app.include_router(online_router)


@app.on_event("startup")
def warmup_fast_engine():
    # 高速 AI エンジンのコンパイル（約 45 秒）をバックグラウンドで済ませる
    from logic.ai import fast
    fast.start_background_warmup()


@app.get("/")
def health():
    from logic.ai import fast
    return {"status": "ok", "fast_engine": fast.status()}
