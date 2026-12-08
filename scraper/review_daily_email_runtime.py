"""Read-only daily report and STARTTLS delivery."""
import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, time, timedelta
from email.message import EmailMessage
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from review_daily_email_report import daily_report, KST


class ReadOnlyDB:
    def __init__(self, url, key):
        if not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co", url) or not key:
            raise ValueError("REPORT_DB_CONFIG_INVALID")
        self.url, self.key = url, key

    def get(self, table, params, count=False):
        if table not in {"stores", "crawl_runs", "reviews"}:
            raise ValueError("REPORT_TABLE_FORBIDDEN")
        headers = {"apikey": self.key, "Authorization": "Bearer " + self.key, "Accept": "application/json"}
        if count:
            headers.update({"Prefer": "count=exact", "Range": "0-0"})
        req = Request(self.url + "/rest/v1/" + table + "?" + urlencode(params), headers=headers, method="GET")
        with urlopen(req, timeout=30) as response:
            if not count:
                return json.load(response)
            total = response.headers.get("Content-Range", "").rsplit("/", 1)[-1]
            if not total.isdecimal():
                raise RuntimeError("REPORT_EXACT_COUNT_UNAVAILABLE")
            return int(total)

    def rows(self, table, params):
        result = []
        for offset in range(0, 100000, 500):
            page = self.get(table, {**params, "limit": "500", "offset": str(offset)})
            if not isinstance(page, list):
                raise ValueError("REPORT_ROWS_INVALID")
            result.extend(page)
            if len(page) < 500:
                return result
        raise RuntimeError("REPORT_PAGINATION_LIMIT")


def dashboard_db():
    # Reuse the production dashboard's already public anon credential.
    html = Path(__file__).resolve().parents[1].joinpath("index.html").read_text(encoding="utf-8")
    url = re.search(r"""const SUPABASE_REST_URL\s*=\s*['"]([^'"]+)""", html)
    anon = re.search(r"""const SUPABASE_ANON_KEY\s*=\s*['"]([^'"]+)""", html)
    if url is None or anon is None:
        raise ValueError("DASHBOARD_DB_CONFIG_UNAVAILABLE")
    if not url[1].endswith("/rest/v1"):
        raise ValueError("DASHBOARD_REST_URL_INVALID")
    return ReadOnlyDB(url[1].removesuffix("/rest/v1"), anon[1])


def collect(db, now, *, finalize=None):
    now = now.astimezone(KST)
    start = datetime.combine(now.date(), time(9), tzinfo=KST)
    end = datetime.combine(now.date() + timedelta(days=1), time(), tzinfo=KST)
    stores = db.rows("stores", {"select": "id,store_name", "is_active": "eq.true", "order": "id.asc"})
    runs = db.rows("crawl_runs", {"select": "id,created_at,last_crawled_at,stores",
                   "and": f"(created_at.gte.{start.isoformat()},created_at.lt.{end.isoformat()})",
                   "order": "created_at.asc,id.asc"})
    normalized, ids = [], set()
    for run in runs:
        run_id = run["id"]
        if type(run_id) is not int or run_id < 1:
            raise ValueError("REPORT_RUN_ID_INVALID")
        if run_id in ids:
            continue
        ids.add(run_id)
        items = run.get("stores") or []
        if not isinstance(items, list):
            raise ValueError("REPORT_STORE_RESULTS_INVALID")
        finished = run.get("last_crawled_at") if items else None
        if finished:
            stamp = datetime.fromisoformat(finished)
            stamp = stamp.astimezone(KST) if stamp.tzinfo is not None else stamp.replace(tzinfo=KST)
            finished = stamp.strftime("%Y-%m-%d %H:%M:%S")
        normalized.append({"stores": items, "finished_kst": finished})
    new = low = 0
    if ids:
        base = {"select": "id", "first_seen_run_id": f"in.({','.join(map(str, sorted(ids)))})"}
        new = db.get("reviews", base, count=True)
        low = db.get("reviews", {**base, "and": "(rating.gte.1,rating.lte.3)"}, count=True)
    return daily_report(date_kst=now.date().isoformat(), active_ids=[s["id"] for s in stores],
                        store_names={s["id"]: s.get("store_name", s["id"]) for s in stores},
                        runs=normalized, new_count=new, low_count=low,
                        deadline_reached=now.time() >= time(13, 30) if finalize is None else finalize)


def delivery_ref(key, env):
    repo, sha, token = (env.get(n, "") for n in ("GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_TOKEN"))
    if (repo.lower() != "youngseolg-beep/google-maps-dashboard" or not token
            or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or not re.fullmatch(r"(?:daily/\d{4}-\d{2}-\d{2}|integration-v1)", key)):
        raise ValueError("REPORT_LEDGER_CONFIG_INVALID")
    base = f"https://api.github.com/repos/{repo}/git"
    ref = "refs/tags/sv-review-email/" + key
    headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
               "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28"}
    return base, ref, headers, sha


def delivery_exists(key, env=os.environ):
    base, ref, headers, _ = delivery_ref(key, env)
    check = Request(base + "/ref/" + quote(ref.removeprefix("refs/"), safe="/"), headers=headers)
    try:
        with urlopen(check, timeout=20) as response:
            if json.load(response).get("ref") != ref:
                raise RuntimeError("REPORT_LEDGER_REF_MISMATCH")
            return True
    except HTTPError as exc:
        if exc.code != 404:
            raise
        return False


def claim_delivery(key, env=os.environ):
    base, ref, headers, sha = delivery_ref(key, env)
    request = Request(base + "/refs", data=json.dumps({"ref": ref, "sha": sha}).encode(),
                      method="POST", headers=headers)
    try:
        with urlopen(request, timeout=20) as response:
            if response.status != 201:
                raise RuntimeError("REPORT_LEDGER_CREATE_UNCONFIRMED")
            return True
    except HTTPError as exc:
        if exc.code != 422:
            raise
    # GitHub also uses 422 for other failures. Only the exact existing ref
    # is evidence that this delivery was already claimed.
    if not delivery_exists(key, env):
        raise RuntimeError("REPORT_LEDGER_CREATE_FAILED")
    return False


def send_report(report, env=os.environ, *, claim=None):
    required = ("REPORT_SMTP_HOST", "REPORT_SMTP_PORT", "REPORT_SMTP_USER", "REPORT_SMTP_PASSWORD",
                "REPORT_EMAIL_FROM", "REPORT_EMAIL_TO")
    if any(not env.get(k) for k in required):
        raise ValueError("REPORT_SMTP_CONFIG_MISSING")
    if int(env["REPORT_SMTP_PORT"]) != 587:
        raise ValueError("REPORT_SMTP_STARTTLS_REQUIRED")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = env["REPORT_EMAIL_FROM"], env["REPORT_EMAIL_TO"], report["subject"]
    msg.set_content(report["body"])
    with smtplib.SMTP(env["REPORT_SMTP_HOST"], 587, timeout=30) as client:
        client.ehlo()
        client.starttls(context=ssl.create_default_context())
        client.ehlo()
        client.login(env["REPORT_SMTP_USER"], env["REPORT_SMTP_PASSWORD"])
        if claim is not None and not claim():
            return False
        # Once claimed, retain the record even if Gmail's response is lost.
        if client.send_message(msg):
            raise RuntimeError("REPORT_SMTP_RECIPIENT_REJECTED")
    return True


def main(argv=None, now=None):
    args = sys.argv[1:] if argv is None else argv
    if args not in (["--preview"], ["--daily"], ["--integration"]):
        raise SystemExit("REPORT_EXPLICIT_MODE_REQUIRED")
    mode = args[0]
    now = datetime.now(KST) if now is None else now.astimezone(KST)
    date = now.date().isoformat()
    if mode == "--daily" and not time(10, 30) <= now.time() < time(16):
        print("REPORT_OUTSIDE_DAILY_WINDOW")
        return 0
    key = "integration-v1" if mode == "--integration" else "daily/" + date
    if mode != "--preview":
        try:
            if delivery_exists(key):
                print("REPORT_ALREADY_CLAIMED")
                return 0
        except Exception as exc:
            print("REPORT_LEDGER_QUERY_FAILED: " + type(exc).__name__)
            return 2
    try:
        report = collect(dashboard_db(), now, finalize=True if mode != "--daily" else None)
    except Exception as exc:
        print("REPORT_QUERY_FAILED: " + type(exc).__name__)
        if mode != "--daily":
            return 2
        if now.time() < time(13, 30):
            print("REPORT_DEFERRED")
            return 0
        report = {"status": "실패", "subject": f"[SV REVIEW MASTER] 크롤링 실패 | {date}",
                  "body": "크롤링 실행 기록 및 대상·완료·실패 매장 수: 미확인\n"
                          "신규 리뷰 저장 수: 미확인\n"
                          "실패 원인: 보고서의 Supabase 조회 또는 검증에 실패했습니다. 수집 결과는 미확인입니다.\n"
                          "필요한 확인 사항: Supabase 연결과 운영 예약 작업 로그를 확인해 주세요."}
    if mode == "--preview":
        print(report["subject"] + "\n\n" + report["body"])
        return 0
    if report["status"] == "진행 확인 필요":
        print("REPORT_DEFERRED")
        return 0
    if mode == "--integration":
        report["subject"] = "[통합 테스트] " + report["subject"]
        report["body"] = "실제 운영 데이터를 사용한 통합 검증 메일입니다.\n\n" + report["body"]
    try:
        sent = send_report(report, claim=lambda: claim_delivery(key))
        print("REPORT_SMTP_ACCEPTED" if sent else "REPORT_ALREADY_CLAIMED")
        return 0
    except Exception as exc:
        print("REPORT_DELIVERY_FAILED: " + type(exc).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
