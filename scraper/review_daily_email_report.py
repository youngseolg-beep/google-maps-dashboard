"""Pure daily report formatter; does not access DB, send mail, or run crawler."""
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
REASONS = {
    "PARTIAL_NO_READY_ROWS": "수집 일부 완료: 저장 가능한 신규 후보 미확인",
    "PARTIAL_APPEND_CONFIRMED": "신규 저장은 확인됐으나 일부 검증 미완료",
    "ACCESS_RESTRICTED_STOPPED": "Google Maps 접근 제한",
    "COLLECTION_TIME_BUDGET": "매장 수집 시간 제한 도달",
    "DAILY_FRONTIER_BOOTSTRAP_REQUIRED": "수집 기준 미확립",
    "NOT_ATTEMPTED": "수집 미시도",
}

def daily_report(*, date_kst, active_ids, runs, new_count, low_count, deadline_reached=True):
    """runs: today's actual run summaries sorted by start time, with KST end times.
    new_count and low_count are DB counts across distinct current-day run IDs.
    No review content, identity or credential is used.
    """
    active = set(active_ids)
    if not active or not 0 <= low_count <= new_count:
        raise ValueError("INVALID_REPORT_INPUT")
    latest = {}
    uncertain = set()
    last_finished = None
    last_unfinished = False
    for run in runs:
        last_unfinished = not bool(run.get("finished_kst"))
        if run.get("finished_kst"):
            last_finished = run["finished_kst"]
        for item in run.get("stores", []):
            key = item.get("store_id")
            if key not in active or item.get("daily_status") == "NOT_CHECKED" or item.get("collection_reason") == "NOT_ATTEMPTED":
                continue
            latest[key] = item
            if item.get("write_outcome_uncertain") is True:
                uncertain.add(key)
            elif item.get("write_outcome_uncertain") is False:
                uncertain.discard(key)
    complete = sum(item.get("daily_status") == "COMPLETED" and key not in uncertain
                   for key, item in latest.items())
    missing = len(active - latest.keys())
    partial = len(latest) - complete
    reasons = Counter()
    for key, item in latest.items():
        if key in uncertain:
            reasons["DB 저장 결과 미확정"] += 1
        elif item.get("daily_status") != "COMPLETED":
            reasons[REASONS.get(item.get("collection_reason"), "수집 검증 미완료: 상세 로그 확인 필요")] += 1
    if missing:
        reasons["수집 미확인 매장"] += missing
    if not runs:
        status = "실패" if deadline_reached else "진행 확인 필요"
        detail = ["당일 실행 기록 없음. PC 전원·로그인·네트워크 또는 예약 작업 확인 필요. 정확한 원인은 미확인."]
    elif last_unfinished:
        status = "실패" if deadline_reached else "진행 확인 필요"
        detail = ["최근 실행의 종료 기록 미확인. 실행 중 또는 중단 가능성; 상세 원인 미확인."]
    elif partial or missing:
        status = "부분 완료" if complete or new_count else ("실패" if deadline_reached else "진행 확인 필요")
        detail = [f"- {reason}: {count}개 매장" for reason, count in reasons.items()]
    elif not last_finished:
        status = "실패" if deadline_reached else "진행 확인 필요"
        detail = ["실행 종료 기록 미확인"]
    else:
        status = "성공"
        detail = []
    subject = f"[SV REVIEW MASTER] {date_kst} 크롤링 {status}"
    body = [f"신규 리뷰: {new_count}건", f"신규 저평점(3점 이하): {low_count}건",
            f"최근 크롤링 실행 기록(KST): {last_finished or '종료 기록 없음'}"]
    if status != "성공":
        body.extend([f"정상 완료: {complete}/{len(active)}개 매장",
                     f"부분 완료/실패: {partial}개 | 미확인: {missing}개", "", "이상 원인 및 확인 사항", *detail])
    return {"status":status,"subject":subject,"body":"\n".join(body)}
