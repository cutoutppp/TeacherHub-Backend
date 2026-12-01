from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from auth_router import router as auth_router
from teacher_tasks import router as dashboard_router
from admin_router import router as admin_router

app = FastAPI(title="TeacherHub Central Portal")

import os

# Allow CORS for frontend
raw_origins = os.getenv("ALLOWED_ORIGINS", "")
if raw_origins.strip():
    allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
else:
    allowed_origins = [
        "https://cutoutppp.github.io",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:5173",
        "*"
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1000)

from sgs_module.sgs_router import router as sgs_router
from moresor_router import router as moresor_router
from t2g_analyzer_router import router as t2g_analyzer_router

from fastapi import Depends
from security import get_current_user, require_admin

# Unprotected routes (auth and root)
app.include_router(auth_router)
from exam_auth_router import router as exam_auth_router
app.include_router(exam_auth_router)  # ตรวจ JWT เองแบบเข้ม ไม่ขึ้นกับ AUTH_MODE

# User routes (protected by get_current_user, log-only in Phase 1)
app.include_router(dashboard_router, dependencies=[Depends(get_current_user)])
app.include_router(moresor_router, dependencies=[Depends(get_current_user)])
app.include_router(sgs_router, dependencies=[Depends(get_current_user)])

# Admin routes (protected by require_admin, log-only in Phase 1)
app.include_router(admin_router, dependencies=[Depends(require_admin)])
app.include_router(t2g_analyzer_router, dependencies=[Depends(require_admin)])

@app.get("/")
def read_root():
    return {"status": "TeacherHub Backend is running"}
