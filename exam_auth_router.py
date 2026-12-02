"""ออก Firebase custom token ให้ครูที่ล็อกอิน TeacherHub แล้ว (SPEC_EXAM_R1 ข้อ 4)

ระบบติดตามซองข้อสอบเขียนลง Firestore project `tradesimschool` ซึ่งตรวจ JWT ของ TeacherHub เองไม่ได้
endpoint นี้จึงตรวจ `sgs_token` แล้วออก custom token ที่มี claims:
    teaccode  : รหัสครู
    exam_role : 'admin' | 'center' | ''   (ตรวจใน firestore.rules)

การตั้งค่าบน Cloud Run (ครูเป็นผู้ตั้ง — ไม่มีไฟล์ key):
    FIREBASE_PROJECT_ID        = tradesimschool
    FIREBASE_SIGNER_SA         = <service account ของ tradesimschool ที่ใช้เซ็น token>
    EXAM_CENTER_TEACCODES      = รหัสครูกองกลาง คั่นด้วยจุลภาค เช่น 440,242
  และให้ service account ที่รัน Cloud Run มีสิทธิ์ roles/iam.serviceAccountTokenCreator บน FIREBASE_SIGNER_SA
"""
import os
from typing import Callable

import jwt
from fastapi import APIRouter, HTTPException, Request, status

from auth_db import ADMIN_TEACCODES
from auth_router import ALGORITHM, SECRET_KEY

router = APIRouter(prefix="/api/exam", tags=["exam"])


def _center_codes() -> set[str]:
    raw = os.getenv("EXAM_CENTER_TEACCODES", "")
    return {c.strip() for c in raw.split(",") if c.strip()}


def exam_role_for(user: dict) -> str:
    code = str(user.get("teaccode", "")).strip()
    if user.get("is_admin") is True or code in ADMIN_TEACCODES:
        return "admin"
    if code in _center_codes():
        return "center"
    return ""


def _default_minter(uid: str, claims: dict) -> str:
    import firebase_admin
    from firebase_admin import auth as fb_auth

    try:
        app = firebase_admin.get_app("exam")
    except ValueError:
        options = {"projectId": os.getenv("FIREBASE_PROJECT_ID", "tradesimschool")}
        signer = os.getenv("FIREBASE_SIGNER_SA")
        if signer:
            options["serviceAccountId"] = signer
        app = firebase_admin.initialize_app(options=options, name="exam")
    token = fb_auth.create_custom_token(uid, claims, app=app)
    return token.decode() if isinstance(token, bytes) else token


# เปลี่ยนได้ในเทสต์
mint_custom_token: Callable[[str, dict], str] = _default_minter


def _user_from_bearer(request: Request) -> dict:
    """ตรวจ JWT แบบเข้มเสมอ ไม่ขึ้นกับ AUTH_MODE"""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = jwt.decode(header.split(" ", 1)[1].strip(), SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    user = payload.get("user") or {}
    if not str(user.get("teaccode", "")).strip():
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No teacher code")
    return user


@router.post("/firebase-token")
def firebase_token(request: Request):
    user = _user_from_bearer(request)
    code = str(user["teaccode"]).strip()
    role = exam_role_for(user)
    try:
        token = mint_custom_token(f"t_{code}", {"teaccode": code, "exam_role": role})
    except Exception:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Firebase signer not configured")
    return {"firebase_token": token, "teaccode": code, "exam_role": role, "name": user.get("name", "")}


# ---------------------------------------------------------------------------
# ลิงก์จุดสแกน (ไม่ต้องล็อกอิน) — SPEC: ครูอนุมัติ 2 ธ.ค. 2569
# แอดมินสร้างลิงก์ → ในลิงก์มี key (JWT เซ็นด้วย SECRET_KEY, มีวันหมดอายุ)
# เครื่องที่เปิดลิงก์แลก key เป็นสิทธิ์ 'center' ชื่อ ST:<ชื่อจุด>
# ยกเลิกทุกลิงก์ทันที: เปลี่ยน env EXAM_STATION_EPOCH เป็นค่าใหม่ (ลิงก์เก่าใช้ไม่ได้)
# ---------------------------------------------------------------------------
import hashlib
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

STATION_TYP = "exam_station"


def _epoch() -> str:
    return os.getenv("EXAM_STATION_EPOCH", "1")


# kind: 'center' = จุดสแกนกองกลาง (จ่าย/รับคืน/ตรวจสอบ/ครูรับ)
#       'submit' = ลิงก์ส่งข้อสอบเข้าตู้ (ไม่มีสิทธิ์กองกลาง — ทำได้แค่ ยังไม่ส่ง → ส่งแล้ว)
STATION_KINDS = {"center": ("ST:", "center"), "submit": ("SUB:", "")}


class StationLinkIn(BaseModel):
    station: str = Field(min_length=1, max_length=40)
    days: int = Field(default=30, ge=1, le=120)
    kind: str = Field(default="center", pattern="^(center|submit)$")


class StationTokenIn(BaseModel):
    key: str = Field(min_length=10, max_length=2000)


@router.post("/station-link")
def station_link(body: StationLinkIn, request: Request):
    user = _user_from_bearer(request)
    if exam_role_for(user) != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    station = body.station.strip()
    exp = datetime.now(timezone.utc) + timedelta(days=body.days)
    key = jwt.encode({"typ": STATION_TYP, "st": station, "k": body.kind, "ep": _epoch(), "by": str(user["teaccode"]),
                      "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)
    return {"key": key, "station": station, "kind": body.kind, "expires_at": exp.isoformat()}


@router.post("/station-token")
def station_token(body: StationTokenIn):
    try:
        p = jwt.decode(body.key, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Station link expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid station link")
    if p.get("typ") != STATION_TYP or not p.get("st"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid station link")
    if str(p.get("ep")) != _epoch():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Station link revoked")
    kind = p.get("k", "center")  # ลิงก์รุ่นแรกไม่มี k = จุดสแกนกองกลาง
    if kind not in STATION_KINDS:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid station link")
    prefix, role = STATION_KINDS[kind]
    code = prefix + p["st"]
    uid = prefix[:-1].lower() + "_" + hashlib.sha256(p["st"].encode()).hexdigest()[:20]
    try:
        token = mint_custom_token(uid, {"teaccode": code, "exam_role": role})
    except Exception:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Firebase signer not configured")
    return {"firebase_token": token, "teaccode": code, "exam_role": role, "name": p["st"], "kind": kind}
