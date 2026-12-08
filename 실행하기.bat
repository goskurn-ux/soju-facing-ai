@echo off
chcp 65001 > nul
cd /d "%~dp0"
if not exist ".venv" py -m venv .venv
call .venv\Scripts\activate
pip install -r requirements.txt
if not exist ".env" copy .env.example .env
echo.
echo .env 파일에 OPENAI_API_KEY를 입력했는지 확인하세요.
echo 브라우저 주소: http://127.0.0.1:8000
echo 서버를 종료하려면 이 창에서 Ctrl+C를 누르세요.
echo.
uvicorn app:app --host 127.0.0.1 --port 8000
pause
