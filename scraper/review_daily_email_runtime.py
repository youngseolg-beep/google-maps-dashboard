"""Independent, GET-only daily report and authenticated SMTP delivery."""
import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, time, timedelta
from email.message import EmailMessage
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from review_daily_email_report import daily_report, KST

class ReadOnlyDB:
    def __init__(self, url, key):
        if not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co", url) or not key:
            raise ValueError("REPORT_DB_CONFIG_INVALID")
        self.url=url
        self.key=key
    def get(self, table, params, count=False):
        if table not in {"stores", "crawl_runs", "reviews"}:
            raise ValueError("REPORT_TABLE_FORBIDDEN")
        headers={"apikey":self.key,"Authorization":"Bearer "+self.key,"Accept":"application/json"}
        if count:
            headers["Prefer"]="count=exact"
            headers["Range"]="0-0"
        request=Request(self.url+"/rest/v1/"+table+"?"+urlencode(params),headers=headers,method="GET")
        with urlopen(request,timeout=30) as response:
            if count:
                total=response.headers.get("Content-Range","").rsplit("/",1)[-1]
                if not total.isdecimal():
                    raise RuntimeError("REPORT_EXACT_COUNT_UNAVAILABLE")
                return int(total)
            return json.load(response)
    def rows(self, table, params):
        result=[]
        for offset in range(0,100000,500):
            page=self.get(table,{**params,"limit":"500","offset":str(offset)})
            if not isinstance(page,list):
                raise ValueError("REPORT_ROWS_INVALID")
            result.extend(page)
            if len(page)<500:
                return result
        raise RuntimeError("REPORT_PAGINATION_LIMIT")

def collect(db, now):
    now=now.astimezone(KST)
    start=datetime.combine(now.date(),time(9),tzinfo=KST)
    end=start.replace(hour=0)+timedelta(days=1)
    stores=db.rows("stores",{"select":"id","is_active":"eq.true","order":"id.asc"})
    runs=db.rows("crawl_runs",{"select":"id,created_at,last_crawled_at,stores","and":f"(created_at.gte.{start.isoformat()},created_at.lt.{end.isoformat()})","order":"created_at.asc,id.asc"})
    normalized=[]
    ids=[]
    for run in runs:
        run_id=run["id"]
        if type(run_id) is not int or run_id<1:
            raise ValueError("REPORT_RUN_ID_INVALID")
        ids.append(run_id)
        items=run.get("stores") or []
        # The crawler inserts stores=[] at start and writes store rows at finish.
        if not isinstance(items,list):
            raise ValueError("REPORT_STORE_RESULTS_INVALID")
        normalized.append({"stores":items,"finished_kst":run.get("last_crawled_at") if items else None})
    new=low=0
    for run_id in set(ids):
        base={"select":"id","first_seen_run_id":f"eq.{run_id}"}
        new+=db.get("reviews",base,count=True)
        low+=db.get("reviews",{**base,"and":"(rating.gte.1,rating.lte.3)"},count=True)
    return daily_report(date_kst=now.date().isoformat(),active_ids=[s["id"] for s in stores],
        runs=normalized,new_count=new,low_count=low,deadline_reached=now.time()>=time(13,30))

def send_report(report, env=os.environ):
    required=("REPORT_SMTP_HOST","REPORT_SMTP_PORT","REPORT_SMTP_USER","REPORT_SMTP_PASSWORD","REPORT_EMAIL_FROM","REPORT_EMAIL_TO")
    if any(not env.get(k) for k in required):
        raise ValueError("REPORT_SMTP_CONFIG_MISSING")
    host=env["REPORT_SMTP_HOST"]
    port=int(env["REPORT_SMTP_PORT"])
    if port not in (465,587):
        raise ValueError("REPORT_SMTP_TLS_PORT_REQUIRED")
    msg=EmailMessage()
    msg["From"]=env["REPORT_EMAIL_FROM"]
    msg["To"]=env["REPORT_EMAIL_TO"]
    msg["Subject"]=report["subject"]
    msg.set_content(report["body"])
    context=ssl.create_default_context()
    if port==465:
        with smtplib.SMTP_SSL(host,port,timeout=30,context=context) as client:
            client.login(env["REPORT_SMTP_USER"],env["REPORT_SMTP_PASSWORD"])
            rejected=client.send_message(msg)
    else:
        with smtplib.SMTP(host,port,timeout=30) as client:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
            client.login(env["REPORT_SMTP_USER"],env["REPORT_SMTP_PASSWORD"])
            rejected=client.send_message(msg)
    if rejected:
        raise RuntimeError("REPORT_SMTP_RECIPIENT_REJECTED")

def main():
    # No live operation by default. Explicit flags are required.
    if sys.argv[1:] not in (["--preview"],["--send"]):
        raise SystemExit("REPORT_EXPLICIT_MODE_REQUIRED")
    try:
        now=datetime.now(KST)
        db=ReadOnlyDB(os.environ.get("REPORT_SUPABASE_URL",""),os.environ.get("REPORT_SUPABASE_READ_KEY",""))
        report=collect(db,now)
    except Exception as exc:
        if sys.argv[1:] == ["--preview"]:
            print("REPORT_QUERY_FAILED: "+type(exc).__name__)
            return 2
        report={"status":"감시 실패","subject":"[SV REVIEW MASTER] 크롤링 감시 실패",
                "body":"수집 결과 DB 조회 또는 검증 실패. 크롤링 자체의 성공 여부는 미확인입니다. 연결 및 실행 로그를 확인해 주세요."}
    try:
        if sys.argv[1:] == ["--send"]:
            send_report(report)
            print("REPORT_SMTP_ACCEPTED")
        else:
            print("REPORT_PREVIEW_STATUS: "+report["status"])
        return 0 if report["status"]!="감시 실패" else 2
    except Exception as exc:
        print("REPORT_DELIVERY_FAILED: "+type(exc).__name__)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
