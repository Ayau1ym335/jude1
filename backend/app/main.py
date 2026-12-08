import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers

from app.api.clinics import router as clinics_router
from app.api.geometry import router as geometry_router
from app.api.head_measurements import router_patients as head_meas_patients_router
from app.api.head_measurements import router_versions as head_meas_versions_router
from app.api.landmarks import router as landmarks_router
from app.api.landmarks import router_versions as landmarks_versions_router
from app.api.me import router as me_router
from app.api.patients import router as patient_router
from app.api.projects import router as project_router
from app.api.scans import router as scan_router
from app.api.trim_lines import router as trim_lines_router
from app.api.workflow import router as workflow_router

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Хостинг без отдельного фонового сервиса: worker — daemon-поток API.
    if get_settings().run_worker_in_process:
        from app.worker import main as worker_main

        threading.Thread(target=worker_main, name="jude-worker", daemon=True).start()
    yield


app = FastAPI(
    title="Jude API",
    description="Backend API для платформы проектирования jude",
    version="0.1.0",
    lifespan=lifespan,
)

# Разрешённые источники — из CORS_ORIGINS (через запятую), раздельно для
# staging и production (Q11). Любой localhost-порт — только при
# ENVIRONMENT=development (SEC-09).
_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
    allow_origin_regex=_settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(me_router)
app.include_router(clinics_router)
app.include_router(patient_router)
app.include_router(scan_router)
app.include_router(landmarks_router)
app.include_router(landmarks_versions_router)
app.include_router(project_router)
app.include_router(geometry_router)
app.include_router(trim_lines_router)
app.include_router(head_meas_versions_router)
app.include_router(head_meas_patients_router)
app.include_router(workflow_router)


@app.get("/health", tags=["health"])
def health_check() -> dict:
    return {"status": "ok"}
