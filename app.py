import os, base64, json, mimetypes
from io import BytesIO
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends
from fastapi.security import HTTPBasic, HTTPBasicCredentials
import secrets
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

APP_DIR = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="Soju Facing AI")
security = HTTPBasic()

def require_login(credentials: HTTPBasicCredentials = Depends(security)):
    expected_user = os.getenv("APP_USERNAME", "")
    expected_password = os.getenv("APP_PASSWORD", "")
    if not expected_user or not expected_password:
        raise HTTPException(status_code=503, detail="APP_USERNAME과 APP_PASSWORD를 서버 환경변수에 설정해야 합니다.")
    user_ok = secrets.compare_digest(credentials.username, expected_user)
    pass_ok = secrets.compare_digest(credentials.password, expected_password)
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=401, detail="로그인 정보가 올바르지 않습니다.", headers={"WWW-Authenticate": "Basic"})
    return credentials

@app.middleware("http")
async def protect_site(request, call_next):
    # Require browser basic-auth for every page, API endpoint, and static asset.
    from starlette.responses import Response
    auth = request.headers.get("authorization", "")
    import base64
    try:
        scheme, token = auth.split(" ", 1)
        raw = base64.b64decode(token).decode("utf-8")
        username, password = raw.split(":", 1)
        ok = (scheme.lower() == "basic"
              and secrets.compare_digest(username, os.getenv("APP_USERNAME", ""))
              and secrets.compare_digest(password, os.getenv("APP_PASSWORD", ""))
              and bool(os.getenv("APP_USERNAME")) and bool(os.getenv("APP_PASSWORD")))
    except Exception:
        ok = False
    if not ok:
        return Response("로그인이 필요합니다.", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Soju Facing Analyzer"'})
    return await call_next(request)
app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")

@app.get("/")
def home():
    return FileResponse(os.path.join(APP_DIR, "static", "index.html"))

@app.get("/api/status")
def status():
    return {"configured": bool(os.getenv("OPENAI_API_KEY")), "model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini")}

SCHEMA = {
    "type": "object",
    "properties": {
        "detections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "brand": {"type": "string", "enum": ["참이슬 후레쉬", "참이슬 오리지널", "진로", "처음처럼", "새로", "기타 / 미분류"]},
                    "product_detail": {"type": "string"},
                    "bbox": {
                        "type": "array", "items": {"type": "integer"},
                        "minItems": 4, "maxItems": 4
                    },
                    "confidence": {"type": "number"},
                    "uncertain": {"type": "boolean"}
                },
                "required": ["brand", "product_detail", "bbox", "confidence", "uncertain"],
                "additionalProperties": False
            }
        },
        "photo_notes": {"type": "string"},
        "needs_review": {"type": "boolean"}
    },
    "required": ["detections", "photo_notes", "needs_review"],
    "additionalProperties": False
}

@app.post("/api/analyze")
async def analyze(image: UploadFile = File(...)):
    if not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(503, "서버에 OPENAI_API_KEY가 설정되지 않았습니다. README의 설정 방법을 확인하세요.")
    raw = await image.read()
    if len(raw) > 18 * 1024 * 1024:
        raise HTTPException(413, "이미지 파일은 18MB 이하로 올려주세요.")
    try:
        im = Image.open(BytesIO(raw)).convert("RGB")
        im.thumbnail((2000, 2000))
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=88, optimize=True)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        raise HTTPException(400, "지원하는 이미지 파일이 아닙니다.")
    prompt = """
당신은 한국 주류 매장의 소주 진열 페이싱을 분석하는 시각 검사자입니다.
이 사진 한 장만 분석하세요. ZIP 안의 다른 사진과 합산하지 마세요.

목표: 실제 병 재고 수가 아니라, 진열대 정면에서 고객에게 보이는 소주 제품의 '페이싱(face)' 수를 세세요.
정의:
- 페이싱 1 = 진열대 앞줄에서 정면으로 보이는 소주 제품 1개.
- 뒤에 숨겨진 재고, 옆면만 보이는 병, 반사/포스터/사진 속 이미지, 빈 공간은 세지 마세요.
- 같은 칸에 앞면이 5개 나란히 보이면 5개로 세세요.
- 여러 선반/여러 단에 걸쳐 있으면 모든 선반의 정면 제품을 세되, 한 제품을 중복 계산하지 마세요.
- 소주가 아닌 맥주/음료/막걸리/양주 등은 제외하세요.
제품 라벨/병 모양/색상/상표를 바탕으로 분류:
참이슬 후레쉬, 참이슬 오리지널, 진로, 처음처럼, 새로, 기타 / 미분류.
확실하지 않으면 기타 / 미분류로 표시하고 uncertain=true로 설정하세요.
각 페이싱마다 bbox를 하나 반환하세요. bbox는 [x1,y1,x2,y2]이며 이미지 전체 크기를 0~1000 좌표로 정규화합니다. 제품의 정면 라벨과 병 몸통이 포함되도록 가능한 한 타이트하게 잡으세요.
제품이 가려져 정확히 세기 어렵다면 억지로 추정하지 말고 photo_notes에 설명하고 needs_review=true로 하세요.
confidence는 0~1 사이 숫자입니다.
반드시 실제로 보이는 페이싱만 반환하세요. 추정으로 채우지 마세요.
"""
    try:
        client = OpenAI()
        response = client.responses.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            input=[{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": data_url, "detail": "high"}
                ]
            }],
            text={"format": {"type": "json_schema", "name": "soju_facing_analysis", "strict": True, "schema": SCHEMA}}
        )
        result = json.loads(response.output_text)
        # Clamp malformed coordinates and confidence defensively.
        w, h = im.size
        for d in result.get("detections", []):
            b = d.get("bbox", [0,0,0,0])
            if len(b) != 4:
                d["bbox"] = [0,0,0,0]
            else:
                x1,y1,x2,y2 = [max(0,min(1000,int(v))) for v in b]
                d["bbox"] = [min(x1,x2), min(y1,y2), max(x1,x2), max(y1,y2)]
            d["confidence"] = max(0,min(1,float(d.get("confidence",0))))
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, "AI 분석 중 오류가 발생했습니다: " + str(e)[:350])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")), reload=False)
