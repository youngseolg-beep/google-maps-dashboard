"""Daily reporting from saved collection outcomes."""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    KST = ZoneInfo("Asia/Seoul")
except ZoneInfoNotFoundError:
    KST = timezone(timedelta(hours=9), "KST")
REASONS = {
    "PARTIAL_NO_READY_ROWS": "수집 범위 또는 신규 후보 검증 미완료",
    "PARTIAL_APPEND_CONFIRMED": "신규 저장 확인, 일부 검증 미완료",
    "ACCESS_RESTRICTED_STOPPED": "Google Maps 접근 제한",
    "COLLECTION_TIME_BUDGET": "매장 수집 시간 제한 도달",
    "DAILY_FRONTIER_BOOTSTRAP_REQUIRED": "수집 기준 미확립",
    "INITIAL_HISTORY_REQUIRED": "최초 수집 필요",
    "MAPPING_HELD": "매장 위치 매핑 검증 필요",
    "STORE_EXECUTION_ERROR": "매장 실행 오류",
    "PROBE_ERROR": "리뷰 페이지 확인 오류",
    "REVIEW_CONTEXT_LOST": "리뷰 패널 확인 중단",
    "BROWSER_CONNECTION_LOST": "브라우저 연결 중단",
    "NEWEST_SORT_ACTION_OBSERVED_ONLY": "최신순 정렬 확인 불가",
}

def daily_report(*, date_kst, active_ids, runs, new_count, low_count,
                 deadline_reached=True, store_names=None):
    active = set(active_ids)
    if not active or not 0 <= low_count <= new_count:
        raise ValueError("INVALID_REPORT_INPUT")
    store_names = store_names or {}
    latest, uncertain = {}, set()
    last_finished = None
    last_full, last_open = -1, -1
    for index, run in enumerate(runs):
        if not run.get("finished_kst"):
            last_open = index
            continue
        last_finished = run["finished_kst"]
        attempted = {
            item["store_id"]: item for item in run.get("stores", [])
            if item.get("store_id") in active and item.get("daily_status") != "NOT_CHECKED"
            and item.get("collection_reason") != "NOT_ATTEMPTED"
            and item.get("effective_mode") not in {"backfill", "bootstrap"}
        }
        full = set(attempted) == active
        if full:
            last_full = index
        for key, item in attempted.items():
            if item.get("write_outcome_uncertain") is True:
                uncertain.add(key)
            elif item.get("write_outcome_uncertain") is False:
                uncertain.discard(key)
            # A scoped retry can improve incomplete coverage. Preserve a
            # previously proven completion if an unrelated retry fails.
            if full or latest.get(key, {}).get("daily_status") != "COMPLETED":
                latest[key] = item
    complete = sum(item.get("daily_status") == "COMPLETED" and key not in uncertain
                   for key, item in latest.items())
    missing = len(active - latest.keys())
    failed = sum(item.get("daily_status") == "FAILED" or key in uncertain
                 for key, item in latest.items())
    partial = len(latest) - complete - failed
    waiting = last_full < 0 or last_open > last_full
    if waiting and not deadline_reached:
        status = "진행 확인 필요"
    elif complete == len(active) and not waiting:
        status = "성공"
    elif complete or (last_finished and new_count):
        status = "부분 완료"
    else:
        status = "실패"
    detail = []
    if not runs:
        detail.append("당일 실행 기록을 찾지 못했습니다. 정확한 원인은 확인되지 않았습니다.")
    elif last_open > last_full:
        detail.append("실행 종료 기록을 확인할 수 없습니다. 실행 중이거나 중단됐을 수 있습니다.")
    if runs and last_finished and last_full < 0:
        detail.append("전체 매장의 당일 실행 결과를 확인할 수 없습니다. 확인된 매장 결과만 표시합니다.")
    for key in sorted(active, key=lambda key: (store_names.get(key, key), key)):
        row = latest.get(key)
        if key in uncertain:
            reason = "DB 저장 결과 미확정"
        elif row is None:
            reason = "당일 수집 결과 미확인"
        elif row.get("daily_status") != "COMPLETED":
            reason = REASONS.get(row.get("collection_reason"), "수집 검증 미완료, 상세 원인 미확인")
        else:
            continue
        name = store_names.get(key, key)
        detail.append(f"- {name}: {reason}")
    timestamp = f"{last_finished} (KST)" if last_finished else "종료 기록 없음"
    body = [f"신규 리뷰: {new_count}건", f"신규 저평점: {low_count}건",
            f"최근 크롤링 실행 기록: {timestamp}"]
    if status != "성공":
        body.extend([f"대상 매장: {len(active)}개", f"정상 완료: {complete}개",
                     f"부분 완료: {partial}개 / 실패: {failed}개 / 미확인: {missing}개",
                     "", "실패 원인 및 미확인 항목", *detail,
                     "", "필요한 확인 사항: Windows 예약 작업과 해당 매장의 수집 로그를 확인해 주세요."])
    return {"status": status, "subject": f"[SV REVIEW MASTER] 크롤링 {status} | {date_kst}",
            "body": "\n".join(body)}
