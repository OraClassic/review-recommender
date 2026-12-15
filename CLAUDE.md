# review-recommender (체험단 스카우트)

한국 블로그·SNS 체험단 공고를 비로그인 공개 API로 수집·중복제거·점수화하고,
로컬 브라우저 웹 UI(`web_ui.py`) 및 CLI(`recommend.py`)로 추천 목록을 제공하는 Python 3.8+ 표준 라이브러리 전용 프로젝트.

## 실행 방법
- 웹 UI (Windows): `start_ui.bat` 더블클릭 또는 `python web_ui.py`
- 웹 UI (macOS/Linux): `python3 web_ui.py` (기본 `http://127.0.0.1:8765`, LAN 공유 시 `--host 0.0.0.0`)
- CLI: `python3 recommend.py --preset nowon --top 10`

## 주요 구조
- `web_ui.py` + `webui/index.html`: 표준 라이브러리 `http.server` 기반 웹 UI (공고 열기 ↗, 7일 요일표·가능/불가/시간 뱃지)
- `recommend.py`: CLI 진입점
- `config.json`: 지역 프리셋(`nowon`, `daejeon`, `daecheon`, `seoul_weekend` 등) 및 점수 가중치
- `rr/sources/`: `revieweverything.py`, `reviewkok.py`, `cheheum.py`
- `rr/schedule.py`: 비로그인 상세 페이지(디너의여왕 등)에서 체험 가능 요일·휴무일·시간·예약 필수 파싱
- `rr/verify.py`: 원문 플랫폼 공개 JSON(현재 포포몬)으로 모집 상태·실제 마감일 정정, 마감된 공고 제외
- `rr/guide.py`: 카드의 [리뷰 가이드] 버튼 → `/api/guide` 로 원문 한 건만 읽어 글자 수·사진·해시태그·키워드 추출(조회 결과에 있던 URL만 허용)
- `rr/geo.py`: 번지 주소 → 좌표(OSM Nominatim, 초당 1건·캐시). `rr/category.py`: 업종 묶음
- 웹 UI 지도는 Leaflet + OSM 타일(CDN). 업체 사진은 플랫폼 공고 사진만 쓰고 네이버 지도는 링크로만 연결(크롤링 금지)
- `docs/review-api-analysis.md`: 실측 API 엔드포인트·파라미터·응답 스키마 문서

## 개발 규칙
- 외부 패키지(`pip install`) 없이 Python 3.8+ 표준 라이브러리만 유지할 것.
- SPA/로그인 필수 사이트의 미확인 일정은 임의로 '불가' 처리하지 말고 `미확인` 상태로 유지할 것.
