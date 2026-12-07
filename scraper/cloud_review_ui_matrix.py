"""Compare ordinary Chrome UI across controlled read-only cloud contexts."""
import json
import os
from playwright.sync_api import sync_playwright
import local_review_profile_probe as probe
import scraper as production

def inspect_place(browser, store_key, state):
    opts = {"locale":"en-US","timezone_id":"Asia/Seoul","viewport":{"width":1440,"height":1000}}
    if state is not None:
        opts["storage_state"] = state
    ctx = browser.new_context(**opts)
    result = {"store_key":store_key,"samples":[],"status":"NOT_STARTED"}
    try:
        page = ctx.new_page()
        response = page.goto(probe.maps_language_url(probe.STORE_CONFIG[store_key]["url"],"en"),
                             wait_until="domcontentloaded",timeout=35000)
        result["http_status"] = response.status if response else None
        if response and response.status in (401,403,429):
            result["status"]="ACCESS_RESTRICTED_STOPPED"
            return result
        for delay in (3000,7000,10000):
            page.wait_for_timeout(delay)
            if probe.blocked(page):
                result["status"]="ACCESS_RESTRICTED_STOPPED"
                return result
            ui = probe.page_summary(page)
            ui["place_verified"] = probe.same_place(page.url,store_key)
            ui["account_ui_indicator"] = production.verify_dedicated_google_login(page)
            ui["maps_shell_present"] = page.locator("#pane, #scene, #searchboxinput").count()>0
            result["samples"].append(ui)
        last=result["samples"][-1]
        result["status"]="REVIEW_TAB_PRESENT" if last["place_verified"] and any(
            item["kind"]=="reviews" for item in last["tab_kinds"]) else "REVIEW_TAB_MISSING"
        return result
    except Exception as exc:
        result["status"]="TEST_ERROR"
        result["error_type"]=type(exc).__name__
        return result
    finally:
        ctx.close()

def main():
    if any(os.getenv(k) for k in ("SUPABASE_URL","SUPABASE_SERVICE_ROLE_KEY","SUPABASE_SECRET_KEY")):
        raise SystemExit("READ_ONLY_REFUSES_DB_CREDENTIALS")
    try:
        state=production.load_dedicated_google_auth_state()
    except Exception:
        print("CLOUD_UI_AUTH_STATE_INVALID")
        return 2
    if state is None:
        print("CLOUD_UI_AUTH_STATE_MISSING")
        return 2
    rows=[]
    restricted=False
    with sync_playwright() as p:
        # Ordinary browser contexts only. Do not change identity, IP, user agent,
        # login status or solve challenges; stop the diagnostic if restricted.
        for arm,headless,auth in (("anonymous_headless",True,None),
                                  ("existing_session_headless",True,state),
                                  ("existing_session_headed",False,state)):
            browser=None
            try:
                browser=p.chromium.launch(channel="chrome",headless=headless)
                for key in ("thailand","taiwan"):
                    row=inspect_place(browser,key,auth)
                    row["arm"]=arm
                    rows.append(row)
                    print("CLOUD_UI_MATRIX: "+json.dumps(row),flush=True)
                    if row["status"]=="ACCESS_RESTRICTED_STOPPED":
                        restricted=True
                        break
            except Exception as exc:
                print("CLOUD_UI_ARM_ERROR: "+json.dumps({"arm":arm,"error_type":type(exc).__name__}),flush=True)
            finally:
                if browser:
                    browser.close()
            if restricted:
                break
    eligible=[arm for arm in ("existing_session_headless","existing_session_headed")
              if sum(row["arm"]==arm and row["status"]=="REVIEW_TAB_PRESENT" for row in rows)==2]
    print("CLOUD_UI_MATRIX_VERDICT: "+json.dumps({"eligible_arms":eligible,"tested":len(rows),
          "access_restricted":restricted,"database_writes":False,"review_collection_verified":False}),flush=True)
    return 0 if eligible and not restricted else 2

if __name__=="__main__":
    raise SystemExit(main())
