"""Cloud compatibility smoke: read-only, aggregate only, no DB or journal."""
import contextlib
import io
import json
import os
import time
from playwright.sync_api import sync_playwright
import local_review_profile_probe as probe
import scraper as production

def main():
    if any(os.getenv(k) for k in ("SUPABASE_URL","SUPABASE_SERVICE_ROLE_KEY","SUPABASE_SECRET_KEY")):
        raise SystemExit("READ_ONLY_REFUSES_DB_CREDENTIALS")
    try:
        state = production.load_dedicated_google_auth_state()
    except Exception:
        print("AUTH_STATE_INVALID_OR_EXPIRED")
        return 2
    if state is None:
        print("AUTH_STATE_MISSING")
        return 2
    results = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False)
            try:
                for key in ("thailand","taiwan"):
                    ctx = None
                    try:
                        ctx = browser.new_context(storage_state=state, locale="en-US",
                            timezone_id="Asia/Seoul", viewport={"width":1440,"height":1000})
                        heads=[]
                        # Discard internal diagnostic output; never emit raw IDs, text or auth state.
                        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                            result = probe.run_once(ctx, store_key=key, maps_language="en",
                                newest_heads=heads, deadline=time.monotonic()+120)
                        row = {"store_key":key,"status":result.get("status"),
                            "maps_ui_language":result.get("maps_ui_language"),
                            "newest_sort_status":result.get("newest_sort_status"),
                            "observed_unique":result.get("observed_unique",0),
                            "head_verified":result.get("newest_head_sample_verified",False),
                            "phase":result.get("phase"),
                            "sort_evidence":result.get("newest_sort_evidence",[]),
                            "error_type":result.get("error_type"),
                            "error_details":result.get("error_details"),
                            "ui_summary":result.get("ui_summary"),
                            "database_writes":False}
                        row["pass"] = bool(row["head_verified"] and row["observed_unique"]>=30
                            and probe.newest_sort_verified(row["newest_sort_status"])
                            and row["maps_ui_language"]=="ENGLISH")
                        results.append(row)
                        print("CLOUD_REVIEW_AGGREGATE: "+json.dumps(row),flush=True)
                        if row["status"]=="ACCESS_RESTRICTED_STOPPED":
                            break
                    except Exception as exc:
                        results.append({"store_key":key,"status":"TEST_ERROR","error_type":type(exc).__name__,"pass":False})
                        print("CLOUD_REVIEW_AGGREGATE: "+json.dumps(results[-1]),flush=True)
                        break
                    finally:
                        if ctx is not None:
                            ctx.close()
            finally:
                browser.close()
    except Exception as exc:
        print("CLOUD_BROWSER_ERROR: "+type(exc).__name__)
        return 2
    passed=len(results)==2 and all(row.get("pass") for row in results)
    print("CLOUD_REVIEW_VERDICT: "+json.dumps({"passed":passed,"tested":len(results),"database_writes":False}),flush=True)
    return 0 if passed else 2

if __name__=="__main__":
    raise SystemExit(main())
