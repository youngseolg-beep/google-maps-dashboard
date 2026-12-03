"""Registered-store Windows review append batch using the proven pilot writer.

Default dry-run. With --commit, inserts only verified new reviews and reconciles
each store before continuing. No cookie export, secret files, schema changes,
or historical edits. Run on the dedicated signed-in PC only.
"""
import argparse
from collections import Counter
import json
import os
import time
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

import local_review_profile_probe as probe
import local_review_batch as discovery
import local_review_append_pilot as pilot
import scraper as production
from review_incremental_boundary import observed_frontier_summary

DAILY_VALIDATION_RESERVE_SECONDS = 45


def daily_discovery_deadline(deadline, started):
    if deadline is None:
        return None
    reserve = min(DAILY_VALIDATION_RESERVE_SECONDS, max(0, deadline - started) / 4)
    return deadline - reserve


def run_store(context, config, task, commit, run_id, *, mode="recent", recent_limit=100, max_body_batches=4, deadline=None, verify_receipts=False):
    started = time.monotonic()
    daily_only = mode == "recent"
    key = task["key"]
    if key in probe.STORE_CONFIG:
        raise ValueError("BATCH_STORE_KEY_COLLISION")
    probe.STORE_CONFIG[key] = {"name":task["name"], "url":task["url"],
                               "tokens":(task["pair"],),
                               "registered_store":{"id":task["store_id"],"name":task["name"],
                                                   "country":task["country"]}}
    try:
        store = probe.verified_db_store(config, key)
        root = Path(os.environ["LOCALAPPDATA"])/"SVReviewMaster"
        journal_path = root/"review-source-requests.sqlite3"
        writer = pilot.SourceWriter(config,store,journal_path,commit=commit,run_id=run_id,deadline=deadline,
                                    verify_receipts=verify_receipts,defer_history=daily_only,
                                    initial_history=mode=="initial-history")
        try:
            bootstrap=mode=="bootstrap"
            if bootstrap and (writer.daily_frontier is not None or writer.baseline is not None):
                return dict(status="BOOTSTRAP_ALREADY_ESTABLISHED",observed=0,confirmed_new=0,
                            database_writes=bool(writer.recovered_operations),
                            recovered_operations=writer.recovered_operations,
                            frontier_bootstrap_status="ALREADY_ESTABLISHED",observed_frontier_saved=False,
                            historical_backlog=len(writer.journal.backlog(store['id'])),
                            historical_coverage_unknown=(writer.daily_frontier or {}).get('unknown_history',True))
            missing_frontier=daily_only and not (writer.daily_frontier or writer.baseline or writer.small_feed)
            if missing_frontier:
                return dict(status='BASELINE_REQUIRED', reason='DAILY_FRONTIER_BOOTSTRAP_REQUIRED', observed=0,
                            daily_status='NOT_CHECKED', confirmed_new=0, database_writes=bool(writer.recovered_operations))
            discovery_deadline = daily_discovery_deadline(deadline, started) if daily_only else None
            def stream(page, reviews, *, recent_verified=None, full_feed_verified=False, partial_append=False):
                incremental = mode in {"recent","bootstrap"} if recent_verified is None else recent_verified
                if bootstrap and recent_verified is not True and not full_feed_verified:
                    raise ValueError("BOOTSTRAP_NEWEST_NOT_VERIFIED")
                if full_feed_verified:
                    return writer.collect_window(page,reviews,key,recent=True,daily=daily_only,complete_feed=True)
                if daily_only and recent_verified is not True:
                    raise ValueError('DAILY_NEWEST_NOT_VERIFIED')
                state=writer.collect_window(page,reviews,key,recent=incremental, daily=daily_only,
                                            partial_append=partial_append,
                                            head_limit=pilot.MIN_OVERLAP if bootstrap else None)
                if bootstrap and state["observed"]>=pilot.MIN_OVERLAP:
                    state.update(boundary_reached=True,boundary_kind="bootstrap")
                return state
            report = probe.run_once(context,store_key=key,auto_total=True,
                scroll_mode="adaptive",maps_language="en",scale_count_budget=True,
                stream=stream,stream_recent=mode in {"recent","bootstrap"},deadline=deadline,
                stream_discovery_deadline=discovery_deadline,
                allow_stream_fallback=False,
                daily_without_frontier=daily_only and not (writer.daily_frontier or writer.baseline),
                allow_bounded_full_feed=bootstrap or writer.small_feed is not None,
                prefer_full_feed=daily_only and writer.small_feed is not None)
            small_complete=report.get('full_feed_daily_verified') is True
            complete = (not daily_only and not small_complete and not bootstrap and report.get("status")=="STREAM_CAPTURE_FINISHED"
                        and report.get("stop_reason")=="EXPECTED_TOTAL_REACHED"
                        and len(writer.observed)==report.get("expected_total_user_observed"))
            newest = probe.newest_sort_verified(report.get("newest_sort_status"))
            finished = report.get("status")=="STREAM_CAPTURE_FINISHED"
            bootstrap_ready=(bootstrap and finished and newest and len(writer.observed)==pilot.MIN_OVERLAP
                             and report.get("stop_reason")=="FRONTIER_BOOTSTRAP_HEAD_REACHED")
            unresolved = sum(h not in writer.known for h in writer.observed)
            prior_small=set((writer.small_feed or {}).get('ids',[]))
            small_new_unresolved=(len(writer.daily_holds) if daily_only else
                                  sum(h not in writer.known and h not in prior_small for h in writer.observed))
            uncertain=bool(writer.journal.pending_requests(store['id']))
            legacy_holds={'legacy_identity_ambiguous','legacy_rating_only_date_unverified','legacy_absolute_date_conflict'}
            small_seed=(bootstrap and all(h in writer.known or writer.held.get(h) in legacy_holds for h in writer.observed))
            small_ready=(small_complete and finished and not uncertain
                         and (not small_new_unresolved or (writer.small_feed is None and small_seed)))
            initial_complete=(mode=='initial-history' and complete and not unresolved and not uncertain)
            if commit and initial_complete:
                writer.journal.finish_initial_history(store['id'])
            if daily_only:
                writer.checkpoint_daily(report.get('stop_reason') or report['status'])
            progress = writer.save_progress(newest_verified=newest and not small_complete,complete=complete,
                                            finished=(bootstrap_ready or small_ready) if bootstrap else finished,
                                            small_feed_save=small_ready,
                                            daily=daily_only,
                                            publication_observation_verified=(bootstrap_ready or (small_complete and (daily_only or small_ready))
                                                or (daily_only and newest and writer.daily_candidates is not None)),
                                            bounded_stop=report.get("status")=="COLLECTION_TIME_BUDGET")
            if not progress:
                progress=dict(backfill_pass_kind='RECONCILE' if writer.backfill_previous['reconcile_next'] else 'ADVANCE',
                              deferred_historical=len(writer.deferred_seen),
                              backfill_max_observed=writer.backfill_previous['max_observed'],
                              historical_backlog=len(writer.journal.backlog(store['id'])),
                              historical_coverage_unknown=(writer.daily_frontier or {}).get('unknown_history',not complete),
                              observed_frontier_saved=False)
            reached = newest and writer.daily_candidates is not None and not small_complete
            daily_unresolved = (len(writer.daily_holds) if daily_only and writer.daily_candidates is not None else None)
            uncertain = bool(writer.journal.pending_requests(store['id']))
            daily_complete = daily_only and finished and (reached or small_complete) and daily_unresolved == 0 and not uncertain
            counts = dict(writer.outcomes)
            status = ("DRY_RUN" if not commit else
                      "DAILY_COMPLETE" if daily_complete else
                      "INITIAL_HISTORY_COMPLETE" if initial_complete else
                      "SMALL_FEED_DAILY_READY" if bootstrap and small_ready else
                      "FRONTIER_BOOTSTRAPPED" if bootstrap and progress["observed_frontier_saved"] else
                      "BOOTSTRAP_INCOMPLETE" if bootstrap else
                      "PARTIAL_APPEND_CONFIRMED" if counts.get("inserted",0) else "PARTIAL_NO_READY_ROWS")
            if not finished:
                status = report.get("status","CAPTURE_HELD")
                if not bootstrap and status=="COLLECTION_TIME_BUDGET" and writer.observed and not uncertain:
                    status="PARTIAL_APPEND_CONFIRMED" if counts.get("inserted",0) else "PARTIAL_NO_READY_ROWS"
            return dict(status=status, observed=len(writer.observed), mode=mode,
                small_full_feed_verified=small_complete,reason=report.get('reason'),
                small_observation_saved=bool(commit and small_ready),
                historical_identity_pending=unresolved if small_complete else None,
                frontier_bootstrap_status=("FULL_FEED_NO_FRONTIER" if small_complete else "ESTABLISHED" if progress["observed_frontier_saved"] else "VERIFIED_NOT_SAVED" if bootstrap_ready and not commit else "UNVERIFIED_OR_INCOMPLETE") if bootstrap else None,
                error_details=report.get("error_details"),
                effective_mode=('backfill' if mode=='initial-history' else 'small_full_feed' if small_complete
                                else 'bootstrap' if bootstrap else report.get("effective_mode",mode)),
                newest_sort_status=report.get("newest_sort_status"),
                newest_sort_evidence=report.get("newest_sort_evidence",[]),fallback_reason=report.get("fallback_reason"),
                expected=report.get("expected_total_user_observed"), confirmed_new=counts.get("inserted",0),
                outcomes=counts, database_writes='UNKNOWN' if uncertain else bool(commit and (counts or writer.recovered_operations)),
                recovered_operations=writer.recovered_operations, recovered_outcomes=dict(writer.recovered_outcomes),
                stop_reason=report.get("stop_reason"), boundary_advanced=False,
                boundary_reached=reached, outstanding_observed=unresolved,
                coverage_incomplete=not (complete or reached) or bool(unresolved),
                backlog_unknown=not complete,
                held_reasons=dict(Counter(writer.held.values())),
                daily_frontier_reached=reached, daily_status="NOT_CHECKED" if status=='BASELINE_REQUIRED' else "COMPLETED" if daily_complete else "PARTIAL",
                daily_frontier_overlap=observed_frontier_summary(writer.prior_daily_head(),writer.observed,
                    daily_boundary=writer.daily_boundary if writer.daily_boundary_kind else None),
                daily_boundary_kind=writer.daily_boundary_kind,
                partial_prefix_candidates=len(writer.partial_candidates) if writer.partial_candidates is not None else None,
                partial_prefix_unresolved=(sum(h not in writer.known for h in writer.partial_candidates)
                                           if writer.partial_candidates is not None else None),
                daily_unresolved=daily_unresolved, excluded_historical_candidates=len(writer.excluded_historical), **progress,
                elapsed_scroll_seconds=report.get("elapsed_scroll_seconds"), full_coverage_verified=False)
        finally:
            writer.journal.close()
    finally:
        probe.STORE_CONFIG.pop(key, None)


def select_store_names(tasks, names):
    if not names:
        return tasks
    if len(set(names))!=len(names):
        raise ValueError("BATCH_DUPLICATE_STORE_SELECTION")
    for name in names:
        matched=[t for t in tasks if t["name"]==name]
        if len(matched)!=1 or matched[0]["hold_reason"]:
            raise ValueError("BATCH_STORE_NAME_UNVERIFIED")
    return [t for t in tasks if t["name"] in names]


def status_for_run(task, result):
    status = result["status"]
    uncertain = result.get("database_writes")=="UNKNOWN"
    daily = status=="DAILY_COMPLETE" and result.get("daily_status")=="COMPLETED" and not uncertain
    ok = not uncertain and (daily or status in {"APPEND_CONFIRMED","INITIAL_HISTORY_COMPLETE","NO_READY_ROWS","FRONTIER_BOOTSTRAPPED","SMALL_FEED_DAILY_READY"})
    attempted = status not in {"NOT_ATTEMPTED","MAPPING_HELD","BASELINE_REQUIRED","BOOTSTRAP_ALREADY_ESTABLISHED"}
    observed = result.get("observed",0)
    return dict(store_id=task["store_id"],store_name=task["name"],country=task["country"],sv=task.get("sv",""),
                ok=ok if attempted else (False if status=="MAPPING_HELD" else None),
                collected_count=result.get("confirmed_new",0), observed_review_count=observed,
                error="" if ok else status,
                crawled_at=production.now_kst().strftime("%Y-%m-%d %H:%M:%S") if attempted else None,
                collection_status=("FAILED" if uncertain or status=="MAPPING_HELD" else
                                   "NOT_CHECKED" if not attempted else "PARTIAL" if observed else "FAILED"),
                collection_reason="WRITE_OUTCOME_UNCERTAIN" if uncertain else status,
                daily_status=("COMPLETED" if daily else "NOT_CHECKED" if not attempted or result.get("effective_mode")=="backfill"
                              else "PARTIAL" if observed else "FAILED"),
                historical_backlog=result.get("historical_backlog"),
                historical_coverage_unknown=result.get("historical_coverage_unknown",True),
                frontier_bootstrap_status=result.get("frontier_bootstrap_status"),
                small_full_feed_verified=result.get('small_full_feed_verified',False),
                small_observation_saved=result.get('small_observation_saved',False),
                historical_identity_pending=result.get('historical_identity_pending'),
                effective_mode=result.get('effective_mode'),
                observed_frontier_saved=result.get("observed_frontier_saved",False),
                write_outcome_uncertain=uncertain)


def finish_dashboard_run(run_id, registry, tasks, results, started):
    selected={t["store_id"]:r for t,r in zip(tasks,results)}
    rows=[status_for_run(t,selected.get(t["store_id"],dict(status="NOT_ATTEMPTED")))
          for t in registry]
    production.finish_crawl_run(run_id,rows,started)


def isolate_store_pages(context):
    """Keep one blank tab; release the prior store's DOM before the next store."""
    pages=list(context.pages)
    heap=0
    for page in pages:
        if not page.is_closed():
            if probe.blocked(page):
                raise RuntimeError("ACCESS_RESTRICTED_STOPPED")
            heap+=page.evaluate("() => performance.memory?.usedJSHeapSize || 0")
    context.new_page()
    for page in pages:
        if not page.is_closed():
            page.close()
    return dict(open_pages=len(context.pages),js_heap_bytes_before_cleanup=heap)




MAX_BATCH_SECONDS=12600  # 3h30m; reserve 30m for cleanup below Scheduler's 4h cap.
RECENT_STORE_SECONDS=180
BACKFILL_STORE_SECONDS=1800
SESSION_STORES=3
SESSION_SECONDS=1800


def select_resume_tasks(registry, previous, mode, backend, *, inactive_stores=()):
    """Only interrupted/failed/unattempted scope; completed bounded passes stay skipped."""
    if (not isinstance(previous,dict) or previous.get('mode')!='APPEND'
            or previous.get('capture_mode') not in {'recent','backfill','bootstrap','initial-history'} or previous.get('state') not in {'STOPPED','RUNNING','FINISHED'}
            or previous.get('backend',backend)!=backend):
        raise ValueError('RESUME_CHECKPOINT_SCOPE_INVALID')
    rows=previous.get('stores')
    if not isinstance(rows,list) or not 1<=len(rows)<=2000:
        raise ValueError('RESUME_CHECKPOINT_STORES_INVALID')
    current={t['store_id']:t for t in registry}
    inactive={r['id']:r for r in inactive_stores if r.get('is_active') is False}
    if len(inactive)!=len(inactive_stores) or set(inactive).intersection(current):
        raise ValueError('RESUME_INACTIVE_REGISTRY_INVALID')
    seen=set();selected=[];reconcile=set()
    retry={'NOT_ATTEMPTED','INTERRUPTED','STORE_EXECUTION_ERROR','BROWSER_CONNECTION_LOST','PROBE_ERROR',
           'COLLECTION_TIME_BUDGET','ACCESS_RESTRICTED_STOPPED','BASELINE_REQUIRED','BOOTSTRAP_INCOMPLETE',
           'NEWEST_SORT_ACTION_OBSERVED_ONLY','NEWEST_SORT_CONTROL_UNVERIFIED','NEWEST_SORT_OPTION_UNVERIFIED',
           'NEWEST_SORT_SELECTION_UNVERIFIED','NEWEST_SORT_BEHAVIOR_LOST','NEWEST_SORT_MENU_NOT_CLOSED',
           'SMALL_FEED_UNVERIFIED'}
    complete={'PARTIAL_APPEND_CONFIRMED','PARTIAL_NO_READY_ROWS','DAILY_COMPLETE','APPEND_CONFIRMED','INITIAL_HISTORY_COMPLETE','NO_READY_ROWS','MAPPING_HELD','FRONTIER_BOOTSTRAPPED','BOOTSTRAP_ALREADY_ESTABLISHED','SMALL_FEED_DAILY_READY'}
    for row in rows:
        sid=row.get('store_id');task=current.get(sid)
        if sid in seen:raise ValueError('RESUME_STORE_MAPPING_CHANGED')
        seen.add(sid)
        if task is None:
            retired=inactive.get(sid)
            if (retired is None or row.get('store')!=retired.get('store_name') or row.get('country')!=retired.get('country')
                    or row.get('place_pair')!=discovery.canonical_place(retired.get('google_maps_url'))):
                raise ValueError('RESUME_STORE_MAPPING_CHANGED')
            if row.get('status')!='MAPPING_HELD' or row.get('database_writes') is not False:
                raise ValueError('RESUME_DEACTIVATED_STORE_REQUIRES_RECONCILIATION')
            continue
        if (row.get('store')!=task['name']
                or row.get('country')!=task['country'] or
                (row.get('place_pair') is not None and row['place_pair']!=task['pair'])):
            raise ValueError('RESUME_STORE_MAPPING_CHANGED')
        status=row.get('status')
        if status not in retry|complete:raise ValueError('RESUME_STATUS_UNSUPPORTED')
        if status=='ACCESS_RESTRICTED_STOPPED':
            raise ValueError('RESUME_ACCESS_RESTRICTION_REQUIRES_MANUAL_REVIEW')
        if status=='BASELINE_REQUIRED' and mode not in {'backfill','bootstrap'}:
            continue
        small_bootstrap=(mode=='bootstrap' and status=='PARTIAL_NO_READY_ROWS'
                         and row.get('small_full_feed_verified') is True and row.get('daily_status')=='PARTIAL'
                         and type(row.get('daily_unresolved')) is int and row['daily_unresolved']>0)
        daily_budget_retry=(mode=='recent' and previous.get('capture_mode')=='recent'
                            and status in {'PARTIAL_NO_READY_ROWS','PARTIAL_APPEND_CONFIRMED'}
                            and row.get('daily_status')=='PARTIAL'
                            and row.get('stop_reason') in {'COLLECTION_TIME_BUDGET','DAILY_DISCOVERY_BUDGET',
                                                           'OBSERVED_FRONTIER_REACHED','SMALL_FULL_FEED_VERIFIED'})
        resolved_mapping=(mode=='bootstrap' and status=='MAPPING_HELD' and task['hold_reason'] is None
                          and row.get('reason')=='SHORT_LINK_REQUIRES_VERIFIED_CANONICAL_URL'
                          and row.get('place_pair') is None and sid==probe.VERIFIED_AYUD_SOURCE['id']
                          and task.get('url')==probe.VERIFIED_AYUD_SOURCE['canonical_url'])
        if status in retry or small_bootstrap or daily_budget_retry or resolved_mapping or row.get('database_writes')=='UNKNOWN':
            if task['hold_reason']:raise ValueError('RESUME_STORE_MAPPING_HELD')
            selected.append(task)
            if status!='NOT_ATTEMPTED' or row.get('database_writes')=='UNKNOWN':reconcile.add(sid)
    # Reconcile the interrupted store before proceeding to untouched stores.
    selected.sort(key=lambda task:task['store_id'] not in reconcile)
    return selected,reconcile


def verify_deactivated_receipts(journal_path,store_ids):
    """Read-only check; deactivation never makes a pending POST disappear."""
    if not store_ids or not journal_path.is_file():return
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(journal_path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_requests' AND type='table'").fetchone():return
        pending={row[0] for row in db.execute('SELECT DISTINCT store_id FROM source_requests WHERE result IS NULL')}
        if pending.intersection(store_ids):raise ValueError('RESUME_DEACTIVATED_STORE_PENDING_RECEIPT')


def safe_emit(prefix,value):
    try:
        print(prefix+json.dumps(value,ensure_ascii=False),flush=True)
        return None
    except OSError as exc:
        return probe.sanitized_error(exc,'stdout')


def execute_stores(pw,profile,config,tasks,results,commit,run_id,mode,checkpoint,*,
                   deadline,store_seconds,reconcile=(),clock=time.monotonic,sleep=time.sleep):
    context=None;session_started=0;session_count=0;stop=None;errors=[]
    try:
        for i,task in enumerate(tasks):
            if task['hold_reason']:continue
            if clock()>=deadline:
                stop='BATCH_TIME_BUDGET';break
            if context is None or session_count>=SESSION_STORES or clock()-session_started>=SESSION_SECONDS:
                if context is not None:
                    closing=context;context=None;closing.close()
                context=pw.chromium.launch_persistent_context(
                    user_data_dir=str(profile),channel='chrome',headless=False,
                    args=['--profile-directory=Default'],locale='en-US')
                session_started=clock();session_count=0
            started=clock()
            results[i]=dict(status='INTERRUPTED',database_writes='UNKNOWN' if commit else False)
            checkpoint('RUNNING')
            error=safe_emit('LOCAL_BATCH_STORE: ',dict(index=i+1,total=len(tasks),store=task['name']))
            if error:errors.append(error)
            try:
                result=run_store(context,config,task,commit,run_id,mode=mode,
                                 deadline=min(deadline,started+store_seconds),
                                 verify_receipts=task['store_id'] in reconcile)
            except Exception as exc:
                result=dict(status='STORE_EXECUTION_ERROR',confirmed_new=0,
                            database_writes='UNKNOWN' if commit else False,
                            error_details=probe.sanitized_error(exc,'store'))
            result.setdefault('effective_mode','backfill' if mode=='initial-history' else mode)
            result['duration_seconds']=round(clock()-started,1)
            session_count+=1
            try:result['browser_lifecycle']=isolate_store_pages(context)
            except Exception as exc:
                result['cleanup_error']=probe.sanitized_error(exc,'store_cleanup')
                result['status']='ACCESS_RESTRICTED_STOPPED' if str(exc)=='ACCESS_RESTRICTED_STOPPED' else 'BROWSER_CONNECTION_LOST'
            results[i]=result
            checkpoint('RUNNING')
            error=safe_emit('LOCAL_BATCH_RESULT: ',dict(store=task['name'],**result))
            if error:errors.append(error)
            if (result['status'] in {'ACCESS_RESTRICTED_STOPPED','BROWSER_CONNECTION_LOST'}
                    or result.get('database_writes')=='UNKNOWN'):
                stop=result['status'];break
            if i+1<len(tasks) and clock()<deadline:sleep(min(3,max(0,deadline-clock())))
    finally:
        if context is not None:
            try:context.close()
            except Exception as exc:
                errors.append(probe.sanitized_error(exc,'browser_close'))
        # Persist cleanup failures even when another exception is already unwinding.
        if errors:
            checkpoint('RUNTIME_ERRORS',errors)
            if stop is None:stop='RUNTIME_ERRORS'
    return stop


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-url", required=True)
    parser.add_argument("--country", action="append", help="Optional registered country filter")
    parser.add_argument("--store-name", action="append", help="Repeat for multiple exact registered store names")
    parser.add_argument("--limit", type=int, help="Optional number of eligible stores")
    parser.add_argument("--skip-store", action="append", default=[])
    parser.add_argument("--mode", choices=("initial-history","recent","bootstrap"), default="recent")
    parser.add_argument("--plan-only",action="store_true",help="Validate scope and exit before browser, journal recovery or database writes")
    parser.add_argument("--resume-from",type=Path,help="Resume interrupted and NOT_ATTEMPTED scope only; never overwrite parent checkpoint")
    parser.add_argument("--batch-seconds",type=int,default=MAX_BATCH_SECONDS)
    parser.add_argument("--store-seconds",type=int,help="Daily/bootstrap at most 180s; initial history at most 1800s")
    parser.add_argument("--recent-limit", type=int, default=100, help="Deprecated compatibility option; daily stopping uses verified recent overlap")
    parser.add_argument("--max-body-batches", type=int, default=4, help="Deprecated compatibility option; verified batches are streamed")
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    if args.plan_only and args.commit:parser.error("plan-only cannot commit")
    if not 60<=args.batch_seconds<=MAX_BATCH_SECONDS:
        parser.error("batch budget must be 60..12600 seconds")
    max_store_seconds=BACKFILL_STORE_SECONDS if args.mode=="initial-history" else RECENT_STORE_SECONDS
    if args.store_seconds is not None and not 1<=args.store_seconds<=max_store_seconds:
        parser.error(f"store budget must be 1..{max_store_seconds} seconds")
    if args.mode=="initial-history" and (len(args.store_name or [])!=1 or args.country or args.limit
                                         or args.skip_store or args.resume_from):
        parser.error("initial history requires one exact newly registered store name")
    if args.resume_from and (args.country or args.store_name or args.limit or args.skip_store):
        parser.error("resume scope cannot be combined with selection filters")
    batch_deadline=time.monotonic()+args.batch_seconds
    store_seconds=args.store_seconds or max_store_seconds
    if not 30 <= args.recent_limit <= 250 or not 1 <= args.max_body_batches <= 40:
        parser.error("invalid capture budget")
    if args.limit is not None and not 1 <= args.limit <= 2000:
        parser.error("invalid limit")
    if os.name != "nt":
        print("WINDOWS_ONLY")
        return 2
    if args.commit and os.environ.get("SV_REVIEW_PILOT_EXCLUSIVE") != "1":
        print("PILOT_EXCLUSIVE_WINDOW_REQUIRED")
        return 2
    config = pilot.backend_config(args.target_url)
    rows = discovery.load_active_stores(config)
    inactive_rows=discovery.load_registry_stores(config,active=False) if args.resume_from else []
    tasks = discovery.build_registered_plan(rows)
    # Keep the existing dashboard SV assignment; only aggregate logs are persisted.
    owners = {row["id"]: row.get("sv", "") for row in production.supabase_request("GET", "stores",
              query={"select":"id,sv","is_active":"eq.true","limit":"2000"}) or []}
    for task in tasks:
        task["sv"] = owners.get(task["store_id"], "")
    # Stable country/name order; immutable place and store ID checks remain.
    tasks.sort(key=lambda t:(t["country"],t["name"],t["key"]))
    countries = set(args.country or [])
    if countries - {t["country"] for t in tasks}:
        raise ValueError("BATCH_UNKNOWN_COUNTRY")
    registry = list(tasks)
    tasks = [t for t in tasks if (not countries or t["country"] in countries)
             and t["name"] not in args.skip_store]
    tasks = select_store_names(tasks,args.store_name)
    if args.store_name and args.limit:
        raise ValueError("BATCH_EXACT_SELECTION_WITH_LIMIT")
    if args.limit is not None:
        tasks = [t for t in tasks if not t["hold_reason"]][:args.limit]
    resume_meta=None;reconcile=set()
    if args.resume_from:
        raw=args.resume_from.read_bytes()
        previous=json.loads(raw.decode('utf-8-sig'))
        tasks,reconcile=select_resume_tasks(registry,previous,args.mode,config[0],inactive_stores=inactive_rows)
        deactivated=[r['store_id'] for r in previous['stores'] if r['store_id'] in {s['id'] for s in inactive_rows}]
        verify_deactivated_receipts(Path(os.environ['LOCALAPPDATA'])/'SVReviewMaster/review-source-requests.sqlite3',set(deactivated))
        resume_meta=dict(path=str(args.resume_from.resolve()),sha256=hashlib.sha256(raw).hexdigest(),
                         crawl_run_id=previous.get('crawl_run_id'),skipped=len(previous['stores'])-len(tasks),
                         deactivated_store_ids=deactivated)
    if not tasks:
        if args.resume_from:
            safe_emit("LOCAL_BATCH_RESUME: ",dict(status="NOTHING_TO_RESUME"))
            return 0
        raise ValueError("BATCH_NO_STORES")
    root = Path(os.environ["LOCALAPPDATA"])/"SVReviewMaster"
    history_journal = root/"review-source-requests.sqlite3"
    if args.plan_only:
        if args.mode=="initial-history":
            pilot.initial_history_eligible(tasks[0]["store_id"], history_journal, config[0])
        safe_emit("LOCAL_BATCH_PLAN: ",dict(mode=args.mode,resume_parent=resume_meta,
                  targets=[dict(store_id=t["store_id"],store=t["name"],mapping_hold=t["hold_reason"],
                                receipt_preflight_required=t["store_id"] in reconcile) for t in tasks],
                  receipt_reconciliation_executed=False,database_writes=False,browser_launched=False))
        return 0
    profile = root/"GoogleMapsSortProfile"
    if not (profile/"Default"/"Network"/"Cookies").is_file():
        print("DEDICATED_PROFILE_NOT_FOUND")
        return 2
    from playwright.sync_api import sync_playwright
    import msvcrt
    root.mkdir(parents=True, exist_ok=True)
    with (root/"local-review-batch.lock").open("a+b") as lock:
        lock.seek(0,2)
        if lock.tell()==0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("LOCAL_BATCH_ALREADY_RUNNING")
            return 2
        if args.resume_from and hashlib.sha256(args.resume_from.read_bytes()).hexdigest()!=resume_meta['sha256']:
            raise ValueError("RESUME_CHECKPOINT_CHANGED")
        if args.mode=="initial-history":
            pilot.initial_history_eligible(tasks[0]["store_id"], history_journal, config[0])
        probe.check_collection_deadline(batch_deadline)
        started = production.now_kst()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = root/"reports"/("append-"+stamp+"-"+uuid4().hex[:8]+".json")
        results = [dict(status="MAPPING_HELD", reason=t["hold_reason"], confirmed_new=0,
                        database_writes=False) if t["hold_reason"] else
                   dict(status="NOT_ATTEMPTED", confirmed_new=0, database_writes=False) for t in tasks]
        run_id = None
        # Every committed run gets an ID for NEW reviews. Nonselected registered
        # stores are explicitly NOT_CHECKED in the dashboard summary.
        full_scope = not (args.country or args.limit or args.skip_store or args.store_name or args.resume_from)
        if args.commit:
            run_id = production.create_crawl_run(len(registry))
        runtime_errors=[]
        def checkpoint(state,errors=None):
            if errors:runtime_errors.extend(errors)
            report = dict(report_version=3,backend=config[0],resume_parent=resume_meta,
                          budgets=dict(batch_seconds=args.batch_seconds,store_seconds=store_seconds,
                                       session_stores=SESSION_STORES,session_seconds=SESSION_SECONDS),
                          runtime_errors=runtime_errors,state=state, mode="APPEND" if args.commit else "DRY_RUN",
                          full_scope=full_scope, capture_mode=args.mode, crawl_run_id=run_id,
                          started_at=started.isoformat(),
                          stores=[dict(store_id=t["store_id"],store=t["name"],country=t["country"],place_pair=t["pair"],**r)
                                  for t,r in zip(tasks,results)])
            discovery.checkpoint(path,report)
        checkpoint("RUNNING")
        stop = None
        try:
            with sync_playwright() as pw:
                stop=execute_stores(pw,profile,config,tasks,results,args.commit,run_id,args.mode,checkpoint,
                                    deadline=batch_deadline,store_seconds=store_seconds,reconcile=reconcile)
        except BaseException as exc:
            stop="INTERRUPTED"
            runtime_errors.append(probe.sanitized_error(exc,'batch'))
            raise
        finally:
            try:
                try:
                    if run_id is not None:
                        try:finish_dashboard_run(run_id,registry,tasks,results,started)
                        except Exception as exc:
                            runtime_errors.append(probe.sanitized_error(exc,'crawl_run_finish'))
                            raise
                finally:
                    checkpoint("STOPPED" if stop or any(r["status"]=="NOT_ATTEMPTED" for r in results) else "FINISHED")
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        counts=Counter(r["status"] for r in results)
        success={"DAILY_COMPLETE","APPEND_CONFIRMED","INITIAL_HISTORY_COMPLETE","NO_READY_ROWS","FRONTIER_BOOTSTRAPPED","BOOTSTRAP_ALREADY_ESTABLISHED","SMALL_FEED_DAILY_READY"} if args.commit else {"DRY_RUN"}
        safe_emit("LOCAL_BATCH_FINAL: ",dict(stores=len(tasks),statuses=dict(counts),
                confirmed_new=sum(r.get("confirmed_new",0) for r in results),stop=stop,report=str(path)))
        return 0 if not stop and all(r["status"] in success for r in results) else 2


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        failure=probe.sanitized_error(exc,"entrypoint")
        try:
            failure_path=Path(os.environ["LOCALAPPDATA"])/"SVReviewMaster"/"reports"/("failure-"+uuid4().hex+".json")
            discovery.checkpoint(failure_path,dict(kind="LOCAL_BATCH_FAILED",error=failure))
        except Exception as persist_error:
            failure["report_persistence_error"]=probe.sanitized_error(persist_error,"failure_checkpoint")
        safe_emit("LOCAL_BATCH_FAILED: ",failure)
        raise SystemExit(2)
