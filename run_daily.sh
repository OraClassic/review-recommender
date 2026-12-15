#!/bin/sh
# 매일 자동 실행용 예시. crontab 예:
#   10 8 * * * cd /path/to/review-recommender && ./run_daily.sh >> logs/cron.log 2>&1
#
# - 프리셋별 결과: output/YYYY-MM-DD-<프리셋>.md
# - 대표 파일:    output/YYYY-MM-DD.md (nowon 결과)
# - 같은 날 다시 돌려도 파일을 덮어쓸 뿐이라 안전합니다.

set -u
cd "$(dirname "$0")" || exit 1

PY="${PYTHON:-python3}"
DAY=$(date +%F)
mkdir -p output logs

run() {
    preset="$1"
    shift
    echo "[$(date +%H:%M:%S)] $preset 시작"
    "$PY" recommend.py --preset "$preset" --top 20 --out "output/${DAY}-${preset}.md" "$@" \
        || echo "[$(date +%H:%M:%S)] $preset 실패(계속 진행)"
}

run nowon
run daejeon
run daecheon

# 주말용: 금요일에만 (cron 요일 필드 5)
if [ "$(date +%u)" = "5" ]; then
    run seoul_weekend --weekdays 토
fi

if [ -f "output/${DAY}-nowon.md" ]; then
    cp "output/${DAY}-nowon.md" "output/${DAY}.md"
fi

echo "[$(date +%H:%M:%S)] 완료: output/${DAY}.md"
