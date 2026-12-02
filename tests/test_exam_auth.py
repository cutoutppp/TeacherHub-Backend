from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import exam_auth_router
from auth_router import create_access_token
from main import app

client = TestClient(app)
URL = "/api/exam/firebase-token"


def bearer(teaccode="901", is_admin=False, expired=False):
    user = {"userid": "1", "teaccode": teaccode, "name": "ครูทดสอบ", "is_admin": is_admin}
    tok = create_access_token({"sub": "1", "user": user},
                              timedelta(minutes=-5) if expired else timedelta(minutes=30))
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def fake_minter(monkeypatch):
    calls = []
    monkeypatch.setattr(exam_auth_router, "mint_custom_token",
                        lambda uid, claims: calls.append((uid, claims)) or "FAKE")
    monkeypatch.setenv("AUTH_MODE", "log")  # endpoint ต้องเข้มแม้ระบบอยู่โหมด log
    return calls


def test_no_token_401():
    assert client.post(URL).status_code == 401


def test_bad_token_401():
    assert client.post(URL, headers={"Authorization": "Bearer xxx"}).status_code == 401


def test_expired_token_401():
    assert client.post(URL, headers=bearer(expired=True)).status_code == 401


def test_plain_teacher_gets_empty_role(fake_minter):
    r = client.post(URL, headers=bearer("901"))
    assert r.status_code == 200
    assert r.json()["exam_role"] == ""
    assert fake_minter == [("t_901", {"teaccode": "901", "exam_role": ""})]


def test_admin_role():
    r = client.post(URL, headers=bearer("901", is_admin=True))
    assert r.json()["exam_role"] == "admin"


def test_center_role_from_env(monkeypatch):
    monkeypatch.setenv("EXAM_CENTER_TEACCODES", "777, 901")
    assert client.post(URL, headers=bearer("901")).json()["exam_role"] == "center"


def test_missing_signer_503(monkeypatch):
    def boom(uid, claims):
        raise RuntimeError("no creds")
    monkeypatch.setattr(exam_auth_router, "mint_custom_token", boom)
    assert client.post(URL, headers=bearer()).status_code == 503


# ---------- ลิงก์จุดสแกน ----------
def make_link(**kw):
    r = client.post("/api/exam/station-link", json={"station": "กองกลาง1", **kw}, headers=bearer("444", is_admin=True))
    assert r.status_code == 200
    return r.json()["key"]


def test_station_link_admin_only():
    r = client.post("/api/exam/station-link", json={"station": "x"}, headers=bearer("901"))
    assert r.status_code == 403
    assert client.post("/api/exam/station-link", json={"station": "x"}).status_code == 401


def test_station_token_gives_center(fake_minter):
    r = client.post("/api/exam/station-token", json={"key": make_link()})
    assert r.status_code == 200
    assert r.json()["exam_role"] == "center" and r.json()["teaccode"] == "ST:กองกลาง1"
    uid, claims = fake_minter[-1]
    assert uid.startswith("st_") and claims == {"teaccode": "ST:กองกลาง1", "exam_role": "center"}


def test_station_token_rejects_login_jwt():
    # JWT ล็อกอินครูปกติเอามาใช้แทน key ไม่ได้
    tok = bearer("444", is_admin=True)["Authorization"].split(" ")[1]
    assert client.post("/api/exam/station-token", json={"key": tok}).status_code == 401


def test_station_token_bad_key():
    assert client.post("/api/exam/station-token", json={"key": "x" * 40}).status_code == 401


def test_station_revoked_by_epoch(monkeypatch):
    key = make_link()
    monkeypatch.setenv("EXAM_STATION_EPOCH", "2")
    assert client.post("/api/exam/station-token", json={"key": key}).status_code == 401


def test_submit_link_has_no_center_role(fake_minter):
    r = client.post("/api/exam/station-link", json={"station": "ส่งข้อสอบ", "kind": "submit"}, headers=bearer("444", is_admin=True))
    assert r.status_code == 200 and r.json()["kind"] == "submit"
    t = client.post("/api/exam/station-token", json={"key": r.json()["key"]}).json()
    assert t["exam_role"] == "" and t["teaccode"] == "SUB:ส่งข้อสอบ" and t["kind"] == "submit"
    assert fake_minter[-1][1] == {"teaccode": "SUB:ส่งข้อสอบ", "exam_role": ""}


def test_bad_kind_rejected():
    r = client.post("/api/exam/station-link", json={"station": "x", "kind": "admin"}, headers=bearer("444", is_admin=True))
    assert r.status_code == 422
