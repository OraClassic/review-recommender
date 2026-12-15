#!/usr/bin/env bash
# web_ui.py 실동작 점검 (표준 도구만 사용: curl + python3)
#   ./test_web_ui.sh            → 포트 18765 로 서버를 잠깐 띄웠다 내리며 확인
set -uo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-18765}"
OUT="logs/webui-test"
mkdir -p "$OUT"
PASS=0
FAIL=0

ok()   { PASS=$((PASS+1)); echo "  ✅ $1"; }
bad()  { FAIL=$((FAIL+1)); echo "  ❌ $1"; }
check(){ if [ "$2" = "$3" ]; then ok "$1 ($2)"; else bad "$1 — 기대 $3, 실제 $2"; fi; }

echo "■ web_ui.py 테스트 (포트 $PORT)"
python3 web_ui.py --no-browser --port "$PORT" > "$OUT/server.log" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null; wait $PID 2>/dev/null' EXIT

for i in $(seq 1 40); do
  if curl -s -o /dev/null "http://127.0.0.1:$PORT/api/health"; then break; fi
  sleep 0.3
done

echo "1) GET / (HTML)"
curl -s -o "$OUT/index.html" -w '%{http_code} %{size_download}\n' "http://127.0.0.1:$PORT/" > "$OUT/index.status"
read -r CODE SIZE < "$OUT/index.status"
check "HTTP 200" "$CODE" "200"
if grep -q '공고 열기' "$OUT/index.html" && grep -q '일정 확인된 공고만' "$OUT/index.html"; then
  ok "HTML 안에 [공고 열기] 버튼·일정 토글 존재 (${SIZE} bytes)"
else
  bad "HTML 필수 요소 누락"
fi

echo "2) GET /api/presets"
curl -s "http://127.0.0.1:$PORT/api/presets" -o "$OUT/presets.json" -w '%{http_code}\n' > "$OUT/presets.code"
check "프리셋 응답 코드" "$(cat "$OUT/presets.code")" "200"
python3 - "$OUT/presets.json" <<'PY' && ok "프리셋 칩 8개(노원구~전국)" || bad "프리셋 칩 개수/라벨 불일치"
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
chips = d.get("chips") or []
labels = [c["label"] for c in chips]
want = ["노원구", "대전 성심당", "대천해수욕장", "홍대/마포", "을지로/중구", "혜화/종로", "서울 전체", "전국"]
sys.exit(0 if labels == want else 1)
PY

echo "3) POST /api/search — 서울 노원구 + 일정 조회"
T0=$(date +%s)
curl -s -X POST "http://127.0.0.1:$PORT/api/search" -H 'Content-Type: application/json' \
  -d '{"region":"서울 노원구","type":"VST","channel":"BP","deadline":7,"max_comp":3.0,"check_schedule":true,"top":10}' \
  -o "$OUT/search-nowon.json" -w '%{http_code}\n' > "$OUT/search-nowon.code"
T1=$(date +%s)
check "응답 코드" "$(cat "$OUT/search-nowon.code")" "200"
echo "     소요: $((T1-T0))초 (상위 15건 병렬 일정 조회 포함)"
python3 - "$OUT/search-nowon.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
fails = []
if not d.get("ok"): fails.append("ok=false: %s" % d.get("error"))
items = d.get("items") or []
if not items: fails.append("items 비어 있음")
real = [it for it in items if str(it.get("url","")).startswith("http")]
if len(real) != len(items): fails.append("http url 없는 항목 존재")
if not any((it.get("schedule") or {}).get("state") == "confirmed" for it in items):
    fails.append("일정 확인(confirmed) 항목 0건")
need = {"state","checked","days_ok","hours","reason","url"}
for it in items:
    miss = need - set(it.get("schedule") or {})
    if miss: fails.append("schedule 필드 누락 %s (%s)" % (sorted(miss), it.get("title","")[:20])); break
print("     통과 %s / 표시 %d건 / 일정확인 %s / 요일판정 %s / 소요 %ss" % (
    d.get("counts",{}).get("passed"), len(items),
    d.get("counts",{}).get("schedule_checked"), d.get("counts",{}).get("schedule_confirmed"),
    d.get("elapsed_sec")))
for it in items[:3]:
    s = it["schedule"]
    print("     - %s | %s | 가능=%s 불가=%s 시간=%s" % (
        it["title"][:26], it["deadline_label"], s.get("days_ok_label") or "-",
        s.get("days_closed_label") or "-", s.get("hours") or "-"))
sys.exit(1 if fails else 0)
PY
if [ $? -eq 0 ]; then ok "실제 url + schedule 구조화 필드 정상"; else bad "search JSON 필드 검증 실패"; fi

echo "4) POST /api/search — 희망 요일 토,일 + 일정 확인된 공고만"
curl -s -X POST "http://127.0.0.1:$PORT/api/search" -H 'Content-Type: application/json' \
  -d '{"region":"서울","type":"VST","channel":"BP","deadline":14,"max_comp":5.0,"check_schedule":true,"weekdays":["토","일"],"top":12}' \
  -o "$OUT/search-weekend.json" -w '%{http_code}\n' > "$OUT/search-weekend.code"
check "응답 코드" "$(cat "$OUT/search-weekend.code")" "200"
python3 - "$OUT/search-weekend.json" <<'PY' && ok "요일 필터·불가 공고 제외 동작" || bad "요일 필터 검증 실패"
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
items = d.get("items") or []
if not d.get("ok") or not items:
    print("     실패:", d.get("error")); sys.exit(1)
blocked = []
for it in items:
    days = (it.get("schedule") or {}).get("days_ok")
    if days is not None and 5 not in days and 6 not in days:
        blocked.append(it["title"])
print("     표시 %d건 · 제외사유 %s" % (len(items), d.get("excluded")))
print("     토·일 모두 불가인데 남은 항목: %d건 %s" % (len(blocked), blocked[:2]))
for it in items[:3]:
    s = it["schedule"]
    print("     - %s | 가능=%s 불가=%s" % (it["title"][:26], s.get("days_ok_label") or "-", s.get("days_closed_label") or "-"))
sys.exit(1 if blocked else 0)
PY

echo "5) POST /api/search — 대천해수욕장(프리셋 반경 2km)"
curl -s -X POST "http://127.0.0.1:$PORT/api/search" -H 'Content-Type: application/json' \
  -d '{"preset":"daecheon","region":"충남 보령시","type":"VST","channel":"BP","deadline":14,"max_comp":5.0,"check_schedule":false,"top":8,"keyword":"대천"}' \
  -o "$OUT/search-daecheon.json" -w '%{http_code}\n' > "$OUT/search-daecheon.code"
check "응답 코드" "$(cat "$OUT/search-daecheon.code")" "200"
python3 - "$OUT/search-daecheon.json" <<'PY' && ok "프리셋 승계(키워드·반경) 동작" || bad "대천 검색 결과 없음"
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
items = d.get("items") or []
print("     표시 %d건 · 반경 %skm · 키워드 %s" % (len(items), d.get("conditions",{}).get("radius_km"), d.get("conditions",{}).get("keywords")))
for it in items[:3]:
    print("     - %s | %s | 거리 %s" % (it["title"][:26], it["region"] or "-", it["distance_km"]))
sys.exit(0 if items else 1)
PY

echo "6) 오류 처리"
curl -s -X POST "http://127.0.0.1:$PORT/api/search" -H 'Content-Type: application/json' -d 'not-json' -o /dev/null -w '%{http_code}\n' > "$OUT/badreq.code"
check "잘못된 JSON → 400" "$(cat "$OUT/badreq.code")" "400"
curl -s -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:$PORT/api/nope" > "$OUT/nope.code"
check "없는 경로 → 404" "$(cat "$OUT/nope.code")" "404"

echo "7) 진행 상황 API"
curl -s "http://127.0.0.1:$PORT/api/progress" -o "$OUT/progress.json" -w '%{http_code}\n' > "$OUT/progress.code"
check "GET /api/progress" "$(cat "$OUT/progress.code")" "200"

echo
echo "■ 결과: 성공 $PASS · 실패 $FAIL  (산출물: $OUT/)"
[ "$FAIL" -eq 0 ] || exit 1
