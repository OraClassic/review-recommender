# 추천 체험단 (review-recommender)

매일 돌려서 **"지금 신청할 만한 체험단"** 링크 목록을 뽑는 개인용 Python 프로그램입니다.
`docs/review-api-analysis.md` 의 실측 결과를 그대로 코드로 옮겼고, **표준 라이브러리만** 씁니다(설치할 패키지 없음).

```
review-recommender/
├── web_ui.py                    # ★ 웹 UI 서버 (브라우저에서 카드로 보기·원문 바로 열기)
├── webui/
│   └── index.html               # 웹 UI 화면(카드형 대시보드, 다크모드·반응형)
├── start_ui.bat                 # Windows 더블클릭 실행
├── start_ui.sh                  # macOS·Linux 실행
├── test_web_ui.sh               # 웹 UI 실동작 점검(curl + python3)
├── recommend.py                 # CLI 진입점
├── config.json                  # 기본값 + 프리셋(nowon / daecheon / daejeon / seoul_weekend / nowon_wide)
├── requirements.txt             # "설치 불필요" 안내
├── run_daily.sh                 # cron 용 실행 예시 스크립트
├── data/
│   └── company_url_templates.json   # 체험모아 urlTemplate 85개사 (url 이 null 일 때 원문 링크 조합)
├── rr/
│   ├── http.py                  # UA·gzip·재시도·429 Retry-After 처리
│   ├── model.py                 # 공고 모델, 지역/요일/금액 파싱, URL 정규화
│   ├── config.py                # 기본값 ← 프리셋 ← 입력값 병합
│   ├── scoring.py               # 중복 제거 · 조건 필터 · 추천 점수
│   ├── schedule.py              # 원문 상세에서 체험 요일·시간·휴무일 확인
│   ├── guide.py                 # 원문에서 리뷰 가이드(글자 수·사진·해시태그·키워드) 추출 — 카드 버튼으로 주문형
│   ├── verify.py                # 원문 플랫폼(포포몬) 공개 JSON 으로 모집 상태·실제 마감일·일정·주소·사진 확인
│   ├── geo.py                   # 번지 주소 → 좌표(OSM Nominatim). 번지까지 맞은 결과·같은 동의 상호만 쓰고, 애매하면 목록에만
│   ├── category.py              # 업종 묶음(맛집·카페/술집/뷰티/여가/숙박·여행/생활/기타)
│   ├── platforms.py             # 영문 플랫폼명 → (urlTemplate/도메인 기준) 한글명
│   ├── render.py                # md / text / json 출력
│   └── sources/
│       ├── revieweverything.py  # 리뷰에브리띵 공개 JSON API
│       ├── reviewkok.py         # 리뷰콕 정적 스냅샷(로컬 TTL 캐시)
│       └── cheheum.py           # 체험모아 공개 v3 API(기본 꺼짐, 레이트리밋 보호)
├── output/                      # --out 으로 만든 결과 파일 (YYYY-MM-DD.md)
└── .cache/                      # 리뷰콕 스냅샷 캐시 · 상세 HTML 캐시 · 접속 실패 호스트 기억
```

## 웹 UI (권장) — 버튼 누르면 원문이 바로 열리고, 가능 요일·시간이 카드에 보입니다

```bash
cd review-recommender
python3 web_ui.py                 # http://127.0.0.1:8765 가 자동으로 열립니다
```

- **Windows**: `start_ui.bat` 더블클릭 (Python 3 설치 필요, `py`/`python` 자동 탐색)
- **macOS·Linux**: `./start_ui.sh`
- **같은 Wi-Fi 스마트폰에서 보기**: `python3 web_ui.py --host 0.0.0.0` → 실행 시 찍히는 `http://<PC IP>:8765` 를 폰 브라우저에 입력
- **브라우저 자동 오픈 없이**: `python3 web_ui.py --no-browser`
- **포트 지정**: `python3 web_ui.py --port 9000` (사용 중이면 빈 포트로 자동 전환)

표준 라이브러리(`http.server`, `ThreadingHTTPServer`, `webbrowser`)만 쓰므로 `pip install` 이 필요 없습니다.

화면 구성 (위에서 아래로):

| 영역 | 동작 |
|---|---|
| 지역 칩 | `노원구` · `대전 성심당` · `성심당 케익부띠크 1km` · `대천해수욕장` · `홍대/마포` · `을지로/중구` · `혜화/종로` · `서울 전체` · `전국`. 누르면 그 조건으로 바로 조회 |
| 지역·키워드 + [조회] | 직접 입력(Enter 로도 조회). 키워드는 걸러내지 않고 가점(+10/개) |
| 업종 | `전체` · `맛집·카페` · `술집` · `뷰티` · `여가` · `숙박·여행` · `생활` · `기타` (여러 개 선택). 원문이 '기타'면 제목으로 추정해 `(제목 추정)` 표시, 맛집으로 온 공고도 혼술·포차·이자카야 등은 `술집` |
| 방문 요일 | 고른 요일에 체험 가능한 공고에 +8점. 버튼의 숫자 = 지금 결과에서 그 요일 가능으로 확인된 공고 수 |
| 마감 · 경쟁률 | 버튼형. 누르면 바로 다시 조회 |
| 상세 조건(접힘) | 체험 방식(방문/배송/구매/기자단) · 리뷰 채널 · **체험 요일·시간 확인** 건수(상위 15/25/40건 또는 확인 안 함) |
| 결과 도구줄 | 요약(조건 통과 건수·소요 시간) · **보기**(전체 / 요일 확인된 공고만 / 고른 요일에 가능한 공고만) · **정렬**(추천·마감 임박·경쟁 낮은·혜택 큰, 받은 결과 안에서) · **개수**(15~전체 500) · 지도 켜고 끄기 · ⓘ 데이터 안내 |
| 목록 + 지도 | 넓은 화면은 왼쪽 카드, 오른쪽 지도(스크롤해도 따라옴). 좁은 화면은 지도가 목록 위. 카드에 마우스를 올리면 지도 핀이 강조되고, 핀을 누르면 해당 카드로 이동. 핀은 플랫폼 좌표나 번지까지 일치한 주소(또는 같은 동에서 찾은 상호)만 찍고, 위치가 애매한 공고는 틀린 핀 대신 목록에만 둠 |
| 지도 확대·축소 | **지도를 한 번 클릭하면** 마우스 휠 위 = 확대, 아래 = 축소. 지도 밖으로 마우스가 나가면 다시 페이지 스크롤로 돌아감(스크롤하다 지도에 걸리지 않도록) |
| 카드 | 업체 사진(플랫폼 공고 사진) · 추천 순위 · 플랫폼 · 마감 · 경쟁률 · `✓ 원문 확인` · **점수 ▾**(항목별 점수 막대) · 제공 혜택 · 요일표 ○/×/? · 시간·예약 |
| 카드 링크 | 📍 지도에서 위치 · 네이버 지도 사진·리뷰 ↗(링크만, 크롤링 안 함) · 링크 복사 |
| **📋 리뷰 가이드** | 원문 공개 페이지에서 업체 요구사항을 뽑아 시트로 보여 줌: 글자 수(예: 1,000자 이상) · 사진 장수 · 동영상/클립 · 지도 첨부 · 공정위 표기 · 예약, **해시태그(전체 복사 버튼)** · 키워드 · 원문 가이드 문장. 포포몬은 원문 JSON, 디너의여왕·위유·키플랫·오마이블로그 등은 HTML. 리뷰노트처럼 로그인 전용이면 '읽을 수 없음'으로 정직하게 표시 |
| **공고 열기 ↗** | 원문 페이지를 새 탭으로 연다 |
| 사용법·점수 기준 | 오른쪽 위 버튼. 점수 배점과 표시의 뜻을 한 장으로 설명 |

비로그인으로 일정이 안 나오는 공고(포포몬·리뷰노트 등 SPA, 레뷰·미블 등 로그인 필수)는
`ℹ️ 일정: 상세 페이지 확인 필요 (미제공)` 으로 남깁니다 — **모르는 것을 '불가'로 단정하지 않습니다.**

### 웹 UI 를 코드에서 쓰기 (API)

서버가 떠 있는 동안 같은 방식으로 호출할 수 있습니다. 키워드·일정 구조를 그대로 받습니다.

```bash
# 조회 (JSON)
curl -s -X POST http://127.0.0.1:8765/api/search -H 'Content-Type: application/json' \
  -d '{"region":"서울 노원구","type":"VST","channel":"BP","deadline":7,"max_comp":3,"check_schedule":true,"top":10}' \
  | python3 -m json.tool | head -40

# 그 밖의 경로
#   GET /                 → 화면(HTML)
#   GET /api/presets      → 프리셋 칩 목록
#   GET /api/progress     → 지금 조회 단계(수집/필터/일정 확인)와 경과 초
#   GET /api/health       → 살아 있는지
```

응답 항목 중 카드 표시에 쓰는 부분:

```json
{
  "ok": true,
  "counts": {"passed": 77, "shown": 10, "schedule_checked": 2, "schedule_confirmed": 2},
  "weekday_summary": [{"day": 5, "label": "토", "ok": 1, "blocked": 1, "unknown": 0}, "…"],
  "items": [{
    "rank": 1, "score": 98.0, "title": "[서울 용산] 글로우앤잘츠",
    "url": "https://dinnerqueen.net/taste/1691962", "platform": "디너의여왕",
    "deadline_label": "오늘마감", "comp_label": "0.20:1 (3/15)", "reward": "테이블 + 바틀 250,000원 상당",
    "schedule": {
      "state": "confirmed",              // confirmed | unknown | none
      "days_ok": [4, 5], "days_ok_label": "금,토",
      "days_closed": [0,1,2,3,6], "days_closed_label": "월, 화, 수, 목, 일",
      "hours": "금요일,토요일 22:00 이후", "reservation": true,
      "evidence": "체험시간 … / 휴무 …", "url": "https://dinnerqueen.net/taste/1691962"
    }
  }]
}
```

## CLI 로도 같은 일을 합니다


```bash
cd review-recommender

# 1) 노원구 방문형 블로그, 마감 7일 이내, 경쟁률 3.0 이하 → 상위 10건
python3 recommend.py --preset nowon --top 10

# 2) 지역을 직접 지정
python3 recommend.py --region "대전 중구" --deadline 5 --top 10

# 3) 요일 조건까지 (원문 상세에서 휴무일 확인 후 금·토 불가 공고 제외)
python3 recommend.py --preset seoul_weekend --weekdays 금,토 --check-schedule --check-limit 10

# 4) 파일로 저장 (매일 돌릴 때) — output/2026-12-15.md
python3 recommend.py --preset nowon --top 20 --out output/

# 5) JSON(다른 프로그램에서 먹일 때), 화면 출력
python3 recommend.py --preset nowon --format json --out -

# 6) 체험모아까지 포함(레이트리밋 주의)
python3 recommend.py --preset nowon --include-cheheum --top 20

# 7) 프리셋 목록
python3 recommend.py --list-presets
```

## 프리셋 (config.json)

| 이름 | 조건 |
|---|---|
| `nowon` | 서울 노원구 · 방문형 · 블로그 · 마감 7일 · 경쟁률 3.0 이하 |
| `nowon_wide` | 서울 노원구 · 마감 3일 · 마감 임박 순 |
| `daecheon` | 충남 보령시 · **대천해수욕장 도보권(반경 2km)** · 마감 14일 |
| `daejeon` | 대전 중구 · **성심당 반경 3km** · 마감 7일 |
| `seoul_weekend` | 서울 · 방문형 · 블로그 · **토요일 체험 가능** 확인 · 마감 14일 |

프리셋은 `config.json` 의 `presets` 에서 자유롭게 추가·수정할 수 있습니다.
`near: [위도, 경도]` + `radius_km` 를 넣으면 좌표가 있는 공고에 거리 필터가 걸립니다.

## 주요 CLI 옵션

| 옵션 | 설명 |
|---|---|
| `--preset 이름` | config.json 프리셋 |
| `--region "서울 노원구"` | 시도 + 시군구(띄어쓰기) 자동 분해 |
| `--type VST` | VST(방문형)·SHP(배송형)·PRS(구매형)·RPT(기자단) |
| `--channel BP` | BP(블로그)·IP(인스타그램) |
| `--deadline N` | 마감 N일 이내 (상시모집은 제외하고 집계) |
| `--max-comp 3.0` | 경쟁률 상한 |
| `--keyword`, `--require-keyword`, `--exclude` | 가점 / 필수 / 제외 키워드 |
| `--category` | 업종 묶음(쉼표): `맛집·카페`(=`맛집`/`카페`), `술집`(=`혼술바`/`포차`/`bar`), `뷰티`, `여가`, `숙박·여행`, `생활`, `기타`. config.json 프리셋에서는 `"categories": ["맛집·카페"]` |
| `--weekdays "금,토"` | 희망 요일 → `--check-schedule` 자동 on |
| `--check-schedule`, `--check-limit N` | 원문 상세 확인(기본 12건, 병렬 6) |
| `--sources`, `--include-cheheum`, `--cheheum-pages`, `--cheheum-force` | 소스 선택·체험모아 제어 |
| `--top N`, `--sort score\|deadline\|comp\|reward`, `--min-score` | 표시/정렬 |
| `--format md\|text\|json`, `--out 경로` | 출력. `-` 는 화면, 폴더면 `output/YYYY-MM-DD.md` |
| `--cache-ttl 시간`, `--no-cache`, `--cache-dir` | 캐시 제어 |
| `--verbose`, `--quiet` | 로그 수준 |

## 어떻게 골라내나

1. **수집**
   - **리뷰에브리띵** `/api/campaigns` — 지역(시도/시군구)·유형·채널·마감일·경쟁률 서버 필터가 실제로 동작. `limit=100`, `page` 최대 100(`page*limit` 10,000 초과 시 400).
   - **리뷰콕** `/public/data/campaigns.json` — 3.7만 건 정적 스냅샷(매일 07:50 갱신). 15MB 를 매번 받지 않도록 `.cache/reviewkok.json` 에 TTL(기본 12시간) 캐시.
   - **체험모아** `/v3/chd/visits|shipping|press` — 비로그인 공개지만 429 레이트리밋이 있어 **기본 꺼짐**. 켜도 실행 간 최소 120초, 429 를 받으면 Retry-After 만큼 쿨다운을 상태 파일에 기록.
2. **중복 제거** — 정규화한 원문 URL(호스트 소문자·www 제거·추적 파라미터/로케일 제거) 또는 플랫폼+캠페인ID. 같은 공고가 리뷰에브리띵·리뷰콕·체험모아에 겹쳐 있어도 1건.
3. **필터** — 마감 지남 → 유형 → 채널 → 지역 → 마감일 → 경쟁률 → 제외어/필수어/반경.
4. **점수(100점 + 요일 보너스 8점)**

   | 항목 | 배점 | 기준 |
   |---|---|---|
   | 경쟁률 | 40 | 0.5:1 이하 만점, 3:1 이상 0점(선형). 미표기는 20 |
   | 마감 임박 | 30 | 오늘 마감 30, 21일 이상 남으면 0 |
   | 키워드 | 20 | 제목·태그·혜택·요약에서 맞은 키워드당 10점(최대 20) |
   | 혜택 규모 | 10 | 5만원 이상 만점 (문구의 "30만원 상당" 같은 표기에서 금액 추출) |
   | 방문 요일 | +8 | `--check-schedule` 로 희망 요일 체험 가능이 확인된 경우 |

5. **정렬** — 점수 → 마감 임박 → 혜택 금액 → 경쟁률.

## `--check-schedule` 이 하는 일과 한계

원문 상세 페이지(비로그인 SSR HTML)에서 아래 문구를 뽑아 요일 집합을 만듭니다.

- `체험 시간: 월~목 10:00~18:00` → 가능 요일 월~목
- `휴무일: 금, 토, 일 체험 불가` → 금·토·일 제외
- `휴무일: 연중무휴` → 전 요일 가능
- `방문 가능 시간 : ...` (아싸뷰식 표기), `예약 필수` 플래그도 인식

확인된 휴무일이 희망 요일을 **모두** 막으면 목록에서 빼고, 일부라도 가능하면 +8점.
일정 문구가 없는 페이지(SPA·로그인 필요)는 **'확인 불가'로 남기고 빼지 않습니다**(모르는 것을 불가로 처리하지 않음).

실측 기준(2026-12-15):
- **디너의여왕**(`dinnerqueen.net/taste/{id}`)은 원문 HTML 에 그대로 있어 확인률이 높습니다.
- **모모크루**(`autoup.kr/go/x/{platform}/{id}`)는 같은 공고를 모아 보여주지만 현재 화면에 체험 시간·휴무일 텍스트가 렌더되지 않습니다(원문 링크만). 그래서 원문을 직접 읽습니다.
- 포포몬은 SPA 지만 페이지가 쓰는 공개 JSON(`api_p/campaignDetail/fetch_getCampaignData?contentIdx=`)에서
  모집 상태·모집 기간·체험 요일/시간을 읽는다(`rr/verify.py`). 리뷰노트 등은 여전히 '확인 불가'.
- **마감일 정정**: 리뷰에브리띵·리뷰콕은 포포몬 마감일로 '선정일'을 준다. 인원이 차서 일찍 마감된 공고
  (예: popomon 360512 — 원문 모집 12/09~12/10·COMPLETE, 집계 사이트는 12/16)는 원문 기준으로 정정하거나
  '원문 모집 마감'으로 제외한다. 다른 플랫폼은 아직 집계 사이트 날짜를 그대로 쓴다.
- **강남맛집**(`xn--939au0g4vj8sq.net`)은 해외 IP 에서 접속이 시간 초과됩니다(국내 IP 에서는 열릴 수 있음). 같은 호스트에서 한 번 실패하면 그 실행에서는 더 시도하지 않고, 실패한 호스트는 `.cache/host_status.json` 에 **6시간 기억**해 다음 실행에서 12초를 다시 기다리지 않습니다.
- 확인 예산(기본 15건)은 **화면 맨 위 5건을 먼저** 잡고, 남은 예산을 일정이 실제로 노출되는 호스트(디너의여왕·아싸뷰 등)에 먼저 썼니다. 그래서 카드 위쪽에 뱃지가 붙고, 확인이 끝난 뒤 '희망 요일 가능' 공고는 +8점으로 위로 올라옵니다.

## 매일 자동 실행

```bash
# crontab -e  (매일 08:10, 로그는 logs/ 에)
10 8 * * * cd /path/to/review-recommender && ./run_daily.sh >> logs/cron.log 2>&1
```

`run_daily.sh` 는 노원·대전·대천 프리셋을 각각 `output/YYYY-MM-DD-<프리셋>.md` 로 남기고,
이어서 `output/YYYY-MM-DD.md` 에 노원 결과를 대표 파일로 복사합니다.
주말용(`seoul_weekend`)은 금요일 저녁에만 돌리는 식으로 조합해 쓰면 됩니다.

## 확인된 제약 (2026-12-15 실측)

- 리뷰에브리띵: `page*limit > 10,000` 이면 400. 기본은 **마지막 페이지까지 전부**(`max_pages` 0, 페이지 사이 0.25초).
  `--max-pages N` 으로 줄일 수 있다. 리뷰콕은 원래 전체 스냅샷 한 파일이다.
- 리뷰에브리띵·체험모아는 robots/레이트리밋 정책이 있으니 **분당 수 회 이상 부르지 않습니다**. 이 프로그램은 페이지 수를 제한하고 캐시를 씁니다.
- 체험모아: 429 시 `Retry-After`(관측 213초) 준수. `--cheheum-force` 는 수동 테스트 전용.
- 리뷰콕 스냅샷은 하루 1회(07:50) 갱신이라, 당일 새로 올라온 공고는 리뷰에브리띵·체험모아가 먼저 잡습니다.
- 금액은 문구에서 추정한 값입니다(정확한 정산 금액 아님). 최종 조건은 원문에서 확인하세요.

## 문제 해결

| 증상 | 확인 |
|---|---|
| `수집된 공고가 없습니다` | 네트워크/차단 여부, `--verbose` 로 소스별 오류 확인 |
| 웹 UI 가 안 열린다 | `web_ui.py` 가 켜져 있는지(터미널 창), 주소를 `index.html` 파일로 직접 열지 않았는지 확인 |
| 웹 UI 조회가 느리다(10초+) | 접속이 안 되는 호스트를 기다리는 중. 두 번째 조회부터는 `.cache/host_status.json` 로 빨라집니다. '일정 자동 조회'를 끄면 수집만 하므로 2초 안쪽 |
| 카드에 '일정 확인 필요(미제공)'만 많다 | 리뷰노트 등은 로그인/앱에서만 일정이 보입니다. '확인 건수'를 25·40으로 늘리거나, 지역을 디너의여왕·아싸뷰 비중이 큰 곳으로 바꿔 보세요 |
| 결과가 너무 적다 | `--deadline`·`--max-comp` 를 넓히기 (수집은 기본으로 끝 페이지까지) |
| 결과가 너무 많다/엉뚱하다 | `--type`·`--channel`·`--region` 지정, `--exclude` 추가 |
| 리뷰콕이 오래된 것 같다 | `--no-cache` 또는 `--cache-ttl 0` |
| 상세 확인이 느리다 | `--check-limit` 축소(기본 12), `.cache/detail` 캐시는 24시간 유효 |
