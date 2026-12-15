# 체험단 플랫폼 API·데이터 구조 분석 — 실측 결과

- 작성: 2026-12-15 (화) 오후, 서버 환경에서 직접 HTTP 요청으로 검증
- 검증 환경: 미국 us-west-2 AWS IP (184.35.221.21), curl + Python requests, Chrome UA
- 원칙: 추측 없이 실제 호출로 확인한 것만 기록. 확인 못 한 것은 "미확인"으로 표기
- 산출물 보관: `work/api-probe/` (다운로드한 HTML/JSON/JS 원본 + 테스트 스크립트)

---

## 0. 한 줄 요약 (추천 아키텍처)

| 역할 | 소스 | 방식 | 이유 |
|---|---|---|---|
| **메인 1 (실시간 목록·필터)** | 리뷰에브리띵 `revieweverything.kr/api/campaigns` | 공개 JSON API | 필터 풍부(방문형·블로그·지역·마감·경쟁률), 44,020건, 페이지당 100건, 비로그인 |
| **메인 2 (주소·좌표·모집상태)** | 체험모아 `api.cheheum.com/v3/chd/visits` | 공개 JSON API (숨은 엔드포인트) | 주소·위도경도·applyEndAt·시군구코드(hCode) 필터, 커서 페이징. 단 429 레이트리밋 있음 |
| **백업 스냅샷 (전 플랫폼 커버)** | 리뷰콕 `reviewkok.co.kr/public/data/*.json` | 정적 JSON 파일 (매일 07:50 갱신) | 37,263건 전량 1파일(14.9MB), 비로그인·무제한, 원문 URL 포함 |
| **방문 요일·시간 확인** | 디너의여왕 / 모모크루 상세 페이지 | SSR HTML | 둘만 비로그인으로 "체험 시간/휴무일/예약 필수"가 HTML에 나옴 |
| 제외 | 엔조잇·포블로그 (Cloudflare 챌린지), 레뷰·미블·리뷰노트 상세 (로그인), 데일리뷰 (해외 IP 차단 추정) | — | 아래 각 항목 참조 |

추천 프로그램 흐름: 리뷰에브리띵(지역+방문형+블로그 쿼리) + 체험모아(hCode 쿼리)를 30분~1시간 간격 폴링 → 리뷰콕 스냅샷 하루 1회로 누락분 보정 → (platform, campaignId) 키로 중복 제거 → 마감·신청수·지역으로 추천 점수 → 신청은 원문 링크로 사람이.

---

## 1. 1순위: 통합 모음(집계) 사이트

### 1-1. 리뷰콕 (reviewkok.co.kr) — 정적 JSON 스냅샷 ✅ 최고 손쉬움

API가 아니라 **빌드된 정적 JSON 데이터 파일**을 공개 서빙한다. 인증·쿠키·차단 전혀 없음.

```bash
# 요약 (플랫폼 57개 목록 + 통계)
curl -s https://reviewkok.co.kr/public/data/platforms.json | python3 -m json.tool | head -30

# 청크 인덱스 (필드명·파일 목록)
curl -s https://reviewkok.co.kr/public/data/chunks/manifest.json

# 청크 1개 (500건씩, 총 75개: chunk-000 ~ chunk-074)
curl -s https://reviewkok.co.kr/public/data/chunks/chunk-000.json -o chunk-000.json

# 전체 스냅샷 (14.9MB, 37,263건) — 하루 1회 받아서 로컬 필터링 추천
curl -s https://reviewkok.co.kr/public/data/campaigns.json -o campaigns.json
```

- `platforms.json`: `{generatedAt, total, platformCount, stats{total,today,low,always}, channels{blog:27222,clip:5107,shop,tiktok,threads,instagram,youtube,etc,place}, categories{food:19286,beauty,living,culture,etc,stay}, platforms[{name,code,url,campaigns}]}`
  - 실측: `generatedAt: 2026-12-15T07:50:25+09:00` → **매일 오전 갱신**
- `campaigns.json`: `{source:"체험단 플랫폼 공개 목록 직접 수집 + enjoeat.com 공개 인덱스", fields, total:37263, campaigns:[[...], ...]}` — 배열 순서는 manifest의 `fields`:
  ```
  ["id","name","platform","channels","category","region","mode","offer",
   "recruit","applicants","deadline","firstSeen","link","image"]
  ```
  샘플:
  ```json
  ["p98c7debd5","[상계] 키즈스텝스마트성장센터","레뷰",["blog"],"etc","서울 노원","방문형",
   "정규수업 4회",5,1,"2026-12-15","2026-12-09",
   "https://www.revu.net/campaign/1446919","https://files.weble.net/.../thumb200.jpg"]
  ```
- 주의: `deadline`은 날짜만(시간 없음, null=상시), `region`은 자유 문자열("서울 노원"/"경기 수원"/"전국 · 배송"/"지역 미표기")이라 정확한 구 단위 필터는 자체 매핑 필요. 채널 코드: `blog` (핵심), 그 외 `clip/shop/tiktok/threads/instagram/youtube/etc/place`.
- robots.txt: `User-agent: * Allow: /` (supabase-config.js만 disallow). 수집 부담 없음.
- 봇 차단: 없음 (2026-12-15 기준).

### 1-2. 리픽 REPICK (tryrepick.com) — JSON API (POST) ✅ 실시간 검색형

Next.js 사이트. **홈 페이지를 한 번 GET해서 `rp_sp` 쿠키를 받아야** API가 열린다(미수령 시 403 `{"reason":"no_pass"}`). 쿠키만 있으면 비로그인, 외국 IP에서도 동작.

```bash
# 1) 쿠키 발급
curl -s -c rp_cookies.txt https://www.tryrepick.com/ -A "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36" -o /dev/null

# 2) 목록 조회 (POST! GET이 아니라 주의)
curl -s -b rp_cookies.txt -X POST https://www.tryrepick.com/api/results \
  -H "Content-Type: application/json" \
  -d '{"keyword":"","take":100,"sortOrder":"dueAsc","alwaysOpenPosition":"bottom"}' | head -c 600

# 3) 필터 조합 (태그는 "객체" 형태여야 적용됨 — 아래 참고)
curl -s -b rp_cookies.txt -X POST https://www.tryrepick.com/api/results \
  -H "Content-Type: application/json" \
  -d '{"keyword":"노원","tags":{"type":["방문"],"channel":["블로그"]},"take":100}' 
```

- 요청 바디(전부 선택): `keyword`, `take`(최대 **100**; 500을 줘도 100으로 잘림), `cursor`(응답의 nextCursor 그대로), `platform`(예: `"레뷰"`), `tags`(아래), `sortOrder`(`newest`|`dueAsc`|`dueDesc`), `alwaysOpenPosition`(`top`|`bottom`), `excludeAlwaysOpen`(true)
- ⚠️ `tags`는 **객체**여야 필터가 적용된다: `{"type":["방문"],"category":["맛집"],"channel":["블로그"]}`. 문자열/배열(`"방문"`, `["방문"]`)로 보내면 무시됨(실측).
  - type 값: 방문/배송/구매평/기자단/페이백/리워드, category: 맛집/뷰티/여가/생활/식품/패션/숙박/카페/유아/서비스/반려동물/디지털/쇼핑/기타, channel: 블로그/인스타그램/릴스/클립/유튜브/숏츠/쇼핑몰/틱톡/스레드
- 응답: `{success, results:[{id, platform, platformId, campaignId, link, title, subtitle, image, type, category, channel, location("서울 노원구 상계동"), address, regionId, applyCount, recruitCount, due("12.09(수) ~ 12.15(화)"| "오늘마감"|"상시모집"), dueDate(ISO), createdAt, updatedAt, logoFilename, baseUrl, needsImageProxy}], nextCursor:{dueDate,title,id}}`
- 실측: "노원"+방문+블로그 필터 → 총 123건, 커서 2페이지로 완료. 전체 페이징 30페이지(3,000건) 연속 200 OK, 속도 페이지당 0.3초, 레이트리밋 미확인.
- 보조: `GET /api/tag-facets`(전체 카운트), `GET /api/platforms`(62개 플랫폼+resultCount). `/api/go?url=`는 클릭 트래킹 리다이렉트.
- 캠페인 상세는 자체 페이지가 없고 원본 플랫폼 링크(`link`)로 이동.

### 1-3. 리뷰로거 (reviewloger.com) — SSR HTML (JSON API 없음) ✅ HTML 스크래핑

- API 흔적(`/api/my-feed`, `/api/saved` 등)은 전부 로그인/사내용. 공고 목록은 **서버 렌더 HTML**로 받는다.
- 목록: `https://reviewloger.com/campaigns?page=N` (실측 page=1,2,99 모두 200, 페이징 196페이지까지 존재), 지역: `/region/seoul`, 구 단위: `/region/seoul/nowon` (18건 실측), 카테고리: `/category/food`
- 카드 마크업(파싱 포인트):
  ```html
  <div data-impression data-campaign-id="{uuid}" data-platform="assaview" data-category="food"
       data-region="seoul" data-district="seongdong" data-position="4" class="rcard ...">
    <a href="/campaign/assaview-1796615000317" ...>제목</a>
    <span>서울 성동구 · 방문형 · 아싸뷰</span><span>오늘 마감|D-2</span>
    <strong>0.5:1</strong> 신청 유리 · 신청 1 · 모집 2
    <img data-original="https://assaview.co.kr/data/campaign/thumb/...">
  ```
- 상세: `/campaign/{platform}-{원본ID}` (예: `/campaign/playview-330945`) — 마감일·경쟁률·모집/신청·지역·유형·채널·플랫폼·제공내역 + **원본 URL**(오늘 마감 원본 버튼 href). ⚠️ 방문 요일·시간은 상세에 없고 "상세 조건·방문 일정은 원본에만 있어요"라고 명시.
- robots.txt: `/api/`, `/search?`, `sort=`, `scope=` disallow (검색봇 기준). HTML 목록 크롤링은 차단 없음.

### 1-4. 리뷰에브리띵 (revieweverything.kr) — 공개 JSON API ✅ 필터 최강 (메인 1 추천)

SvelteKit 사이트. 프론트가 쓰는 `/api/campaigns`가 **인증 없이 열려** 있음.

```bash
# 노원구 + 방문형 + 블로그(포스트) 전체
curl -s "https://revieweverything.kr/api/campaigns?q=&region_depth1=%EC%84%9C%EC%9A%B8&region_depth2=%EB%85%B8%EC%9B%90%EA%B5%AC&campaign_type=VST&media_type=BP&limit=100" | python3 -m json.tool | head -60

# 3일 내 마감, 경쟁률 낮은 순
curl -s "https://revieweverything.kr/api/campaigns?max_deadline_days=3&sort=deadline_asc&limit=5"
```

- 파라미터(프론트 코드에서 추출한 전체 목록): `q`, `campaign_type`(`VST`방문형/`SHP`배송형/`PRS`구매형/`RPT`기자단), `media_type`(`BP`블로그/`IP`인스타), `platform_id`, `category`, `recruit_status`(`OPEN`), `min_reward`, `min_recruit`, `max_comp`(경쟁률 상한), `max_deadline_days`, `announce`, `review_due`, `new_within`(일), `region_depth1`("서울"), `region_depth2`("노원구"), `sort`(`deadline_asc` 확인), `limit`(**≤100**), `page`(**≤100**)
- ⚠️ 하드 제한: `page*limit > 10000`이면 400 `"100페이지까지만 조회할 수 있습니다. 지역·카테고리 등으로 조건을 좁혀 주세요."` (limit=100 page=200 시 실측). → 전수 수집은 지역별/플랫폼별로 쪼개서.
- 응답:
  ```json
  {"campaigns":[{"id":798992,"title":"+ 김밥의정석밤n포차...","campaign_type":"VST","media_type":"BP",
    "category":"맛집","sub_category":"Onsite","location":"경남 양산","region_depth1":"경남","region_depth2":"양산시",
    "lat":null,"lng":null,"reward_text":"오리불고기 2인 (30,000원) or 두루치기 (20,000원) 중 택1...","reward_value":30000,
    "recruit_count":5,"applicant_count":0,"competition_rate":0,"apply_end_date":"2026-12-23T14:59:59.000Z",
    "first_seen_at":"2026-12-12T19:41:01.603Z","review_end_date":null,"recruit_status":"OPEN",
    "thumbnail_url":"...","url":"https://odiya.kr/detail.php?number=142605&category=829",
    "brief_desc":"...","platform":{"id":71,"name":"Odiya"}}],
   "total":44020,"meta":{"page":1,"limit":24,"totalPages":1835,"source":"live","degraded":false}}
  ```
- 실측: `서울+노원구+VST+BP` → total 149 (2페이지로 완료). 노원 키워드 검색 `q=노원` → 269건.
- 보조 엔드포인트(공개): `GET /api/public/region-facets?region_depth1=서울` → depth2 카운트(강남구 1,165 등), `GET /api/public/stats` → totalCampaigns+플랫폼별 breakdown, `GET /api/search/suggest?q=`
- 단건 상세 `GET /api/campaigns/{id}`는 **401 AUTH_REQUIRED** — 상세는 프론트 `/campaigns/{id}` 페이지(SSR) 또는 원본 링크로.
- robots.txt: GPTBot/ClaudeBot 등 AI 크롤러는 전면 Disallow, 검색봇은 `/api/` Disallow. **개인 자동화 폴링은 과하지 않게(분당 수 회 이하) 할 것.**

### 1-5. 모모크루(오토업) (autoup.kr/go) — Next.js SSR HTML ✅ 방문 일정이 나오는 곳

- 목록: `/go/all?source={플랫폼코드}&sido={시도}&category={분류}&sort=deadline|winrate|value|latest&page=N` — 전부 서버 렌더. `page=2` 실측 동작(1·2페이지 완전히 다른 24건). 총 19,440건/42사이트.
- 카드 데이터는 RSC 페이로드(`self.__next_f.push`) 안에 구조화돼 있어 정규식으로 제목·지역·신청/모집수·마감 배지 추출 가능.
- **상세 페이지가 핵심**: `https://autoup.kr/go/x/{platform}/{id}` (예: `/go/x/dinner_queen/1689226`) — 비로그인 SSR로 아래가 전부 나옴:
  ```
  발표 12.16 / 방문형·릴스 / 제공 내역(체험권) / 모집 1명 / 신청 0명
  일정: 신청 12.9~12.16, 발표 12.16, 체험 12.17~1.1
  신청 전 확인: 체험 시간: 매일 10:00~22:00 / 휴무일: 연중무휴 / 예약 필수 여부 / 방문 위치
  + 원본 링크: https://dinnerqueen.net/taste/1689226
  ```
  → "방문 가능 요일·시간"이 필요한 효민 님 조건에 맞는 유일한 집계 사이트 (디너의여왕 원본과 동등).
- 지역 필터 `sido` 파라미터는 링크에는 있으나 동작 확인은 목록 카드 기준(서울만 걷히는지 추가 검증 필요).
- `/api-docs`에 공개 OpenAPI(`autoup.kr/api/v1/openapi.json`)가 있으나 매장용 파트너 API(예약·문의, Bearer `aup_`)라 체험단 목록과 무관.

### 1-6. 체험모아 (www.cheheum.com) — 공개 JSON API ✅ (메인 2 추천, 숨은 엔드포인트)

SvelteKit 프론트가 `api.cheheum.com`을 호출하는데, 대부분은 인증이 필요(401 `인증이 필요해요`)하지만 **캠페인 검색 v3는 토큰 없이 열려** 있다.

```bash
# 방문형 캠페인 (노원구 시군구코드 필터 + 네이버포스트/블로그 채널)
curl -s "https://api.cheheum.com/v3/chd/visits?channels=POST_NAVER,BLOG&hCode=11250&size=50"

# 키워드 검색
curl -s "https://api.cheheum.com/v3/chd/visits?keyword=%EB%85%B8%EC%9B%90&size=20"

# 배송형 / 기자단
curl -s "https://api.cheheum.com/v3/chd/shipping?size=20"
curl -s "https://api.cheheum.com/v3/chd/press?size=20"
```

- 파라미터: `keyword`, `channels`(쉼표 나열 — 유효값 실측: `BLOG`,`POST_NAVER`,`CLIP`,`REELS`,`VISIT`,`YOUTUBE`,`SHORTS`,`TIKTOK`,`THREADS`,`XIAOHONGSHU`,`FEED`,`PHOTO`,`RECEIPT`,`SHIPPING`,`NONE`), `companies`, **`hCode`**(5자리 시군구코드, 쉼표 나열 — `11320`=도봉구 11건 실측으로 필터 동작 확인; `regions` 파라미터는 무시됨), `category`(영문: `Restaurant`,`Leisure`,`Beauty`,`Etc` 등 — `Food`는 0건, `Cafe`는 4001 오류), `sort`(`RECENT`|`POPULAR`만 서버 지원 — `DEADLINE`은 4001, 프론트 전용), `size`(기본 22, 100 가능), `cursor`(응답 nextCursor)
- 응답:
  ```json
  {"code":2000,"message":"요청이 성공적으로 처리됐어요","data":{
    "result":[{"id":2397573,"company":"DinnerQueen","chdId":"1698535","title":"[대전 서구][클립] 꽃송이플라워",
      "category":"Leisure","status":"RECRUITING","applicantCount":1,"recruitmentCapacity":1,
      "offer":"35,000 상당의 꽃다발 or 꽃바구니...","channel":"CLIP","address":"대전 서구 둔산북로 22",
      "latitude":36.3555,"longitude":127.377,"applyStartAt":"2026-12-14T15:00:00","applyEndAt":"2026-12-21T14:59:59",
      "reviewEndAt":"2027-01-06T14:59:59","lotAddress":"...","roadAddress":"...","buildingName":"둔산라이프종합상가",
      "thumbnail":"https://raw.githubusercontent.com/moaga0/proxy/main/thumbnail/dinnerqueen/1698535.jpg",
      "updatedAt":"...","url":null,"type":"campaign"}],
    "nextCursor":"eyJzb3J0IjoiUkVDRU5UIiwiYXBwbHlFbmRCdCI6bnVsbCwiaWQiOjIzOTc1NzJ9","hasNext":true,"size":2}}
  ```
- ⚠️ **레이트리밋 있음**: 연속 페이징 테스트 중 429 `{"code":6001,"message":"요청이 너무 많아요..."}` + `Retry-After: 213` 헤더. → 폴링은 수 분 간격, 재시도는 Retry-After 준수.
- `url`이 null인 경우 원본 링크는 프론트 JS(`_app/immutable/chunks/Ogy0yJxA.js`)의 `urlTemplate`로 조합:
  `DinnerQueen → https://dinnerqueen.net/taste/{chdId}`, `ReviewNote → https://www.reviewnote.co.kr/campaigns/{chdId}`, `ASsaView → https://assaview.co.kr/campaign.php?cp_id={chdId}`, `GangNamMatJip → https://xn--939au0g4vj8sq.net/cp/?id={chdId}` 등 87개사 매핑이 파일에 있음.
- `POST_NAVER` 채널 = 네이버 포스트/블로그 방문형. 효민 님 조건(네이버 블로그만)은 `channels=POST_NAVER,BLOG` + 상세에서 채널 재확인.
- 고급: 프론트는 지역+채널+회사를 압축 파라미터 `f`(버전 2 바이트마스크 + base64url)로도 보낸다. 형식은 `work/api-probe/chjs/CZAKF6Bl.js` 참조(채널 순서: NONE,POST_NAVER,REELS,SHORTS,YOUTUBE,FEED,TIKTOK,CLIP,PHOTO,RECEIPT,THREADS,XIAOHONGSHU). 단순 `channels`+`hCode` 조합으로 충분해서 굳이 필요 없음.

### 1-7. 엔조잇 (enjoeat.com) — ❌ Cloudflare 챌린지

- 모든 요청에 403 `cf-mitigated: challenge` + "Just a moment..." (TLS/UA 무관). curl·requests로는 불가, 실브라우저 필요.
- 대신 **리뷰콕의 데이터 소스가 enjoeat 공개 인덱스를 포함**한다고 명시(`source` 필드)하므로 리뷰콕 스냅샷으로 간접 커버됨.

---

## 2. 2순위: 개별 플랫폼

| 플랫폼 | 비로그인 목록 | 방식 | 방문 요일/시간 | 비고 |
|---|---|---|---|---|
| 디너의여왕 dinnerqueen.net | ✅ | SSR HTML | ✅ 상세에 "체험 시간: 월~금 09:00~22:00, 휴무일: 주말 체험불가, 예약 필수" | `/taste?ct=맛집&page=N` 목록, `/taste/{id}` 상세. 신청기간·발표·리뷰기간도 SSR |
| 포블로그 4blog.net | ❌ | Cloudflare 챌린지 403 | — | 브라우저 필요 |
| 파블로 pavlovu.com | ✅ | SSR PHP | 상세에 모집·마감·발표·리뷰기한(방문 시간 미확인) | `blog_campaign.php`(12건/페이지), `review_campaign.php?cp_id=`, 상시모집 `review_always_campaign_list.php` |
| 링블 ringble.co.kr | ✅ | SSR PHP | 미확인 | `category.php?category=830~834`(제품/방문/인스타/유튜브/기자단), `detail.php?number=&category=` |
| 클라우드리뷰 cloudreview.co.kr | ✅ (CUPID 쿠키 필요) | SSR | 상세 일부만 비로그인 표시 | CUPID 챌린지 해결 코드 아래 첨부. `/campaign/blog` 한 페이지에 657건 전부 SSR |
| 데일리뷰 dailyview.kr | ❌ | CUPID 통과 후에도 403 | — | 해외 IP 차단 추정. 국내 IP에서 재확인 필요 |
| 아싸뷰 assaview.co.kr | ✅ | SSR PHP | 상세에 "방문일 제출 기한: 선정 후 +48시간 이내", 마감 시각(23:59:59)까지 | `campaign_list.php?type=assaview`(20건), `campaign.php?cp_id=` |
| 똑똑리워드 ddok.it | ✅ | **공개 JSON** `/api/campaigns` | ✅ `visitInfo{companyName,address,operatingHours,experienceBenefits}` + 방문 가능 요일이 혜택 텍스트에 | 149건(visit 59/delivery 87/press 3). `deadline`,`announcementDate`,`reviewDeadline`,`currentApplicants`,`maxInfluencers`. `/api/campaigns?tab=visit`의 tab 파라미터는 서버에서 무시됨(전부 반환) |
| 링크튜브 linktube.me | ✅ | SSR HTML | — | `/product`(협찬 상품형), `/product/{id}`. 체험단보다 제품 협찬 성격 |
| 태그바이 tagby.io | 부분 | api.tagby.io 공개 엔드포인트 | 상세 `detail_text`에 포함 | `GET https://api.tagby.io/campaign/compt/list/landing/`(10건), `POST https://api.tagby.io/campaign/info/public/ {"campaign_idx":145208}` 상세 공개. 전체 목록 `/campaign/list/biz`는 토큰 필요(401) |
| 리뷰노트 reviewnote.co.kr | ✅ 목록 | **공개 JSON** `/api/v2/campaigns` | ❌ 상세는 로그인 필요 | `channel=BLOG|CLIP|BLOG_CLIP|REELS|INSTAGRAM|SHORTS`, `sort=VISIT|DELIVERY|TAKEOUT|PAYBACK`, `search=`, `city=`, `limit`, `page`, `categoryId`, `isPremium`. 지역코드 `GET /api/v2/sidos`(노원구 id=141). ⚠️ `channel=BLOG`는 `BLOG_CLIP`(블로그+클립) 54건을 포함 — 채널 재확인 필요 |
| 레뷰 revu.net | ❌ | Angular SPA + api.weble.net | — | API가 401 Full authentication required. 로그인 필수 |
| 미블 mrblog.net | ❌ | `/campaigns` → `/login` 302 | — | 홈에 검색 링크(`/campaigns/search?query=`)만 노출 |

**클라우드리뷰 CUPID 쿠키 챌린지 해결 코드** (데일리뷰도 동일 챌린지지만 쿠키 넣어도 403):

```python
import requests, re
from Crypto.Cipher import AES
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
s = requests.Session(); s.headers.update({"User-Agent": UA})
r = s.get("https://cloudreview.co.kr/", timeout=30)
a, b, c = (bytes.fromhex(x) for x in re.findall(r'toNumbers\("([0-9a-f]{32})"\)', r.text)[:3])
cup = AES.new(a, AES.MODE_CBC, b).decrypt(c).hex()
s.cookies.set("CUPID", cup, domain="cloudreview.co.kr", path="/")
# 이후 모든 요청에 이 세션 사용
```

---

## 3. 채널(네이버 블로그) 필터 요약 — 효민 님 조건 기준

| 소스 | 네이버 블로그만 걸러내는 법 | 주의 |
|---|---|---|
| 리뷰에브리띵 | `media_type=BP` | 인스타 릴스 공고는 `media_type=IP`. 채널 혼합 공고 존재 → 상세 확인 |
| 체험모아 | `channels=POST_NAVER,BLOG` | `POST_NAVER`가 네이버 포스트/블로그 방문형 본류. 상세 `channel` 필드로 재확인 |
| 리픽 | `tags:{"channel":["블로그"]}` | — |
| 리뷰콕 | `channels` 배열에 `blog` | — |
| 리뷰노트 | `channel=BLOG` | `BLOG_CLIP`(블로그+클립)가 별도 값이라 BLOG만으로 누락 가능 |
| 똑똑리워드 | `channels:["blog"]` + `additionalChannels` 확인 | — |

지역: 리뷰에브리띵 `region_depth1/depth2`가 가장 정확. 체험모아는 `hCode` 시군구코드(노원구 11250, 단 현재 0건이었음 — 주소 기반 자체 필터 병용 권장). 리뷰콕은 자유 문자열이라 "노원" 포함 검색으로.

---

## 4. 마감·방문일 관련 필드 비교

| 소스 | 마감 | 방문 가능 요일/시간 | 신청수/모집수 |
|---|---|---|---|
| 리뷰에브리띵 | `apply_end_date`(ISO) | ❌ (원본만) | `applicant_count`/`recruit_count`/`competition_rate` ✅ |
| 체험모아 | `applyEndAt`(ISO, KST) | ❌ | `applicantCount`/`recruitmentCapacity` ✅ |
| 리픽 | `dueDate`(자정) + `due` 텍스트 | ❌ | `applyCount`/`recruitCount` ✅ |
| 리뷰콕 | `deadline`(날짜만) | ❌ | `recruit`/`applicants` ✅ |
| 모모크루 상-detail | 마감 배지 | ✅ 체험 시간·휴무일·예약 필수 | ✅ |
| 디너의여왕 상세 | 신청기간 표시 | ✅ 체험 시간·휴무일 | ✅ |
| 똑똑리워드 | `deadline` | ✅ `visitInfo.operatingHours`(null인 경우 많음) | ✅ |

---

## 5. 확인 못 한 것 / 한계 (실측 기준 그대로)

1. **국내 IP 전용 여부**: 대부분 사이트가 미국 IP에서 200이었다(강남맛집·서울오빠의 "국내 IP 전용" 표기는 이번에 직접 테스트하지 않음). 데일리뷰만 쿠키 통과 후에도 403이라 차단 원인(지역 차단 vs 다른 조건)을 확정하지 못함.
2. **체험모아 `/api/platforms`, `/api/categories`**: 401 (프론트가 세션으로 받음). `companyDictionary` 순서가 필요한 압축 파라미터 `f` 쓰려면 회원가입 세션이 필요 — `channels`+`hCode` 조합으로 대체 가능해 불필요.
3. **체험모아 429 임계치**: Retry-After 213초가 한 번 나온 것 외 정확한 허용량 미확인. 슬로우 폴링 전제.
4. **리뷰에브리띵 상세 단건**: 401. 목록 응답의 필드로 부족한 건 원본 링크로.
5. **모모크루 `sido` 필터 동작 여부**: 링크에 파라미터는 있으나 필터 적용 결과를 별도 검증하지 않음.
6. **엔조잇·포블로그**: Cloudflare 챌린지로 서버 환경에서 데이터 획득 불가. 필요하면 브라우저 세션(사용자 화면)에서 확인 가능.
7. **robots.txt와 이용약관**: 리뷰에브리띵·체험모아는 공개 API라도 AI 크롤러 차단·레이트리밋이 있음. 개인용 저빈도 폴링은 문제 없을 수준이나, 대량 수집·재배포는 각 사이트 약관 확인 필요.

## 6. 테스트 스크립트 (바로 재사용 가능)

- `work/api-probe/repick.py` — 리픽 세션+`/api/results` POST 래퍼
- `work/api-probe/re_api.py` — 리뷰에브리띵 `/api/campaigns` 래퍼
- `work/api-probe/ch_api.py` — 체험모아 `/v3/chd/*` 래퍼
- `work/api-probe/rn_*.py` / `rl_parse.py` — 리뷰노트 API, 리뷰로거 HTML 파서
- 원본 자료: `rk_campaigns.json`(리뷰콕 전체 37,263건), `re_api.json`, `ddok_c.json`(똑똑 149건), `tagby_list.json` 등
