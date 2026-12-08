# 소주 진열 AI 페이싱 분석기

## 기능
- ZIP 안의 JPG/JPEG/PNG/WEBP 사진 추출
- 사진별 AI 제품 인식 및 페이싱 후보 검출
- 인식된 페이싱 위치를 이미지 위 사각형으로 표시
- 제품별 페이싱 수와 비율 계산
- 인식 결과 수동 수정 및 CSV 다운로드
- 전체 사진 순차 분석

## 실행 환경
Python 3.10 이상, 인터넷 연결, OpenAI API 키가 필요합니다.

> ChatGPT 구독과 API 사용료는 별도입니다. 이미지 분석 요청은 OpenAI API 사용량에 따라 비용이 발생할 수 있습니다. 122장 전체 분석 전에 2~3장으로 먼저 테스트하세요.

## Windows 실행 방법
1. 이 ZIP을 PC 폴더에 압축 해제합니다.
2. Python 3.10 이상을 설치합니다.
3. 해당 폴더에서 명령 프롬프트(CMD)를 엽니다.
4. 처음 실행 시 `실행하기.bat`를 더블클릭하면 가상환경과 필요한 패키지가 자동 설치됩니다. (수동 실행은 아래 명령을 사용합니다.)

```bat
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

5. `.env` 파일이 생성되면 메모장으로 열고 `OPENAI_API_KEY=` 뒤에 본인의 API 키를 입력합니다.
6. 서버를 실행합니다.

```bat
uvicorn app:app --host 127.0.0.1 --port 8000
```

7. 브라우저에서 http://127.0.0.1:8000 을 엽니다.

## 모델 변경
기본 모델은 `gpt-4.1-mini`입니다. 사용 가능한 비전 지원 모델로 바꾸려면 `.env`의 `OPENAI_MODEL` 값을 변경하고 서버를 다시 시작하세요.

## 정확도 관련 중요 안내
이 프로그램은 범용 시각 AI가 이미지에서 페이싱 후보와 위치를 추정합니다. 전용 객체 탐지 모델로 학습된 제품 인식기가 아니므로, 작은 라벨/반사/겹침/비스듬한 촬영/가려진 병에서는 누락 또는 중복이 생길 수 있습니다. 사각형과 숫자를 사람이 확인한 뒤 확정해야 합니다.

현재 분류 카테고리:
- 참이슬 후레쉬
- 참이슬 오리지널
- 진로
- 처음처럼
- 새로
- 기타 / 미분류

## 보안
- API 키는 `.env` 파일에 보관하며 브라우저로 전송하지 않습니다.
- `.env`는 외부에 공유하거나 Git에 올리지 마세요.
- 이 예제 서버는 로컬 테스트용입니다. 인터넷에 공개 배포하기 전에는 로그인/권한관리, HTTPS, 요청 제한, 업로드 보안, 비용 한도 설정이 필요합니다.


## 인터넷 공개 배포 (Render 예시)
1. GitHub에 압축을 푼 프로젝트 파일을 새 저장소로 올립니다. `.env` 파일과 API 키는 절대 업로드하지 마세요.
2. Render에 가입하고 New > Web Service에서 GitHub 저장소를 연결합니다.
3. 설정:
   - Runtime: Python 3
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Render의 Environment 메뉴에 다음 환경변수를 등록합니다.
   - `OPENAI_API_KEY`: OpenAI API 키
   - `OPENAI_MODEL`: `gpt-4.1-mini`
   - `APP_USERNAME`: 사이트 로그인 아이디
   - `APP_PASSWORD`: 충분히 길고 추측하기 어려운 비밀번호
5. Deploy가 완료되면 Render가 제공하는 HTTPS 주소로 접속합니다. 브라우저 로그인 창에 APP_USERNAME과 APP_PASSWORD를 입력합니다.

공개 사이트에는 기본 로그인 보호를 넣었습니다. 로그인 정보를 다른 사람과 공유하지 마세요. 사용량·비용 한도도 OpenAI 프로젝트에서 설정하세요. 무료 호스팅은 유휴 시 잠들거나 처리 시간이 제한될 수 있습니다. 실제 업무용으로 122장 일괄 분석을 자주 한다면 유료 서버와 별도 작업 큐/저장소를 고려하세요.
