"""数据校验规则引擎 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
健康检查：GET /api/health
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pathlib import Path

from app.dispatch_feature import router as feature_router
from app.intake import router as intake_router
from app.config import settings
from app.routers import ROUTERS
from app.routers.quarantine_review import router as quarantine_review_router
from app.store import store

app = FastAPI(title="数据校验规则引擎", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/health")
def health() -> dict[str, object]:
    """健康检查：确认服务已经监听、示例数据已经就绪。"""
    return {"ok": True, "app": settings.app_name, "modules": len(store.module_names())}


@app.get("/api/overview")
def overview() -> dict[str, object]:
    """运营概览：把各业务模块的待处理量汇总成看板卡片。"""
    return store.overview()


_STATIC_REVIEW_PAGE = Path(__file__).resolve().parent / "static" / "quarantine-review.html"


@app.get("/review", include_in_schema=False)
def quarantine_review_view_page() -> FileResponse:
    """隔离复查待审视图的单页界面（同源调用 /api/quarantine-review）。"""
    return FileResponse(_STATIC_REVIEW_PAGE, media_type="text/html; charset=utf-8")


# 资源路由含 /api/{module}，必须放在 health / overview 之后注册，
# 否则固定路径会被动态路径抢先匹配。
app.include_router(feature_router)
app.include_router(intake_router)
# 隔离复查待审视图是固定前缀，需先于 /api/{module} 资源路由注册。
app.include_router(quarantine_review_router)
for module in ROUTERS:
    app.include_router(module.router)
