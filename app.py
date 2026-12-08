import os, base64, json, secrets, hashlib, hmac, mimetypes
from io import BytesIO
from datetime import datetime, timezone
from typing import Optional

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from PIL import Image
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))
APP_DIR = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="Soju Facing AI")
SESSION_COOKIE = "soju_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7

def database_url():
    url = os.getenv("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url

def db():
    url = database_url()
    if not url:
        raise HTTPException(503, "Render 환경변수 DATABASE_URL이 설정되지 않았습니다. PostgreSQL 데이터베이스를 연결해 주세요.")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=10)

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    return base64.urlsafe_b64encode(salt).decode().rstrip("=") + "$" + base64.urlsafe_b64encode(digest).decode().rstrip("=")

def verify_password(password: str, stored: str) -> bool:
    try:
        salt_s, digest_s = stored.split("$", 1)
        salt = base64.urlsafe_b64decode(salt_s + "=" * (-len(salt_s) % 4))
        expected = base64.urlsafe_b64decode(digest_s + "=" * (-len(digest_s) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False

def serializer():
    secret = os.getenv("SESSION_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "SESSION_SECRET 환경변수에 32자 이상의 임의 문자열을 설정해야 합니다.")
    return URLSafeTimedSerializer(secret, salt="soju-facing-session-v1")

def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY,
                username VARCHAR(64) UNIQUE NOT NULL,
                display_name VARCHAR(100) NOT NULL,
                password_hash TEXT NOT NULL,
                role VARCHAR(16) NOT NULL DEFAULT 'user',
                status VARCHAR(16) NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                approved_at TIMESTAMPTZ
            )
        """)
        # 기존 단일 로그인 계정을 최초 관리자 계정으로 등록합니다.
        admin_user = os.getenv("APP_USERNAME", "").strip()
        admin_pass = os.getenv("APP_PASSWORD", "")
        if admin_user and admin_pass:
            row = conn.execute("SELECT id, role FROM users WHERE username=%s", (admin_user,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO users(username, display_name, password_hash, role, status, approved_at) VALUES (%s,%s,%s,'admin','approved',NOW())",
                    (admin_user, "관리자", hash_password(admin_pass))
                )
            elif row["role"] != "admin":
                conn.execute("UPDATE users SET role='admin', status='approved', approved_at=COALESCE(approved_at,NOW()) WHERE username=%s", (admin_user,))
        conn.commit()

@app.on_event("startup")
def startup():
    if database_url():
        init_db()

app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")

@app.get("/")
def home():
    return FileResponse(os.path.join(APP_DIR, "static", "index.html"))

class RegisterBody(BaseModel):
    username: str = Field(min_length=4, max_length=32, pattern=r"^[a-zA-Z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=10, max_length=128)

class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

class UserStatusBody(BaseModel):
    status: str = Field(pattern=r"^(approved|rejected|pending)$")


def current_user(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "로그인이 필요합니다.")
    try:
        data = serializer().loads(token, max_age=SESSION_MAX_AGE)
    except SignatureExpired:
        raise HTTPException(401, "로그인 시간이 만료되었습니다. 다시 로그인해 주세요.")
    except (BadSignature, Exception):
        raise HTTPException(401, "로그인 정보가 유효하지 않습니다.")
    with db() as conn:
        user = conn.execute("SELECT id, username, display_name, role, status FROM users WHERE id=%s", (data.get("uid"),)).fetchone()
    if not user or user["status"] != "approved":
        raise HTTPException(403, "계정 승인이 필요하거나 이용이 중지된 계정입니다.")
    return user

def admin_user(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "관리자 권한이 필요합니다.")
    return user

@app.post("/api/auth/register")
def register(body: RegisterBody):
    username = body.username.strip()
    if len(body.password) < 10:
        raise HTTPException(400, "비밀번호는 10자 이상으로 설정해 주세요.")
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO users(username,display_name,password_hash,role,status) VALUES (%s,%s,%s,'user','pending')",
                (username, body.display_name.strip(), hash_password(body.password))
            )
            conn.commit()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "이미 사용 중인 아이디입니다.")
    return {"ok": True, "message": "회원가입이 완료되었습니다. 관리자 승인 후 로그인할 수 있습니다."}

@app.post("/api/auth/login")
def login(body: LoginBody):
    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=%s", (body.username.strip(),)).fetchone()
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(401, "아이디 또는 비밀번호가 올바르지 않습니다.")
    if user["status"] == "pending":
        raise HTTPException(403, "관리자 승인 대기 중입니다. 승인 후 로그인할 수 있습니다.")
    if user["status"] != "approved":
        raise HTTPException(403, "현재 로그인할 수 없는 계정입니다. 관리자에게 문의해 주세요.")
    token = serializer().dumps({"uid": user["id"], "iat": int(datetime.now(timezone.utc).timestamp())})
    response = JSONResponse({"ok": True, "user": {"username": user["username"], "display_name": user["display_name"], "role": user["role"]}})
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE, httponly=True, secure=True, samesite="lax", path="/")
    return response

@app.post("/api/auth/logout")
def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response

@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return {"user": {"username": user["username"], "display_name": user["display_name"], "role": user["role"]}}

@app.get("/api/admin/users")
def list_users(admin=Depends(admin_user)):
    with db() as conn:
        rows = conn.execute("SELECT id, username, display_name, role, status, created_at FROM users ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC").fetchall()
    return {"users": [{**r, "created_at": r["created_at"].isoformat()} for r in rows]}

@app.patch("/api/admin/users/{user_id}")
def update_user(user_id: int, body: UserStatusBody, admin=Depends(admin_user)):
    if user_id == admin["id"]:
        raise HTTPException(400, "현재 로그인한 관리자 계정은 변경할 수 없습니다.")
    with db() as conn:
        row = conn.execute("SELECT id, role FROM users WHERE id=%s", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "사용자를 찾을 수 없습니다.")
        if row["role"] == "admin":
            raise HTTPException(400, "다른 관리자 계정은 이 화면에서 변경할 수 없습니다.")
        conn.execute("UPDATE users SET status=%s, approved_at=CASE WHEN %s='approved' THEN NOW() ELSE approved_at END WHERE id=%s", (body.status, body.status, user_id))
        conn.commit()
    return {"ok": True}

@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: int, admin=Depends(admin_user)):
    if user_id == admin["id"]:
        raise HTTPException(400, "현재 로그인한 관리자 계정은 삭제할 수 없습니다.")
    with db() as conn:
        row = conn.execute("SELECT role FROM users WHERE id=%s", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "사용자를 찾을 수 없습니다.")
        if row["role"] == "admin":
            raise HTTPException(400, "관리자 계정은 삭제할 수 없습니다.")
        conn.execute("DELETE FROM users WHERE id=%s", (user_id,))
        conn.commit()
    return {"ok": True}

@app.get("/api/status")
def status(user=Depends(current_user)):
    return {"configured": bool(os.getenv("OPENAI_API_KEY")), "model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), "user": user["display_name"], "is_admin": user["role"] == "admin"}

SCHEMA = {
    "type": "object",
    "properties": {
        "detections": {"type": "array", "items": {"type": "object", "properties": {
            "brand": {"type": "string", "enum": ["참이슬 후레쉬", "참이슬 오리지널", "진로", "처음처럼", "새로", "기타 / 미분류"]},
            "product_detail": {"type": "string"}, "bbox": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
            "confidence": {"type": "number"}, "uncertain": {"type": "boolean"}
        }, "required": ["brand", "product_detail", "bbox", "confidence", "uncertain"], "additionalProperties": False}},
        "photo_notes": {"type": "string"}, "needs_review": {"type": "boolean"}
    }, "required": ["detections", "photo_notes", "needs_review"], "additionalProperties": False
}

@app.post("/api/analyze")
async def analyze(image: UploadFile = File(...), user=Depends(current_user)):
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(503, "서버에 OPENAI_API_KEY가 설정되지 않았습니다.")
    raw = await image.read()
    if len(raw) > 18 * 1024 * 1024:
        raise HTTPException(413, "이미지 파일은 18MB 이하로 올려주세요.")
    try:
        im = Image.open(BytesIO(raw)).convert("RGB")
        im.thumbnail((2000, 2000))
        buf = BytesIO(); im.save(buf, format="JPEG", quality=88, optimize=True)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        raise HTTPException(400, "지원하는 이미지 파일이 아닙니다.")
    prompt = """
당신은 한국 주류 매장의 소주 진열 페이싱을 분석하는 시각 검사자입니다.
이 사진 한 장만 분석하세요. ZIP 안의 다른 사진과 합산하지 마세요.
목표: 실제 병 재고 수량이 아니라 진열대 정면에서 고객에게 보이는 소주 제품의 페이싱 수를 세세요.
페이싱 1개는 앞줄에서 정면으로 보이는 소주 제품 1개입니다. 뒤에 숨겨진 재고, 옆면만 보이는 병, 반사/포스터/사진 속 이미지, 빈 공간, 소주가 아닌 술과 음료는 제외하세요.
제품은 참이슬 후레쉬, 참이슬 오리지널, 진로, 처음처럼, 새로, 기타 / 미분류 중 분류하세요. 확실하지 않으면 기타 / 미분류로 표시하고 uncertain=true로 설정하세요.
각 페이싱마다 bbox [x1,y1,x2,y2]를 이미지 전체 기준 0~1000 좌표로 반환하세요. 라벨과 병 몸통을 포함하도록 타이트하게 표시하세요.
가려져 정확히 세기 어렵다면 억지로 추정하지 말고 photo_notes에 설명하고 needs_review=true로 하세요. confidence는 0~1입니다.
반드시 실제로 보이는 페이싱만 반환하세요.
"""
    try:
        client = OpenAI()
        response = client.responses.create(model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), input=[{"role":"user","content":[{"type":"input_text","text":prompt},{"type":"input_image","image_url":data_url,"detail":"high"}]}], text={"format":{"type":"json_schema","name":"soju_facing_analysis","strict":True,"schema":SCHEMA}})
        result = json.loads(response.output_text)
        for d in result.get("detections", []):
            b = d.get("bbox", [0,0,0,0])
            if len(b) != 4: d["bbox"] = [0,0,0,0]
            else:
                x1,y1,x2,y2 = [max(0,min(1000,int(v))) for v in b]
                d["bbox"] = [min(x1,x2),min(y1,y2),max(x1,x2),max(y1,y2)]
            d["confidence"] = max(0,min(1,float(d.get("confidence",0))))
        return result
    except HTTPException: raise
    except Exception as e: raise HTTPException(502, "AI 분석 중 오류가 발생했습니다: " + str(e)[:350])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")), reload=False)
