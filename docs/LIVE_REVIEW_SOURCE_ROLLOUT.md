# Live writer rollout

The actual `local_review_append_batch.py` and single-store append entry point
now use `SourceWriter` in `local_review_append_pilot.py`. The source-identity
migration was reported applied before this acceptance fix, preserving all 11,071
pre-existing production reviews. This fix executes no migration or production
write. The old single-POST helper remains for existing compatibility
tests, and is no longer called by either live append entry point.

## Current daily collection policy

Use the scheduled 09:00 KST recent mode with a per-store limit of 180 seconds.
The crawler verifies the Newest action and ordering for ordinary feeds. It starts
at the newest visible review, includes unseen IDs interleaved with previous
observations and stops after a stable overlap. At least 20 IDs from the previous
30 must reappear. At least five of the older ten must match persisted source links
for this store. The visible order through the boundary is re-read before processing
candidates. Displayed totals do not determine the ordinary daily stopping point.
Previously verified small feeds use a stable full ID set after selecting Newest.
A full set must match the rechecked feed total and only IDs outside the prior set
are candidates. A tied small feed can prove coverage without proving sort order.

Do not advance an observation frontier or mark daily complete when the order or
overlap is uncertain, a recent candidate remains unresolved, or a write receipt
is pending. Individually verified candidates can still be appended within a
verified recent prefix when discovery reaches its reserve. The local journal
tracks unresolved daily candidates separately from historical backlog. IDs already
recorded in that backlog stay excluded even when they appear inside the recent
window. A candidate outside the backlog must also show an unedited publication
label whose entire conservative time range is after the preceding verified daily
observation. Candidates whose range is wholly earlier are excluded. Missing,
edited, or overlapping date evidence remains an individual daily hold. On legacy
journals without a dated reference, the next verified observation starts the
clock without guessing an earlier date or releasing unanchored candidates.
Historical reviews, backlog, and saved secondary evidence remain in place.
The daily collector neither requires nor seeds a 40-ID secondary frontier.

Historical collection is a one-time onboarding operation. For one exact newly
registered store, use the approved collector with
`--mode initial-history --store-name "<registered name>" --plan-only`
before changing `--plan-only` to `--commit`. The store must have no prior
review, source link, or collection state. The same operation may resume after
interruption until the observed feed is covered and writes are confirmed, then
further attempts are refused. Use `--mode bootstrap` to establish that store's
daily observation before routine collection. Daily mode refuses collection
when there is no existing observation or committed baseline. The earlier
`--mode backfill` examples below are historical records of prior runs.

## Database approval

For a new environment, review `migrations/20261127_review_source_append.sql` before applying it separately.
The already migrated production environment needs no additional SQL for this fix.
It adds store-scoped source links, immutable request receipts, a versioned recent
boundary, one supporting index, and the `SECURITY INVOKER` append RPC. New tables
have RLS enabled. Only `service_role` receives RPC execution and table access.
The RPC explicitly allowlists review columns and never updates/deletes reviews.
It serializes writes for a store and commits review inserts, source links, and
the receipt in one PostgREST transaction. Existing keys and review rows remain
unchanged. New review keys are derived from the immutable store/source hash.

Recheck the actual reviews column types, constraints, triggers, inherited grants,
and service-role permissions before approval. The fixture uses UUID review IDs,
numeric ratings, text review dates, nullable dates, and timestamptz capture fields.
The service credential is still privileged outside this RPC. Existing collectors
that do not use source links must not write concurrently during the rollout.
No automatic legacy rekeying or historical row enrichment takes place.

## Recovery and coverage

The user-private `%LOCALAPPDATA%\SVReviewMaster\review-source-requests.sqlite3`
contains original request payloads, including review text and author names. Keep
it outside Git, restrict access to the executing Windows account, retain it on
persistent storage, and back it up securely. It never contains the API credential
or Chrome cookies. Receipt checks happen before every replay with the same
operation ID and payload. The journal is bound to its Supabase project URL and
refuses recovery into a different project. A lost response leaves a pending local request;
the next process reconciles/replays it before collecting that store again.

During scrolling, only previously unaudited IDs have their metadata/body read.
Verified batches are persisted immediately. Restarting still opens the listing
at the top. Stored source IDs avoid repeating their body audits or insertion.
This does not provide direct restoration of a Google Maps scroll position.

`--mode recent` requires explicit Newest UI verification and stable ordered IDs.
It stops on a previously committed 30-ID boundary or a separately tracked local
observed frontier, not after 100 cards. The latter is explicitly not a committed
collection baseline or a claim of complete coverage.
Already inserted prefixes from a partial run are supported. Without a boundary,
the first recent run must reach the displayed total before bootstrap. Any missing
link, held review, unverified sort, changed order, incomplete coverage, or version
conflict preserves the previous boundary. Stores with fewer than 30 reviews scan
their full bounded feed each time and do not establish a 30-ID boundary.
Hard scan/time limits still apply and are reported as incomplete/backlog unknown.
`--recent-limit` and `--max-body-batches` are accepted as deprecated compatibility
options; they no longer decide when the live streaming writer stops.

The same SQLite journal retains outstanding historical source hashes/reasons
in `historical_backlog` and a versioned daily observation head in `daily_frontiers`.
These are local runtime tables; production schema and RPC are unchanged.
Backlog persistence and observation-head advancement occur atomically. The
initial observation head requires verified Newest, a stable ordered prefix,
at least 30 IDs, and a finished bounded scan. Partial initial coverage is marked
unknown. Subsequent heads require an exact 30-ID overlap or a full scan; a
timeout before the previous head does not discard that previous head. Unverified
sorting, failed context checks or pending write receipts cannot advance it.
Daily runs can therefore append new reviews without re-scanning the entire old
backlog. They still report PARTIAL, `historical_backlog`, and
`historical_coverage_unknown`. Separate backfill runs revisit outstanding IDs.
The database committed baseline remains blocked while local backlog exists.

Legacy text rows are linked only after a unique whitespace-normalized full-body/rating match
with a whitespace/case-normalized author. Relative date labels may drift.
Multiple matching historical rows stay held even if one current date label
matches; conflicting explicit calendar dates also stay held. Empty-body legacy
matches still require the date label to agree. The writer sends the selected
historical author/date/text as an immutable preimage to the existing RPC, which
revalidates equality against that row. This changes no historical fields and
requires no SQL update. Ambiguous legacy identities remain held. Same-author
distinct source IDs are accepted once there is no unresolved same-author legacy
row. A changed display name on an unlinked legacy record cannot be reliably
reconciled automatically. Review IDs establish identity, not completeness.

Rating-only insertion requires two stable structural checks, a rating/author
control, no customer text container, no unresolved More/original control, and no
unrecognized visible text. Hidden, blank, or changed body markup stays held.
Visible star labels on spans are accepted without requiring `role=img`.
Live Eastville DOM exposed structured details under `.RfDO5c`, including
`<b>Food:</b>`, Service and Atmosphere labels. These details and owner-response
controls are excluded from the rating-only customer-text absence check.
Hidden loading indicators do not count as an active customer-body load.
The details-only More button is associated with that observed region when
there is no customer body; owner's More buttons remain excluded.
More/original resolution requires the control to disappear, a valid scoped
body, unchanged card identity and the final body fingerprint binding. Text
length or fingerprint changes are recorded as observations, not mandatory gates.
Each held source has one primary reason: missing author/rating/audit, failed
click, unresolved More/original, unverified resolution, missing body, unverified
rating-only state, unverified customer-body scope, changed body fingerprint,
or a specific legacy/source identity conflict. Other valid sources in the same
window still persist while held sources prevent boundary advancement.
Unknown dates are stored with `review_date=NULL`, `review_date_source=unknown`
and the visible date label or `Unknown`. They do not silently disappear or become
today's date. Dashboard date-dependent analytics may exclude them.

## Tests and next gate

Run existing `local_review_offline_qa.py`, `unittest` regressions, and dashboard
tests. `test_live_source_writer.py` tests actual writer planning without a DB.
For all storage tests, start a NEW disposable local PostgreSQL/PostgREST instance,
apply `review_source_writer_fixture.sql` then the migration, insert a random
marker into `sv_writer_fixture`, and set `SV_WRITER_TEST_API` to its loopback URL,
`SV_WRITER_TEST_TOKEN` to its temporary service-role JWT, and
`SV_WRITER_TEST_MARKER` to the marker. The suite checks the marker before writing.
Never point the fixture at an existing database. The suite exercises actual RPCs,
including receipt loss and recovery in a fresh Python process.

For the already migrated project, re-run the existing Eastville single-store
append command and compare inserted/linked/held counts and primary hold reasons.
Then repeat it for deduplication. Validate rating-only structure and unknown dates
against live Maps before treating those cases as accepted live evidence.
Only approve a wider daily run after observing boundary establishment and the
next incremental run. No Google session export or access-restriction bypass is
part of this change. A browser action or displayed count alone never establishes
independently complete newest-review coverage.

## Eastville read-only acceptance evidence

Using the dedicated local profile, public GET-only store/review reads and 81
locally confirmed source receipts, the pre-fix preview reproduced 167 observed,
36 legacy ambiguity, 32 rating-only, 17 More resolution and one unresolved More.
Production review rows were equal before and after. Live DOM confirmed `.CDe7pd`
is the owner's reply, `.RfDO5c` is the structured-details region and detail scores
use B tags. Whitespace-only differences explained 13 of the 36 legacy holds;
20 had different bodies/languages and three only a prefix relationship. Those
remaining relationships are deliberately not forced into identity matches.

The widest post-fix preview observed 148 of 167: 80 already linked, 20 ready new,
13 ready legacy links, and 35 held (31 legacy ambiguity, two empty-body legacy
date uncertainty, one click failure and one missing audit). Nineteen were not
rechecked before the budget ended. A bounded retry observed only 38 after an
execution gap of 4564 seconds exhausted its budget. Therefore the final full-store
rejection count is unknown. These are acceptance proposals, not actual inserts.
Production row snapshots remained unchanged and every production write path in
the preview was disabled. No body/author/raw source IDs were exported. Database
regressions use an independent disposable PostgreSQL/PostgREST with synthetic data.


## Newest state missing from Maps

Eastville's live authenticated menu exposed four menuitemradio options with
aria-checked=false, even after Newest replaced the list. The recent streaming
path now accepts either explicit selection or NEWEST_SORT_BEHAVIOR_VERIFIED.
The latter requires all of: an ordinary click on the exact Newest option and
menu closure; either an observed pre-sort chronological inversion or the bounded
control contrast described below; a different first ID after the action; an append-stable 30-ID head over consecutive observations
after scrolling; every sampled date readable, no clear inversions and at least
three displayed-age bands with unambiguously newer/older pairs. The normal
menu reopen check must retain the same unmarked four-option structure. No
arbitrary classes or successful click returns are treated as selection proof.
Behavioral verification does not establish exact publication timestamps,
ordering within ambiguous relative-date ties or full-store completeness.

Sampling is bounded to 12 scroll rounds / 45 seconds, using normal wheel input
only. Displayed chronology is rechecked before streamed batches and final flush.
Insufficient or lost evidence falls back to bounded backfill using the caller's
unscaled round/time caps. Neither the database baseline nor the local incremental
frontier may advance in fallback. Unsorted backfill ignores overlap boundaries.
An access restriction, lost place context or unresolved open menu stops safely.
Source identity, historical backlog, insert-only RPC and recovery are unchanged.

Read-only live validation used the actual batch -> SourceWriter -> stream path
with commit=False, all backend requests disabled, public GET-only history and
81 locally confirmed source receipts. Eastville reached 167/167 observed in
102.4 scrolling seconds: pre-sort 8 readable dates / 2 clear inversions; post-sort
30 readable dates / 0 inversions / 252 clearly ordered age pairs, stable ID head.
Result: NEWEST_SORT_BEHAVIOR_VERIFIED, no production inserts or boundary
advancement, existing 163 review rows identical before/after. This is browser
execution evidence; fallback persistence and frontier guards are separately
tested with synthetic PostgreSQL/PostgREST data.

After the final fallback callback change, another fresh Chrome process passed
the same behavioral verification in the actual recent writer path. A configured
three-scroll cap stopped normally at 60/167 after 24.4 scrolling seconds with
ROUND_LIMIT, coverage_incomplete=true, backlog_unknown=true and no boundary
advancement. The 163 database rows again remained identical. Both browser runs
were dry-run acceptance only; no insertion or source-table baseline query was
performed. The previously confirmed local source receipts were a conservative
read-only substitute for privileged source-link reads, not a new production
source registry snapshot.


## 운영 전환 준비 — 매일 22:00 KST (아직 활성화 금지)

수집 엔진/RPC/프로덕션 스키마는 변경하지 않는다. 정확한 등록 매장명을
--store-name으로 여러 번 지정할 수 있다. 중복 이름, 오타, 보류 매핑은
실행 전에 거부된다. 필터 없이 실행하면 전체 등록 목록을 사용한다.

매장별 처리는 순차 실행하며 3초 간격을 둔다. 매장 종료 시 이전 페이지를
닫고 빈 탭 하나만 유지한다. 로그의 JS heap은 페이지 추정치이며 Chrome 전체
프로세스 RSS 측정은 아니다. 일반적인 매장 관측 실패는 다음 매장으로 진행한다.
접근 제한, 브라우저 단절, 미확정 쓰기는 전체 실행을 중단한다. 미확정 POST는
기존 journal과 영수증으로만 복구하고 즉시 재삽입하거나 삭제하지 않는다.
강제 종료 전후에 journal을 지우지 말고, 같은 PC/사용자/백엔드로 재실행한다.

일일 완료는 검증된 Newest + 이전 일일/DB 경계 도달 + 신규 구간 미해결 0 +
미확정 요청 0일 때만 인정한다. 이전 경계 이후의 과거 backlog가 남아 있어도
일일 완료로 표시하며 전체 역사 완전성 검증으로 격상하지 않는다.
새 구간의 보류, 정렬 미확인/backfill, cap 도달은 PARTIAL이다.

커밋 실행은 필터 유무와 관계없이 먼저 crawl_runs를 생성한다. 모든 새 리뷰의
first_seen_run_id는 이 실행 ID를 사용한다. 대시보드 stores JSON에는 필터 밖의
등록 매장도 NOT_CHECKED로 포함한다. 기존 리뷰의 first_seen_run_id는 수정하지
않는다. 실패/중단 실행도 최종 집계하며 로컬 checkpoint는 DB 집계 실패 시에도
남긴다. 비정상 종료로 DB 집계가 남지 않을 수 있으므로 로컬 보고서도 확인한다.

### Windows에서 승인 전 준비

검증된 개발 checkout에서 같은 Windows 사용자로 실행한다. 아래 작업은 이번
개발 검증 중 실행하지 않았다. 실제 backend key 입력/태스크 등록은 사용자
승인 후 로컬 PowerShell에서 수행한다.

    powershell.exe -NoProfile -File scraper/local_review_scheduler.ps1 -Action AppendPlan
    powershell.exe -NoProfile -File scraper/local_review_scheduler.ps1 -Action PrepareAppend -TargetUrl "https://PROJECT.supabase.co" -PythonPath "C:\Python\python.exe"
    powershell.exe -NoProfile -File scraper/local_review_scheduler.ps1 -Action ProtectAppendCredential
    powershell.exe -NoProfile -File scraper/local_review_scheduler.ps1 -Action RegisterAppendDisabled

PROJECT와 Python 경로는 실제 검증된 값으로 바꾼다. credential 입력은 숨김
프롬프트 한 번뿐이다. 키를 명령행, 문서, GitHub Secrets에 붙이지 않는다.
credential XML은 Windows DPAPI CurrentUser 암호화이고, 설정/로그 디렉터리 ACL은
현재 사용자와 SYSTEM만 허용한다. 런처는 비대화식으로 복호화하여 자식 Python
프로세스 환경에만 전달하고 종료 시 부모 환경을 복원한다. 메모리 내 평문과
자식 프로세스 환경 노출 위험은 남으므로 같은 사용자 계정도 보호해야 한다.
다른 PC나 사용자로 암호화 XML을 복사해서 쓰지 않는다.

로컬 파일은 LOCALAPPDATA/SVReviewMaster/append-automation 아래에 있으며
프로필과 review-source-requests.sqlite3는 기존 경로를 유지한다. 설정은 최초
approved=false, legacy_writer_disabled_confirmed=false이고 덮어쓰기를 거부한다.
태스크 XML도 Enabled=false이다. 활성화 액션은 구현하지 않았다.
비활성 태스크를 실수로 수동 실행해도 위 두 승인 값이 true가 아니면 종료 3으로
차단한다. 태스크는 InteractiveToken, LeastPrivilege, IgnoreNew를 사용하며
Python의 기존 byte-range lock이 수동 실행 간 중복도 막는다.

PC는 켜져 있고 네트워크에 연결되어 있어야 한다. 같은 Windows 사용자로
로그인한 대화형 데스크톱과 기존 Chrome 프로필 인증이 필요하다. 절전/전원 종료
상태에서 깨우지 않으며 로그인/네트워크 복구 뒤 StartWhenAvailable로 지연 실행될
수 있다. 로그아웃, 인증 만료, CAPTCHA, Google 접근 제한은 사람의 확인이 필요하다.
전용 프로필을 수동 Chrome이나 다른 태스크에서 동시에 사용하지 않는다.
작업 제한 4시간에 의해 종료되면 다음 실행이 journal에서 복구하며 직접 스크롤
위치 복원을 보장하지 않는다.

### 기존 GitHub writer 전환 순서 — 지금 실행하지 않음

1. 사용자가 새 버전과 cutover를 승인한다.
2. GitHub의 scrape-and-update workflow를 먼저 비활성화한다.
   승인 후 수동 명령 예: gh workflow disable scrape.yml --repo youngseolg-beep/google-maps-dashboard
3. 기존 실행 중인 GitHub crawl/repair가 모두 종료됐는지 확인한다.
   다른 Windows staging/collector 태스크도 같은 프로필을 쓰지 않는지 확인한다.
4. Windows 보호 저장소의 대상 프로젝트와 journal 백엔드가 일치하는지 확인한다.
5. 로컬 settings.json의 approved와 legacy_writer_disabled_confirmed를 사용자가
   확인 후 true로 바꾼다. 그 전에는 RunAppend가 쓰기를 실행할 수 없다.
6. 비활성 태스크의 22:00 KST, 사용자, Python, checkout 경로를 검토한 후에만
   Enable-ScheduledTask -TaskName "SVReviewMaster-Daily-2200-APPEND"를 실행한다.
7. 첫 실행의 daily 상태/backlog/미확정 쓰기/NEW 리뷰를 점검한다.
   문제가 생기면 새 태스크부터 비활성화하고 journal을 보존한다.
   구 writer 재활성화도 별도 승인 후 진행하며 두 writer를 겹쳐 실행하지 않는다.

이번 변경은 scrape.yml의 cron, workflow 활성 상태, 프로덕션 데이터 또는
스키마를 바꾸지 않았다. 기존 cron은 UTC 22:00 (= KST 07:00)이고 새 Windows
태스크의 KST 22:00와 다르다.

### 실제 읽기 전용 3매장 검증

동일 전용 Chrome 컨텍스트에서 매장 사이에 DOM을 해제하며 순차 실행했다.
세 매장 모두 각 3회 스크롤/60초의 관측 예산으로 제한하고 commit=False를
사용했다. 모든 privileged backend 호출을 차단했다. 공개 GET history와 로컬
확정 source 영수증을 사용했고 원본 SQLite는 읽기 전용으로 열어 임시 복제본에서
검증했다. 이는 최신 privileged source table 전체를 읽은 검증은 아니다.

- Eastville: 30/167 관측, Newest 행동 검증, OBSERVED_FRONTIER_REACHED,
  일일 완료 / 신규 구간 미해결 0. 기존 DB 200행 전후 동일.
- Ratchada: 60/195 관측, Newest 행동 검증, ROUND_LIMIT, PARTIAL.
  기존 DB 147행 전후 동일.
- Siam Discovery: 60개 관측, 정렬 근거 부족으로 bounded_backfill,
  ROUND_LIMIT, PARTIAL. 기존 DB 99행 전후 동일.

실제 신규 삽입 0, 접근 제한 없음, 매장마다 정리 후 빈 탭 1개,
페이지 heap 정리 전 약 46.7/68.2/58.2 MB였다. 이는 장시간 60매장 메모리
지속성 검증이 아니다. 원본 journal integrity_check=ok, Chrome 정상 종료,
증분 경계 갱신 0이었다. DB 저장/복구 및 crawl_runs 연동은 별도 합성
PostgreSQL/PostgREST 회귀 테스트로 검증한다.


### 이 PC의 준비 결과와 수동 설정 명령

SVReviewMaster-Daily-2200-APPEND를 현재 Windows 사용자용으로 비활성 등록했다.
StartBoundary는 KST 22:00, Interactive 로그온, Enabled=false이며,
RunAppend 직접 호출도 승인 전 gate exit 3으로 차단됨을 확인했다.
실제 backend 자격 증명 파일은 아직 없고 두 승인 플래그도 false다.
준비한 작업 디렉터리는 검증된 개발 worktree를 가리킨다.

아래 명령은 그 개발 checkout에서 실행한다. 이 PC의 PrepareAppend 및
RegisterAppendDisabled는 이미 완료했으므로 다시 실행하거나 덮어쓰지 않는다.
다른 PC에서 준비할 때만 정확한 프로젝트 URL과 Python 경로를 명시한다.

    powershell.exe -NoProfile -File .\scraper\local_review_scheduler.ps1 -Action AppendPlan
    # 다른 PC에서만:
    powershell.exe -NoProfile -File .\scraper\local_review_scheduler.ps1 -Action PrepareAppend -TargetUrl 'https://PROJECT.supabase.co' -PythonPath 'C:\PATH\python.exe'
    powershell.exe -NoProfile -File .\scraper\local_review_scheduler.ps1 -Action RegisterAppendDisabled
    # 키 소유자가 로컬 숨김 입력으로 직접 보호 저장할 때만:
    powershell.exe -NoProfile -File .\scraper\local_review_scheduler.ps1 -Action ProtectAppendCredential

settings.json 및 backend.credential.xml은 LOCALAPPDATA/SVReviewMaster/
append-automation에만 보관한다. 사용자+SYSTEM ACL로 상속을 차단하고
credential XML은 Windows DPAPI current-user 보호를 사용한다. 스케줄 실행은
같은 사용자로 비대화형 복호화한 키를 Python 자식 프로세스 환경에만 전달하며,
명령행/로그에 키를 넣지 않고 실행 후 기존 환경을 복원한다. 같은 사용자 권한의
악성 프로세스나 관리자 침해까지 방어하는 저장소는 아니다. PC/계정 변경이나
키 교체 시 소유자가 다시 설정해야 하며 Git/이메일/채팅으로 파일을 보내지 않는다.

최종 승인과 기존 writer 중단 확인 후에만, 사용자가 로컬 두 플래그를 바꾸고
Enable-ScheduledTask -TaskName 'SVReviewMaster-Daily-2200-APPEND'를 실행한다.
그 명령과 workflow disable은 이번 작업에서 실행하지 않았다.


## 운영 130 이후 보완 (읽기 전용 검증)

### 이미 시간순인 초기 표본의 Siam 정렬 확인

초기 표본의 날짜 역전이 없다는 이유만으로 Newest를 인정하지 않는다.
선택 상태가 모두 false인 기존 메뉴에서 Lowest rating을 정상 클릭하는
대조 전환을 최대 한 번 수행한다. 메뉴가 닫히고 초기 첫 ID가 바뀌며 단순
목록 확장이 아닌 다른 ID 표본이 두 번 안정적으로 관측돼야 대조로 쓴다.
그다음 Newest를 정상 선택한다. 추가 재시도 루프나 강제 클릭은 없다.

기존 역전 기반 경로는 그대로다. 시간순 대조 표본을 쓰는 추가 경로는 다음을
모두 요구한다: 전후 날짜 전부 해석 가능, Newest 30-ID 순서가 스크롤 후
연속 관측에서 유지, 날짜 역전 0, 구별 가능한 기간 3개 이상, 기존 대조
표본의 같은 위치보다 명확히 최근인 날짜가 하나 이상, 명확히 오래된 위치 0,
겹치는 ID의 날짜 불일치 0. 클릭/목록 교체/상대 날짜만으로는 통과하지 않는다.
근거 부족, 메뉴/컨텍스트 유실, 접근 제한 시 기존 backfill/안전 중단을 유지한다.
게시 시각의 절대 정밀도나 상대 날짜 동률 내부 순서까지 검증한 것은 아니다.

실제 Siam recent 배치 -> SourceWriter를 commit=False로 실행했다.
초기 8개와 Lowest 대조 10개가 모두 날짜상 시간순이어서 기존 조건에서는
ACTION_OBSERVED_ONLY였다. 최종 경로는 안정된 30개 날짜 모두 해석,
역전 0, 명확한 날짜 선후 136쌍, 대조보다 최근인 위치 7 / 오래된 위치 0,
겹치는 ID 날짜 일치를 확인해 NEWEST_SORT_BEHAVIOR_VERIFIED였다.
3회 스크롤 한도에서 60/1299 관측 후 ROUND_LIMIT/PARTIAL로 종료했다.
스크롤·stream 처리 15.0초 / 전체 53.2초, 기존 DB 559행 전후 동일,
실제 삽입 0, frontier 갱신 0이었다. 최신 privileged source table 대신
확정 로컬 영수증과 공개 GET history를 사용했으므로 persistence 완료 증거는 아니다.

### 대형 backfill의 본문 감사 진행

원격 위치 복원 기능을 만들지 않았다. Chrome은 여전히 정상 UI로 앞에서부터
스크롤하며 기존 round/time/접근 제한을 그대로 지킨다. 이미 확정된 source는
기존처럼 건너뛰고, ADVANCE pass에서는 이전 실행의 명시적 historical_backlog
본문 감사를 미뤄 새로 관측되는 ID를 먼저 처리한다. 새 ID는 이 때문에
제외되지 않는다. 미룬 ID는 backlog에 남고 일일/DB 기준선은 전진하지 않는다.

원래 SQLite journal에 backfill_progress 한 테이블로 관측 최대 개수와 pass
세대를 보관한다. 완료하거나 이전 관측 깊이를 넘지 못한 ADVANCE 다음에는
RECONCILE pass를 예약해 이전 보류를 다시 감사한다. RECONCILE 다음은 다시
ADVANCE이므로 같은 앞부분의 고비용 본문 검증만 무한 반복하지 않는다.
이 최대 개수는 진도 통계이지 coverage 증명/브라우저 커서/정렬 기준선이 아니다.
미확정 POST가 있으면 이 진도도 갱신하지 않으며 세대 충돌 시 덮어쓰지 않는다.
시간/카드 제한이나 Google 로딩 자체가 병목이면 스크롤 prefix 재방문은 남는다.

실제 제한된 Sukhumvit backfill은 38/3956 관측, 스크롤·처리 22.5초,
ROUND_LIMIT/PARTIAL, 기존 DB 221행 전후 동일, 삽입 0이었다.
이 매장의 임시 journal에는 이전 backlog가 없어 deferred=0이었다.
실제 Siam의 수정 전 검증 fallback에서는 과거 9개를 미뤘다.
반복 실행으로 새 tail을 먼저 삽입하고, 정체 뒤 보류를 재감사하는 전체 과정은
합성 PostgreSQL/PostgREST의 실제 SourceWriter 테스트로 별도 확인했다.
라이브 대형 매장의 전체 backfill 완료나 직접 스크롤 재개를 입증한 것은 아니다.

### 몽골 canonical 제안과 레거시 검토

MONGOLIA_MAPPING_PROPOSAL.json은 제안 파일일 뿐 collector나 DB에 자동 적용하지
않는다. 등록된 단축 링크 7개를 각각 새 Chrome 탭에서 열어 URL/업체명/주소가
5초 이상 뒤 안정화되는지 확인했다. 고유 listing은 6개다.
Ayud는 일시적으로 다른 place pair를 노출한 뒤 최종적으로 Naadam의
0x5d969326f6301cef:0x90899d73cbacfe34 / g/11lcd8y4gc로 이동했다.
따라서 Ayud는 HELD_REDIRECTS_TO_NAADAM이며 transient ID를 승인하지 않는다.
다른 6개도 제안 검토/승인 전에는 프로덕션 단축 링크를 바꾸지 않는다.

현재 공개 GET로 보이는 11,689행을 실제 legacy_duplicate_candidates 함수로
검토했다. 같은 매장/정규화 작성자/평점/비어 있지 않은 정규화 본문의
완전 일치 그룹은 0, 40자 이상 본문 접두 관계는 178쌍, 그중 같은 raw date는
16쌍, 빈 본문의 동일 작성자/평점 복수 그룹은 0이었다.
접두 관계나 같은 상대 날짜는 identity 증명이 아니며 자동 연결·병합·삭제에
사용하지 않는다. 이 함수는 입력을 바꾸지 않고 집계만 반환한다.
RLS로 보이는 행의 비트랜잭션 조회 결과이며 숨겨진 행까지의 완전성 증명은 아니다.

이번 검증은 모든 backend 쓰기를 차단하고 원본 journal은 읽기 전용으로 열어
임시 복제본을 사용했다. Chrome은 정상 종료됐고 원본 integrity_check=ok였다.
스케줄러는 비활성 상태를 유지하며 기존 GitHub writer/main/프로덕션 스키마와
리뷰/연결 기록에는 어떤 변경도 하지 않았다.


## 실행 133 중단 조사와 제한된 재개

### 확인된 증거 / 확인할 수 없는 원인

원본 checkpoint는 LOCALAPPDATA/SVReviewMaster/reports/
append-20261130T005027Z-00f77a55.json이며 STOPPED, capture_mode=recent,
crawl_run_id=133이었다. PARTIAL_APPEND_CONFIRMED 22, STORE_EXECUTION_ERROR 1,
NOT_ATTEMPTED 34, MAPPING_HELD 3이다. Yogyakarta 내부 error_type은
OperationalError, database_writes=UNKNOWN, 매장 처리 811.1초였다.
최종 OSError에는 메시지/errno/발생 위치가 저장되지 않아 정확한 원인은
복구할 수 없다. 조사 시간대의 Windows Application 이벤트 279개는 읽었지만
Python/Chrome Application Error 또는 Windows Error Reporting 일치는 0이었다.
System 이벤트 43개도 읽었고 관련 항목은 NTFS 98(12:42)과
Kernel-Power 566(18:31) 두 정보 수준 이벤트뿐이었다. 이들이 종료 원인이라는
증거는 없다. 별도 collector 로그 파일도 찾지 못했다. 디스크/메모리/네트워크/Google 중
하나가 원인이라고 단정하지 않는다.

전체 42,139초는 11시간 42분 19초다. 기존 배치에는 전체 deadline이 없었고
recent 정렬 미확인 시 큰 historical backfill이 자동 시작될 수 있었다.
PT4H는 Windows 태스크의 설정이며 CLI 배치 자체의 제한은 아니었다.
이는 과도한 실행 시간의 확인된 설계 문제이지 OSError 원인 증명은 아니다.

### Yogyakarta 영수증 대조 결과 — 재전송하지 않음

원본 SQLite는 mode=ro로 열어 integrity_check=ok를 확인했다.
전체 source_requests 2,420개, 미확정 result=NULL 0, local frontier 19개였다.
Yogyakarta 요청 76개는 원격 receipt 76개의 요청/결과 digest와 모두 일치했다.
이 매장의 전체 확정 영수증 outcome은 inserted 684, linked_legacy 43이었다.
현재 재전송할 pending 요청은 0이며, 이번 조사에서 어떤 RPC도 호출하지 않았다.
원래 run 133의 리뷰/영수증/연결/first_seen_run_id는 그대로다.

향후 resume의 중단 매장은 먼저 모든 로컬 요청을 원격 receipt와 비교한다.
receipt가 있으면 전체 JSON 요청/결과 일치를 확인하고 필요한 로컬 확인만 수행한다.
확정됐던 receipt가 사라지거나 내용이 다르면 중단한다. 미확정 요청에 receipt가
아직 없는 경우에만 기존 recover()의 GET 재확인 -> 같은 operation_id/원본 payload
재생 경로를 사용한다. 네트워크 오류/비정상 응답을 receipt 부재로 간주하지 않는다.
이 재생은 사용자가 명시적으로 --commit 재개를 실행했을 때만 가능하다.

### 재개 범위와 명령 (이번 작업에서 수집 실행하지 않음)

현재 실제 checkpoint와 등록 목록으로 select_resume_tasks를 읽기 전용 검증했다.
선택 35개, 첫 매장 Yogyakarta, receipt preflight 1개,
미시도 34개 포함, 완료된 부분 수집 22개와 보류 3개 제외였다.

    $checkpoint = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261130T005027Z-00f77a55.json'
    # scope 확인만: 브라우저/복구/쓰기 없이 종료. 기존 backend 설정을 사용한다.
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --mode backfill --resume-from $checkpoint --plan-only
    # 승인된 별도 historical 재개 작업에서만:
    $env:SV_REVIEW_PILOT_EXCLUSIVE = '1'
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --mode backfill --resume-from $checkpoint --batch-seconds 12600 --store-seconds 1800 --commit

키를 위 명령행에 넣거나 채팅으로 전달하지 않는다. 기존 승인된 로컬 backend
설정을 사용한다. --plan-only는 영수증 대조를 실행하지 않았음을 명시해 출력한다.
실제 receipt preflight는 commit/dry-run store 초기화에서 쓰기보다 먼저 수행된다.

재개는 새 checkpoint와 새 crawl_run을 만든다. 부모 파일은 덮어쓰지 않으며
경로/SHA256/원래 실행 ID를 로컬 lineage로 기록한다. 같은 batch lock을 획득한
뒤에도 부모 SHA가 동일한지 재확인한다. 이 SHA는 변조 방지 서명이 아니다.
현재 UUID/매장명/국가 및 있으면 place pair를 검증하고 변경되면 중단한다.
구 checkpoint에는 place pair가 없으므로 원래 URL을 완전히 대조할 수는 없지만
수집 직전 기존 verified_db_store가 현재 UUID와 listing identity를 재검증한다.

완료된 bounded PARTIAL 결과도 이번 resume에서는 재실행하지 않는다. 더 오래된
backlog를 계속 처리하려면 나중에 해당 매장을 명시적으로 backfill 선택한다.
접근 제한으로 중단된 report는 사람의 확인 없이 resume할 수 없다.
후속 시간 예산 중단 시 새 report를 --resume-from으로 사용하며 원본 133은 보존한다.

### Daily / historical 작업 분리와 시간 제한

- 기본 mode는 recent이다. Scheduler RunAppend는 recent + batch 12600초 +
  store 180초만 전달한다. local frontier/DB baseline이 없으면 BASELINE_REQUIRED /
  NOT_CHECKED로 남기고 historical bootstrap을 자동 시작하지 않는다.
- Daily에서 정렬이 불명확해도 자동 backfill하지 않는다. source identity,
  Newest 검증, receipt/recovery, backlog 저장 및 committed baseline 조건은 유지한다.
- Historical은 명시적인 --mode backfill 수동 작업이다. 자동 트리거를 추가하지
  않았으며 기본 store 1800초, batch 12600초다. 새 스케줄 작업은 만들지 않았다.
- 메타데이터 읽기/스트리밍/본문 감사/POST 전 deadline을 확인한다.
  이미 진행 중인 bounded I/O는 timeout까지 끝날 수 있으므로 4시간 중 30분을
  cleanup/보고 여유로 남긴다. 이는 모든 OS hang을 강제로 종료하는 watchdog이
  아니며 Windows 태스크의 PT4H 최종 제한은 그대로다.
- 최대 3매장 또는 1800초마다 같은 전용 프로필로 Chrome context를 정상 재시작한다.
  authentication profile을 복사/내보내지 않는다. 원래 batch OS lock은 유지한다.
- 한 매장의 정상 시간 한도 종료는 observed/confirmed 결과와 backlog를 보존하는
  PARTIAL bounded pass다. frontier는 전진하지 않는다. backfill 진도 통계만
  pending 요청이 없을 때 기록할 수 있다. 미확정 쓰기는 여전히 전체 실행을 중단한다.

### 앞으로 남기는 오류 정보와 checkpoint

오류 JSON은 단계, exception class, errno/winerror, SQLite code/name,
제한된 file/function/line stack을 남긴다. 예외 메시지/SQL/HTTP URL/키/본문/작성자는
저장하지 않는다. 알려진 SQLite 고정 문구 몇 개만 allowlist로 기록한다.
store 오류와 browser close/최종 crawl_runs 오류를 별도로 보존해 후속 오류가
원래 오류를 가리지 않게 한다. stdout가 끊겨도 가능한 한 로컬 checkpoint를 남긴다.
최상위 실패는 reports/failure-<random>.json에도 sanitized 정보 저장을 시도한다.
디스크 자체가 쓰기 불능이면 이 보조 기록도 실패할 수 있다.

checkpoint는 flush/fsync 후 atomic replace한다. 일시적인 PermissionError에는
최대 3회만 파일 교체를 재시도하고, disk-full 등 다른 OSError는 숨기지 않는다.
교체 실패 시 기존 checkpoint를 지키며 영수증은 별도로 보존한다.
이전 파일이 최신 완료 정보를 담지 못한 경우 재관측 자체를 완전히 피할 수는
없지만, 기존 source ID/RPC/영수증이 재삽입과 데이터 변경을 막는다.

### 태국 매핑 보류의 정확한 이유

- Saemaeul Bangkok Siam: c7443830-3972-4f58-adaf-2fae1c3617f9
- Saemaeul Thailand: 6e9182c4-c11f-491a-a31f-b479da744649
- 두 URL 모두 0x30e29f07225ca6c7:0x5f5dc0b64eff0693 /
  g/11rghd7fwy를 가리킨다. 따라서 둘 다 DUPLICATE_PLACE_MAPPING이다.
  어느 store를 대표로 유지할지 프로덕션 registry 승인이 필요하며 이번에는
  URL/활성 상태/기존 리뷰를 수정하지 않았다.
- 세 번째 보류는 Mongolian Saemaeul Ayud의
  SHORT_LINK_REQUIRES_VERIFIED_CANONICAL_URL이다. 기존 제안의 Naadam
  리디렉션 문제도 별도 승인 없이는 자동 적용하지 않는다.

이번 작업은 생산 수집, 원격 POST/PATCH/RPC, schema 변경, main 변경 또는
스케줄러 활성화를 실행하지 않았다. 복구/중단/재개/시간 제한/원자성 검증의
쓰기 테스트는 격리 PostgreSQL/PostgREST의 합성 데이터로만 실행한다.


격리 검증 결과: 전체 Python 회귀 154개 중 Windows에서 116개가 통과했고
DB 전용 38개는 임시 PostgreSQL/PostgREST에서 통과했다. 대상 writer suite는
65개이며 Windows 전용/Node/DB 조건을 나눠 모두 실행했다.
새 테스트는 부모 checkpoint 선택/변경 검증, 완료/보류 제외, 세션 회전,
미시도 보존, KeyboardInterrupt와 cleanup 오류, 민감 정보 없는 errno 기록,
파일 교체 재시도/실패 시 이전 파일 보존, 응답 유실 receipt-only 복구,
확정 receipt 누락 차단, deadline 후 POST 차단, daily bootstrap 분리,
bounded backfill 진도만 저장하고 frontier는 유지하는 경로를 포함한다.
기존 dashboard 9개와 실제 합성 crawl_runs -> dashboard 연동, 오프라인 QA,
Python 45파일 및 PowerShell 문법, git diff --check도 통과했다.
프로덕션 35매장 재개 실행 자체는 하지 않았다.



## 명시적 daily frontier bootstrap — 프로덕션 수집 미실행

일일 recent와 historical backfill 사이에 --mode bootstrap을 추가했다.
아래는 향후 승인된 실행을 위한 절차이며 이번 개발 작업에서는 실행하지 않았다.

    $checkpoint = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261130T005027Z-00f77a55.json'
    # 같은 원본 checkpoint의 35개 매장 범위만 확인. 브라우저·복구·쓰기 없음.
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --resume-from $checkpoint --mode bootstrap --plan-only
    # 별도 승인된 실행에서만:
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --resume-from $checkpoint --mode bootstrap --batch-seconds 12600 --store-seconds 180 --commit
    # bootstrap 후 같은 원본 133 checkpoint의 35개 매장으로 일일 증분 실행:
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --resume-from $checkpoint --mode recent --batch-seconds 12600 --store-seconds 180 --commit

기존 로컬 backend 설정과 SV_REVIEW_PILOT_EXCLUSIVE=1이 필요하다.
키는 명령행에 넣지 않는다. 스케줄러는 여전히 recent 전용이고 비활성 상태다.
bootstrap을 자동 예약하거나 daily에서 암묵적으로 시작하지 않는다.

동작:
- 기존 receipt preflight/recovery를 먼저 수행한다.
- local frontier 또는 DB baseline이 있으면 BOOTSTRAP_ALREADY_ESTABLISHED로
  반환하며 브라우저 재수집이나 frontier 덮어쓰기를 하지 않는다.
- 기존 Newest UI/행동 검증을 반드시 통과해야 하며 backfill fallback은 금지한다.
- 기존 MIN_OVERLAP=30을 재사용한다. DOM에 35개 이상이 로드됐어도 첫 30개 ID만
  본문 감사·저장 대상으로 삼고 FRONTIER_BOOTSTRAP_HEAD_REACHED에서 멈춘다.
  최종 flush에서도 같은 순서를 재확인한다.
- 검증된 Newest, 안정적인 30개 ID, 정상 bootstrap 종료, pending request 없음이
  모두 충족될 때만 기존 SQLite daily_frontiers에 local observation frontier를 저장한다.
- 성공 상태는 FRONTIER_BOOTSTRAPPED다. historical_coverage_unknown=true,
  coverage_incomplete=true, full_coverage_verified=false로 과거 범위 미확인을 유지한다.
  기존 backlog는 삭제하지 않는다.
- bootstrap에서는 DB committed baseline의 finish RPC를 호출하지 않는다.
  과거 전체 수집 완료와 별개인 local observation frontier이며 기존 insert-only RPC와
  source identity는 그대로다.
- 정렬 미확인, 29개 이하, 시간 초과, ID 순서 변경, 미확정 POST에서는 frontier를
  만들지 않는다. 30개 미만 매장의 head를 임의로 줄이지 않고 증거 부족으로 보류한다.
- bootstrap --resume-from은 성공한 bootstrap 매장을 제외한다. 후속 daily는 위의
  원본 133 checkpoint 또는 명시적 일일 대상을 사용한다. bootstrap 결과 report를
  resume하면 해당 bootstrap에서 아직 끝나지 않은 매장만 선택된다.
- 원본 133의 35개 매장 선택, 완료 22개/보류 3개 제외, 세션 회전, 실행 예산,
  checkpoint lineage와 receipt 안전 조건은 유지한다. BASELINE_REQUIRED의 reason은
  DAILY_FRONTIER_BOOTSTRAP_REQUIRED이며 historical 완료를 요구하는 뜻이 아니다.

격리 테스트는 실제 run_store -> stream -> SourceWriter -> PostgreSQL/PostgREST를 사용한다.
35개 DOM에서도 첫 30개만 감사하며 과거 backlog와 head 안의 미해결 1개를 남긴 채
local frontier를 만든다. 새로운 SourceWriter 세션에서 신규 5개+이전 head를 처리해
5개만 삽입하고 DAILY_COMPLETE가 되는지 확인한다. 과거 backlog와 미확인 범위는
남고 DB baseline은 생성되지 않아야 한다.
정렬 미확인·29개 표본·시간 초과·POST 응답 유실·idempotent retry·기존 head 재수집
차단도 검증한다. 브라우저 UI는 mock이며 실제 라이브 bootstrap 실행 증거는 아니다.

## Run 135 이후 소규모 daily와 실패 매장 재개

Run 135 로컬 보고서: 기존 frontier 19 + 신규 frontier 26 = 45, 정렬 미확인 12,
mapping-held 3. 이 보고서의 실패 상태는 모두 NEWEST_SORT_ACTION_OBSERVED_ONLY다.
실패한 정렬 상태만 명시적으로 재개 대상으로 허용하고, 성공한 45개와 mapping-held는
bootstrap 재개에서 제외한다. ACCESS_RESTRICTED_STOPPED는 자동 재개하지 않는다.

- 30개 표본에서 날짜가 구분되지 않으면 정상 UI 스크롤로 최대 90개까지만 확인한다.
  기존 30개 frontier 크기, 안정적인 ID 순서, 정렬 전후 구분되는 변화, 날짜 역전 없음,
  최소 3개 날짜 구간이라는 조건은 유지한다. 동률 안의 정확한 게시 순서를 주장하지 않는다.
- 정렬 직후 일시적인 빈 카드에는 제한된 대기만 적용한다. 중복 ID, 순서 변경, 알 수 없는
  날짜, 접근 제한은 성공 근거가 아니다. 안정적인 대조 피드 확인도 한 번만 추가 대기한다.
- UI 총수가 1~29인 매장은 매일 전체 visible feed를 확인한다. 재확인한 UI 총수,
  누적 ID 수, DOM 전체의 고유 ID 수가 정확히 같고, 두 번의 ID 읽기가 동일하며,
  동일 매장/Reviews 문맥과 본문 감사 이후에도 ID/총수가 유지되어야만 처리한다.
  이 경로는 Newest 미확인을 성공으로 바꾸지 않으며 짧은 frontier나 DB baseline을
  생성하지 않는다. small_full_feed_verified와 effective_mode=small_full_feed로 구분한다.
  미해결 저장 후보나 불확실한 요청이 있으면 daily 완료를 선언하지 않는다.
- 전체 visible feed 확인은 과거 전체 범위나 삭제된 리뷰까지 보장하지 않는다.
  historical_coverage_unknown과 기존 backlog는 보존한다. 30개 이상이 된 매장은
  전체 소규모 피드 경로에서 제외되어 명시적 bootstrap이 다시 필요하다.

향후 별도 승인된 프로덕션 재개 전 준비 명령:

    $checkpoint135 = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261201T010304Z-dde5476a.json'
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --resume-from $checkpoint135 --mode bootstrap --plan-only

계획에는 실패 12개만 있어야 한다. 완료 45개를 bootstrap 재실행하지 않는다.
최종 일일 acceptance 대상은 mapping-held인 Saemaeul Ayud / Saemaeul Bangkok Siam /
Saemaeul Thailand를 제외한 57개이며, 아래는 계획 확인만 수행한다:

    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --mode recent --skip-store 'Saemaeul Ayud' --skip-store 'Saemaeul Bangkok Siam' --skip-store 'Saemaeul Thailand' --plan-only

실제 --commit 실행은 별도 승인 후에만 한다. acceptance에서는 frontier 도달과
small_full_feed_verified를 구별하고, 정렬 실패/미해결 prefix/불확실한 receipt를 별도로
보고한다. 기존 DB 행 보존, source ID 중복 삽입 없음, NEW first_seen_run_id 유지,
frontier 진전의 검증 증거와 backlog 보존을 확인한다. 3.5시간 배치/매장별 제한,
3매장·30분 세션 회전, receipt 복구와 SQLite journal은 그대로 사용한다.
스케줄러는 계속 비활성이며 이 문서는 실행 또는 활성화 승인이 아니다.

실제 로컬 읽기 전용 검증과 합성 저장 테스트는 별개다. 실패한 12개만 검증했고,
프로덕션 writer/RPC는 호출하지 않았다. 날짜 표본 확장으로 Bornga Melbourne은
60개(명확한 역전 0), Paik's Noodle Glen Waverley는 50개(0), Paik's Noodle Sila는
40개(0)의 구분되는 날짜/안정적 ID 증거를 확보하여 30-ID bootstrap 지점까지 도달했다.
Charn At The Avenue도 대조 표본 안정화 후 Newest 행동 검증과 30-ID 지점을 통과했다.
이는 local frontier를 실제로 저장했다는 뜻이 아니다. 소규모 전체 피드는 Sihanoukville
16/16, UG Emart (2nd) 4/4, Saemaeul Sila 2/2가 확인됐다. 이 셋의 Newest는 여전히
명시적으로 미확인이며 순서 증거 대신 전체 visible 집합 확인 경로를 사용했다.

아직 차단된 매장의 부족한 증거: Caulfield Village /
The Mall Lifestore Bangkae는 구분되는 정렬 대조 증거, Melbourne CBD는 제한 시간 내
구분되는 날짜 구간, Dunnan Store / Taipei는 정렬 후 유효한 카드 ID 표본이다.
Google 내부 원인이나 모든 리뷰의 절대 게시 순서는 확인하지 못했다.
이 매장들을 성공으로 바꾸거나 더 깊은 historical 수집으로 전환하지 않는다.
따라서 57개 전체 일일 acceptance는 아직 미완료이며, 추가 프로덕션 실행은 하지 않았다.

격리 PostgreSQL/PostgREST 77개 테스트 중 73 통과·4 환경별 건너뜀, Windows Python
166개 중 122 통과·44 DB fixture 전용 건너뜀, dashboard 9개 통과, 오프라인 QA와
45 Python 파일 문법 및 git diff --check 통과. 합성 실제 writer에서 소규모 bootstrap 후
daily 신규 1개 삽입, 재실행 0개 삽입·0회 원격 쓰기, 기존 행 보존·짧은 frontier 없음,
미해결 후보의 daily 완료 차단을 확인했다. 기존 응답 유실·receipt 복구 테스트도 유지했다.

## Run 136/137 — 남은 10개 매장 처리와 승인 게이트

Run 136: bootstrap 12개 중 frontier 4개, bounded-full-feed 준비 1개, 정렬 미확인 5개,
legacy 미해결 small feed 2개. Run 137: DAILY_COMPLETE 50 / BASELINE_REQUIRED 5 /
PARTIAL_NO_READY_ROWS 2 / MAPPING_HELD 3. 당시 로컬 ordered frontier는 49개이며
50번째 일일 성공은 full-feed 경로다. 이 작업은 성공 50개를 재수집하지 않았다.

### 근거에 따른 수집 수정

- Caulfield: 실제 표시 `a year ago / 2 years ago / 3 years ago`.
  Melbourne CBD: `a month ago / 2 months ago / 3 months ago`.
  n±1 오차 구간만 비교하면 서로 겹쳐서 숫자 순서까지 잃고 있었다.
  같은 단위의 표시 숫자 순서/역전을 추가로 검사한다. 절대 게시 시간을 추정하지 않으며,
  기존 UI 전후의 구분되는 변화·안정적인 고유 ID·3개 날짜 구간·역전 없음은 유지한다.
- Dunnan/Taipei: Newest 클릭 직후 전역 카드 ID가 실제로 0개였다. 메뉴 재확인이나
  Escape 이전부터 발생하므로 selector 중복이나 Escape 원인으로 추정하지 않는다.
  실제 summary pane은 Dunnan 686/853px, Taipei 686/777px(viewport/scrollHeight)이었고,
  기존 정상 600px wheel 1회와 추가 대기 뒤 10개 카드가 나타났다.
  기존 reveal_initial_cards를 정렬 후 최대 3회 재사용한다. canvas/문맥 검증과 기존
  12-round/45초 정렬 예산을 유지하며 반복 Sort 클릭, selector 교체, 강제 클릭은 없다.
- Bangkae: 초기 50개가 모두 `a year ago`였다. 이를 Newest 검증 성공으로 바꾸지 않는다.
  기존 250개 본문 감사 한도 안에서만 전체 visible feed 대안을 허용한다.
  batch의 기존 ordered frontier 매장은 이 새 대안으로 전환하지 않는다. 명시적 bootstrap,
  frontier 없는 매장, 또는 기존 full-feed observation 매장으로 적용 범위를 제한한다.
  동률 표본에서 불필요한 정렬 표본 재시도 대신 전체 ID 집합을 검증한다.
  보존되는 DOM일 때만 bounded full-feed의 정상 wheel을 4 viewport(최대 3600px)로
  적용한다. 일반 daily/frontier wheel은 그대로이며 1800ms 대기·180초 매장 예산도 유지한다.
  ID 누락/중복/DOM 재활용/총수 변경/불완전 피드이면 전체 피드 성공은 금지한다.
  최종 실제 run_once 읽기 전용 검증: 125/125, 97.9초, SMALL_FULL_FEED_VERIFIED.
- 기존 1~29 경로를 위의 bounded 1~250 전체 피드 경로로 일반화했다. 충분히 검증된
  Newest가 있으면 기존 30-ID bootstrap을 우선 사용한다. 전체 피드 전략은 Newest나
  과거 전체 범위를 보장하지 않고 ordered frontier / DB baseline을 만들지 않는다.

### 소규모 legacy backlog와 신규 일일 관측의 분리

Sihanoukville의 16개, Sila의 2개를 실제 본문 감사한 결과 acceptance 거절은 0개였다.
미해결은 Sihanoukville의 legacy body 불일치 4개와 rating-only 날짜 변화 1개,
Sila의 legacy body 불일치 2개다. 현재 원문 길이와 저장된 본문 길이/해시가 다르며,
과거 번역이나 편집 중 무엇이 원인인지는 확인하지 못했다. 이름·별점만으로 강제 연결하지 않는다.
rating-only 11 months -> a year 역시 동일 리뷰의 독립적인 증거로 취급하지 않는다.

기존 private SQLite journal에 small_feed_observations(store_id,generation,ids)를
CREATE IF NOT EXISTS로 추가한다. 1~250개의 검증된 전체 ID 집합(해시)만 저장하며
짧은 ordered frontier나 DB 커밋 baseline이 아니다. 기존 테이블/receipt는 바꾸지 않는다.
이 로컬 테이블은 다음 승인된 실행에서 생성되며, 이번 읽기 전용 검증에서는 실제
운영 journal을 열어 생성하거나 변경하지 않았다. Supabase migration은 필요 없다.

명시적 bootstrap에서 본문/metadata가 검증됐고 legacy identity만 모호한 관측은
backlog를 그대로 남긴 채 observation set을 seed할 수 있다. 이후 daily는 전체 피드를
다시 확인하고, 이전 set에 없던 ID의 미확정 저장만 daily 완료를 막는다. 과거 보류 ID도
매번 정상 acceptance 경로를 거치므로 해결 기회를 잃지 않는다.
새로운 미해결 ID, 불완전 snapshot, 미확정 POST/receipt는 observation set 진전을 막는다.
generation CAS와 backlog 기록은 한 SQLite transaction이며 pending 요청을 재검사한다.
손상된 set은 사용하지 않는다. body/metadata 거절은 최초 bootstrap seed도 막는다.
과거 7개는 삭제·이동·병합·재키잉하지 않으며 historical_identity_pending으로 명시한다.

### 매핑 — 적용하지 않은 승인용 제안

RUN137_MAPPING_CORRECTION_PROPOSAL.json에 공개 listing 이름/주소/canonical URL,
production SELECT에서 확인한 UUID/기존 URL, 승인 필요 사항을 기록했다.

- Ayud의 등록 URL과 사용자 URL 모두 현재 Naadam의 Saemaeul Sikdang Mongolia,
  WW36+4WX, HUD - 15 khoroo, Ulaanbaatar 17011로 안정적으로 이동했다.
  별도 Ayud 매장이 없는 것으로 단정하지 않는다. 별도 listing을 받거나 alias임을
  승인하기 전까지 계속 보류한다. Naadam URL로 자동 교체하면 중복 수집이 된다.
- Bangkok Siam / Thailand의 두 production URL은 같은 pair/entity/좌표를 가리킨다.
  해당 CID의 실제 공개 listing은 Saemaeul - Central World, Central World 7th Floor,
  B728, Ratchadamri Rd, Pathum Wan, Bangkok 10330이다. 두 레코드가 구성상 같은
  물리 listing을 가리키는 것은 확인됐지만, 원래 의도한 지점도 같은지는 사업 확인이 필요하다.
  Siam 명칭 수정 및 Thailand alias/별도 지점 여부를 승인받기 전에는 활성 상태나 URL을
  수정하지 않는다. 기존 리뷰를 대표 UUID로 옮기거나 양쪽에 동일 피드를 삽입하지 않는다.

### 다음 controlled acceptance — 이번에는 실행하지 않음

    $checkpoint137 = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261201T022620Z-027eee6a.json'
    python -B scraper/local_review_append_batch.py --target-url https://fourqytbdjxlpwzgvphy.supabase.co --resume-from $checkpoint137 --mode bootstrap --plan-only

실제 로컬 checkpoint 선택 검사에서 미완료 7개, receipt preflight 7개, 성공 50개 제외,
mapping-held 3개 제외를 확인했다. PARTIAL_NO_READY_ROWS를 전부 재실행하지 않고,
전체 피드 확인 + daily 미해결이 있는 매장만 명시적 bootstrap으로 재개한다.
별도 승인 후 이 7개 bootstrap을 먼저 수행하고 같은 7개 exact --store-name 대상으로
recent acceptance를 한다. --resume-from daily 모드로 small bootstrap을 암묵 수행하지 않는다.

매핑 승인 후 최종 all-store acceptance는 승인된 모든 실제 지점을 포함해야 한다.
등록 60개를 임의로 57개로 간주하거나 alias 승인을 받지 않고 제외해 성공률을 올리지 않는다.
합격 조건: 모든 legitimate source의 DAILY_COMPLETE, 새 ID에 대한 확정 insert/기존 source
receipt, pending 0, 기존 리뷰 불변, historical backlog 유지, 적절한 frontier 또는 검증된
전체 집합, NEW first_seen_run_id 호환성. 실제 신규 insert가 0개일 수는 있다.
이 작업에서는 Supabase SELECT와 읽기 전용 브라우저만 사용했고, 프로덕션 write,
전체 production crawl, scheduler 활성화, legacy workflow 변경은 하지 않았다.

최종 읽기 전용 browser 결과: Caulfield 30-ID / 25.2초, Melbourne CBD 30-ID / 29.4초,
Dunnan 30-ID / 25.9초, Taipei 30-ID / 27.9초가 Newest 행동 검증을 통과했다.
Taiwan 최종 두 실행은 diagnostic override 없이 실제 run_once 경로를 사용했다.
Bangkae는 Newest 미확인을 유지한 채 실제 run_once에서 125/125 전체 visible 집합을
97.9초에 확인했다. 이는 실제 body 125개 저장 성공이나 전체 역사 보장을 뜻하지 않는다.
Sihanoukville 16개와 Sila 2개의 실제 본문 acceptance 거절은 0개이며, identity 보류
5+2개는 그대로 남긴다. 해당 매장의 bootstrap 후 일일 신규 삽입/무변경 재실행은
실제 SourceWriter와 격리 PostgreSQL/PostgREST의 합성 데이터로 검증했다.
이번 작업은 production bootstrap/insert나 실제 60매장 acceptance 실행이 아니다.

최종 회귀: Windows Python 174개 중 127 통과·47 DB fixture 전용 건너뜀,
격리 writer/PostgreSQL/PostgREST 85개 중 81 통과·4 환경별 건너뜀, dashboard 9개 통과.
실제 합성 crawl_runs -> dashboard 연동, 신규/중복 source, legacy body 차이와 rating-only
날짜 변화 보류, observation CAS, 새 ID 미해결 시 baseline 유지, POST 응답 유실 후
receipt GET-only 복구, 125개 full-feed replay/기존 행 불변을 포함한다.
프로덕션 SQL migration은 없으며 로컬 journal 추가 테이블만 다음 승인된 실행에 생성된다.

## 활성 58개 registry 갱신 후 — Ayud 확정 및 8개 targeted acceptance 준비

2026-12-01 production SELECT 확인: active 58, inactive 2, reviews 29,540.
Bangkok Siam(c7443830-3972-4f58-adaf-2fae1c3617f9), Thailand(6e9182c4-c11f-491a-a31f-b479da744649)는
사용자가 비활성화했다. 이 작업에서 registry나 리뷰를 수정하지 않았다.
앞선 RUN137_MAPPING_CORRECTION_PROPOSAL.json의 Ayud/태국 보류 제안은 이 사용자 갱신으로
대체되며, 과거 관측 기록으로만 남긴다.

새 Ayud 입력 https://maps.app.goo.gl/pmgHzSEDmPdXWJvX9 는 실제 Chrome의 5초 간격 두 관측에서
다음 listing으로 안정적으로 이동했다:

- 이름: SAEMAEUL Korean BBQ-Ayud (새마을식당)
- 주소: Жамьян Гүний Гудамж, SBD - 1 khoroo, Ulaanbaatar 14240, Mongolia
- pair: 0x5d969357e0a147af:0xd2812f2a7940c334
- entity: /g/11p1yv3tv3
- canonical: https://www.google.com/maps/place/SAEMAEUL+Korean+BBQ-Ayud+(%EC%83%88%EB%A7%88%EC%9D%84%EC%8B%9D%EB%8B%B9)/@47.9161571,106.9202085,17z/data=!3m1!4b1!4m6!3m5!1s0x5d969357e0a147af:0xd2812f2a7940c334!8m2!3d47.9161571!4d106.9202085!16s%2Fg%2F11p1yv3tv3

이는 Naadam pair 0x5d969326f6301cef:0x90899d73cbacfe34와 다르다.
등록 UUID·이름·국가·active=true·정확한 새 단축 URL이 모두 일치할 때만 위 canonical을
사용한다. 무작위 단축 URL을 허용하거나 이전 Naadam redirect를 재사용하지 않는다.
DB source 검증도 같은 guard를 사용하고, 실제 Google 이동 후 place 검사는 그대로다.
프로덕션 google_maps_url 값은 단축 URL 그대로이며 이 코드는 DB를 갱신하지 않는다.

과거 60개 checkpoint를 현재 58개와 비교할 때 사라진 UUID를 임의 무시하지 않는다.
현재 SELECT로 is_active=false임을 확인하고 이름·국가·pair가 같으며, 과거 MAPPING_HELD +
database_writes=false였던 두 매장만 제외한다. UNKNOWN, 다른 상태/매핑, 누락된 active UUID는
차단한다. 제외된 매장의 local pending POST도 읽기 전용으로 검사하고 있으면 중단한다.
새 Ayud만 명시적 bootstrap에서 과거 short-link mapping hold를 해제된 대상으로 선택한다.

실제 run 137 checkpoint + production registry SELECT snapshot을 사용한 CLI plan-only 검증:
bootstrap 8개, 후속 exact-name recent 8개, 성공 50개 제외, 비활성 2개 제외, mapping hold 0.
활성 매장 pair도 58개 모두 고유하다. 자격증명 로딩·브라우저 수집·receipt 복구·원격 쓰기를
차단한 계획 검증이며, 실제 8개 수집 성공을 주장하지 않는다. 원본 checkpoint는 그대로다.

준비 명령(수집하지 않고 계획만 확인):

    $checkpoint137 = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261201T022620Z-027eee6a.json'
    $base = @('-B','scraper/local_review_append_batch.py','--target-url','https://fourqytbdjxlpwzgvphy.supabase.co')
    python @base --resume-from $checkpoint137 --mode bootstrap --plan-only

bootstrap 승인 실행과 receipt 확인 뒤 사용할 같은 8개 daily 계획:

    $names = @("Paik's Noodle Caulfield Village","Paik's Noodle Melbourne CBD","Paik's Noodle Sihanoukville",'Saemaeul Ayud','Saemaeul Sila','Bornga Dunnan Store',"Paik's Noodle Taipei",'Saemaeul The Mall Lifestore Bangkae')
    $scope = @(); foreach ($name in $names) { $scope += @('--store-name',$name) }
    python @base --mode recent @scope --plan-only

기존 보호된 backend 환경/DPAPI 절차를 사용하며 키를 명령행·문서·파일에 노출하지 않는다.
실제 실행은 위 --plan-only 대신 --commit을 사용하고 기존 exclusive-window 조건을 충족해야 한다.
이번 요청에서는 실행하지 않았다. 성공 50개를 포함하는 full 58-store crawl도 실행하지 않는다.
예산·세션 회전·미확정 receipt 복구·신규 ID 미해결 차단·historical backlog 분리는 그대로다.
8개 acceptance 합격 후의 all-active 58개 최종 확인과 scheduler/legacy cutover는 별도 단계다.

검증: Python 179개 중 132 통과·47 fixture 전용 건너뜀, 격리 writer/PostgreSQL/PostgREST
90개 중 86 통과·4 환경별 건너뜀, dashboard 9개 통과. 오프라인 QA, Python 45파일 문법,
git diff --check 통과. 새 단축 URL guard, 다른 UUID/이름/국가/이전 URL 거절, inactive 상태·
매핑 검증, 미확정 inactive receipt 차단과 파일 불변, 실제 CLI plan-only의 무수집/무쓰기,
기존 writer/receipt/recovery를 포함한다. 로컬 frontier 49개, Ayud frontier 0, pending 0,
journal quick_check=ok를 확인했다. production Ayud committed baseline도 0이다.

## Run 138 — Ayud details-only 1건 수정 및 마지막 targeted 절차

실제 checkpoint: append-20261201T054757Z-0a1d3a99.json / run 138 / bootstrap.
성공 7개, Ayud BOOTSTRAP_INCOMPLETE 1개. Ayud는 58/58 관측, 신규 57개,
historical backlog 1, small_observation_saved=false, 미확정 쓰기 없음이었다.
로컬 backlog의 정확한 source hash는
`b3d7d673ffea1d254fb509763b83c79ac08195288a2d2e1b06f7faaceddf4a12`이고
거절은 more_resolution_unverified다. 현재 live feed에서는 5번째 카드, 5점,
3 weeks ago, 본문이 없는 rating-only 형태였다. 이름과 본문은 로그에 남기지 않았다.

More 전에는 Price per person만, 후에는 Group size / Wait time 질문도 보였다.
RfDO5c 상세 영역은 2 -> 6개, 고객 본문 노드는 계속 0개, More는 1 -> 0개,
문맥/ID 불일치와 클릭 오류는 모두 0이었다. 하지만 기존 detail_measure의 질문 라벨
allowlist에 두 새 질문이 없어서 측정값이 1 -> 1로 남았다. 따라서 more_verified=false,
최초 full-feed observation seed의 body/metadata gate가 정상적으로 저장을 막았다.
legacy ambiguity에 대한 허용 목록에 이 거절을 추가해 우회하지 않는다.

수정은 detail_measure에 실제 관측한 정확한 Group size / Wait time 라벨만 추가한다.
해당 값(3-4 people / No wait)이나 자유 텍스트, owner reply, 숨겨진 본문은 성공 증거로
세지 않는다. 실제 동일 카드 재검증: 상세 측정 1 -> 3, more_verified=true,
rating_only_verified=true, acceptance_rejection 없음. 본문 부재의 반복 구조 검증,
원본 제어, 고유 source ID와 DB/RPC 중복 방지, observation seed 조건은 변경하지 않는다.
기존 aggregate BODY_SAMPLE_GAPS는 텍스트 부재도 세는 진단 지표이며, 실제 streaming
writer는 이 카드의 엄격한 per-card 증거를 사용한다. full_text_verified는 여전히 false다.

실제 데이터 shape는 Ayud stored rows 94, source links 57, 미연결 후보 source link 0이다.
visible 58개와 전체 DB 행 수를 혼동하지 않는다. 격리 실제 writer 테스트는 57개 linked +
37개 과거 unlinked 행을 먼저 저장한 뒤, 기존 거절에서는 94개 그대로/observation 없음,
검증 후 신규 rating-only 1개만 삽입하여 95개/58 links/58-ID observation이 되는지 확인한다.
기존 행 전부와 다른 매장의 ordered/full-feed observation은 불변이어야 한다.
후속 daily replay는 신규 0, 원격 쓰기 0, DAILY_COMPLETE를 확인한다. 이는 합성 DB 증거이며
실제 production 삽입을 이번 작업에서 실행했다는 뜻이 아니다.

다음 production bootstrap 준비 계획은 반드시 최신 run 138을 사용한다. 이전 run 137은
그 뒤에 성공한 7개를 아직 미완료로 기록하므로 사용하지 않는다:

    $checkpoint138 = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261201T054757Z-0a1d3a99.json'
    $base = @('-B','scraper/local_review_append_batch.py','--target-url','https://fourqytbdjxlpwzgvphy.supabase.co')
    python @base --resume-from $checkpoint138 --mode bootstrap --plan-only

실제 CLI 계획 검증은 Ayud 1개만 선택, receipt preflight 1개, 성공 7개 제외였다.
실제 쓰기 승인을 받은 실행에서만 --plan-only 대신 --commit을 사용한다.
통과 조건은 SMALL_FEED_DAILY_READY, 확정 receipt, pending 0, backlog 0,
small_observation_saved=true이며, 58개/리뷰 불변인 경우 신규 source 1개를 예상한다.
실제 수가 바뀌면 근거와 새 ID를 구분한다. 과거 전체 범위 완료로 보고하지 않는다.

Ayud bootstrap 확인 뒤, 앞 절의 동일 $names 8개와 $scope를 이용해 recent acceptance를
준비한다. run 138 --resume-from recent는 성공 매장을 제외하므로 이 8개 acceptance에
사용하지 않는다. 8개 모두 DAILY_COMPLETE, 새 미해결 ID/uncertain writes 없음,
receipt 확정과 기존 데이터 보존을 확인한다. 변경 없는 리뷰는 신규 0이 정상이며,
정당한 신규 ID는 확정 insert로 구분한다. 이 작업에서는 이 8개 수집을 실행하지 않았다.

실제 journal은 전체 파일 digest까지 전후 동일: ordered frontier 53, full-feed observation
3, pending 0. 다른 57개 매장은 브라우저 수집하지 않았다. main·scheduler·생산 DB의
데이터/schema/기존 리뷰에는 변경을 가하지 않는다.

최종 검증: Windows Python 181개 중 133 통과·48 fixture 전용 건너뜀,
격리 writer/PostgreSQL/PostgREST 92개 중 87 통과·5 환경별 건너뜀, dashboard 9개 통과.
Node DOM fixture는 실제 detail_measure JavaScript를 평가하여 1 -> 3 및 owner/hidden/
본문/값/자유 텍스트 제외를 확인한다. 오프라인 QA, Python 45파일 문법,
git diff --check도 통과했다. 생산 insert 성공 여부는 다음 승인된 Ayud bootstrap에서 확인한다.

## Run 141 — Wolter daily 경계 재정렬 (2026-12-02)

원본 `append-20261201T073623Z-e6c72a43.json`은 보존한다. 58개 중 57개는
DAILY_COMPLETE, Wolter만 PARTIAL_NO_READY_ROWS였다. 최신순은 행동 증거로 검증됐고
실제 중단 원인은 COLLECTION_TIME_BUDGET: 전체 180.6초, scroll 151.9초, 260개 관측,
boundary 미도달이다. 원본 report는 관측 ID 순서를 저장하지 않으므로 당시의 정확한
순열은 복구할 수 없다. 신규 0, pending receipt 0이며 backlog 107개는 run 133/137과
동일하다: More 미해결 88, legacy identity ambiguous 13, rating-only date 미확인 6.
run 141의 held 19개는 뒤의 두 분류와 일치한다. 이 수를 신규 리뷰 19개로 해석하지 않는다.

실제 읽기 전용 재현에서는 최신순 검증 뒤 첫 30개가 기존 head 30개와 완전히 같았지만,
기존 index 7의 ID가 index 0으로 이동했다. 기존 index 0..6은 1..7로 밀렸고 나머지는
8..29 그대로였다. strict ordered overlap은 이 상태를 거부해 계속 스크롤한다.
이동의 원인(수정된 리뷰 등)은 확인되지 않았다. 날짜는 16시간 -> 2일 -> ... -> 한 달,
행동 검증은 unsorted head 교체 + 안정된 30 ID + 10개 date band로 통과했다.

수정은 local observation frontier에 한정한다. 기존 30개 **전부**를 다시 만나야 하며,
마지막 기존 ID까지의 구간에 끼어든 새 ID도 모두 처리해야 한다. 새 미해결 ID 또는
pending write가 있으면 frontier 저장/DAILY_COMPLETE를 금지한다. 기존 순서의 경계도
그대로 작동한다. latest-sort 검증, 같은 실행 내 순서 유지, store-scoped ID, DB의 strict
committed baseline, body/identity/RPC/recovery 규칙은 변경하지 않는다. 과거 backlog는
계속 보존하며 전체 역사 수집 완료를 주장하지 않는다. overlap aggregate만 report에 추가한다.

실제 수정 후 `run_once -> SourceWriter.collect_window` 읽기 전용 검증 결과:
STREAM_CAPTURE_FINISHED / OBSERVED_FRONTIER_REACHED / NEWEST_SORT_BEHAVIOR_VERIFIED,
30개 관측, 확정 local receipt가 있는 기존 ID 30, 미해결 0, 새 prefix 0, scroll 0.0초.
추가 body/append/DB 호출은 검사 중 명시적으로 차단했다. production acceptance나
frontier 갱신을 실행한 것은 아니다. local ordered frontier 53개와 full-feed set 5개는
전후 같은 digest이며 backlog/production 데이터도 변경하지 않았다. 진단 JSON은 Git 밖의
`%LOCALAPPDATA%/SVReviewMaster/reports/run141-wolter-readonly-overlap.json` 및
`run141-wolter-fixed-actual-stream.json`에 보존한다.

단일 매장 production acceptance 준비(기존 보호된 credential 환경/DPAPI 절차 사용):

    $checkpoint141 = Join-Path $env:LOCALAPPDATA 'SVReviewMaster/reports/append-20261201T073623Z-e6c72a43.json'
    $base = @('-B','scraper/local_review_append_batch.py','--target-url','https://fourqytbdjxlpwzgvphy.supabase.co','--mode','recent','--resume-from',$checkpoint141,'--store-seconds','180','--batch-seconds','600')
    python @base --plan-only

실제 report를 대상으로 한 선택 검증 결과는 Wolter 1개, receipt preflight 1개, 성공 57개
제외였다. recent -> recent에서만 시간 예산으로 끝난 PARTIAL 결과를 재선택하며 완료된
historical backfill은 재실행하지 않는다. parent report를 덮어쓰지 않는다.
위 plan에 Wolter만 표시되는지 확인하고 **별도 production 실행 승인 후에만**:

    $env:SV_REVIEW_PILOT_EXCLUSIVE = '1'
    python @base --commit

통과 조건: DAILY_COMPLETE, overlap 30/30, daily_unresolved 0, uncertain writes 없음,
receipt 확정, historical backlog 보존, 다른 57개 observation 불변. 리뷰 목록이 같으면
신규 0/원격 리뷰 쓰기 0이 정상이다. 신규 ID는 별도 확정 insert로 구분한다. scheduler는
계속 disabled이며 전체 58개 재수집은 이 acceptance의 범위에 포함하지 않는다.

합성 검증: Windows Python 186개 중 135 통과/51 DB fixture 전용 건너뜀,
격리 PostgreSQL/PostgREST 실제 writer 97개 중 92 통과/5 환경별 건너뜀,
dashboard 9개 통과, offline QA 통과, Python 45파일 문법 및 git diff --check 통과.
기존 Python 파일의 invalid escape SyntaxWarning 1개는 이번 변경과 무관하다.

## 승인된 daily 스케줄 — 09:00 KST (2026-12-02)

사용자 승인에 따라 기존 production task 하나의 일일 트리거를 22:00에서 09:00 KST로
변경하고 Enabled=true로 확인했다. 중복 생성을 피하기 위해 등록 이름
`SVReviewMaster-Daily-2200-APPEND`는 유지한다. 이 이름의 2200은 실제 실행 시간이 아니다.
검증 시 다음 실행은 2026-12-03 09:00 KST, 상태 Ready, StartWhenAvailable=true,
MultipleInstances=IgnoreNew, InteractiveToken/일반 사용자, 실행 제한 PT4H이다.
소스의 신규 등록 템플릿도 09:00이며, 신규 설치의 RegisterAppendDisabled 안전 기본값은
유지한다. 별도의 staging task는 변경하지 않았다. production writer task 수는 정확히 1이다.

기존 task의 action/principal, DPAPI credential XML, settings.json과 SQLite journal은
전후 동일했다. 기존 58개 active scope 및 수집 엔진·리뷰·frontier는 변경하지 않았다.
수동 수집은 실행하지 않았다. GitHub workflow ID 275119772 (`scrape.yml`)는 API로
disabled_manually임을 확인했으며 다시 활성화하거나 workflow 파일을 수정하지 않았다.
PC 전원, 같은 Windows 사용자 로그인/desktop session 및 네트워크가 필요하다.
놓친 실행은 StartWhenAvailable 정책에 따라 나중에 실행될 수 있다.

검증: Windows Python 186개 중 135 통과/51 DB fixture 제외, PowerShell AST 문법,
09:00 미래 일일 트리거·StartWhenAvailable·IgnoreNew·합성 DPAPI/ACL 검사 및
git diff --check 통과. 생산 DB 조회/쓰기와 수동 crawl 없이 설정만 검증했다.

## Historical reconciliation / dashboard 배포 준비 (2026-12-02)

`HISTORICAL_RECONCILIATION_2026-12-02.json`은 58개 active 매장 각각의 저장 행 수,
source ID link 수, link가 있는 distinct review 행 수, 저장된 Maps UI 총계와 해당 run,
최대 단일 관찰 깊이, unlinked legacy 행 수, backlog 사유, 다음 backfill pass 종류,
ordered frontier/full-feed set 존재 여부를 대조한 SELECT-only snapshot이다.
active 리뷰 29,465행과 source links 21,912개를 확인했다. 비활성 Siam/Thailand 2개는
active 집계에서 제외하지만 기존 데이터는 유지한다. 이 보고서는 review 본문/작성자,
인증 정보나 source ID 원문을 포함하지 않는다.

Backlog 3,679개의 분류: More 미해결 2,531, legacy identity ambiguous 756,
rating-only 날짜 미확인 368, body control click 실패 5, More resolution 미확인 19.
모두 관측된 미해결 source 후보이며 신규 누락 리뷰나 추가 insert 수가 아니다.
현재 parser/identity/body 규칙을 우회하거나 강제 legacy link/merge/delete하지 않는다.
행 수가 UI 총계보다 크거나 같은 매장도 있어 행 수 차이만으로 완전성을 주장할 수 없다.
unknown date가 있는 과거 자료에서 연/월별 미수집 구간을 확정할 근거는 없다.

우선순위는 마지막 UI 총계 대비 최대 관찰 깊이의 차이를 사용한 **조사 순서**다.
확정 누락 건수 순위가 아니다. Dunnan(6,387/관찰 깊이 30), Sukhumvit(3,958/40),
Melbourne(3,685/550), SCBD(2,771/30)가 먼저다. 저장된 다른 시점·다른 도구의
관찰(예: Sukhumvit 2,988건)은 현재 append checkpoint/journal의 ID 증거와 연결되지
않아 누적 union으로 합산하지 않았다. 현재 관찰 깊이는 전체 과거 수집의 증명이 아니다.
실제 재개 전 UI 총계와 store identity를 기존 collector가 다시 확인해야 한다.

기존 collector를 그대로 사용한 첫 수동 historical pass 준비:

    $base = @('-B','scraper/local_review_append_batch.py','--target-url','https://fourqytbdjxlpwzgvphy.supabase.co','--mode','backfill','--store-name','Bornga Dunnan Store','--store-seconds','1800','--batch-seconds','2100')
    python @base --plan-only

보호된 기존 credential 환경/DPAPI 절차를 사용한다. credential을 재등록하지 않는다.
대상 Dunnan 1개와 identity를 확인한 후, 수동 쓰기 실행을 별도로 승인받은 경우에만:

    $env:SV_REVIEW_PILOT_EXCLUSIVE = '1'
    python @base --commit

이번 작업에서는 위 commit 실행이나 live 수집을 하지 않았다. 매일 09:00 task는
그대로 활성화한다. historical pass는 09:00과 겹치지 않는 시간대에 수행한다. 동일
batch lock이 동시 실행을 거부하므로 겹친 daily task를 무조건 성공으로 해석하면 안 된다.
4시간 task 제한 안에서 30분 store / 35분 batch를 먼저 검증하고 다음 매장을 선택한다.

중단·미시도 결과는 새 report의 `--resume-from <report> --mode backfill --plan-only`
계획으로 범위를 확인한다. pending POST는 기존 receipt recovery가 같은 operation을
대조하고 재생하며 새 키로 우회하지 않는다. 정상 종료한 bounded PARTIAL pass는
resume selector가 의도적으로 제외하므로 같은 --store-name으로 다음 bounded pass를
명시한다. 기존 backfill_progress의 ADVANCE/RECONCILE 교대와 source registry로 이미
처리한 본문/DB 작업을 줄인다. 브라우저는 처음부터 스크롤한다. 위치 직접 재개나 매번
이전 깊이 이상 도달을 보장하지 않는다. 시간 제한으로 더 깊이 가지 못하면 그 상태를
그대로 보고하고 daily frontier를 재설정하지 않는다.

대시보드 확인 및 수정:
- active registry를 기준으로 review store_id를 대조하고, legacy store_id 없는 행은
  country+store_name 정확 일치만 허용한다. 비활성 두 매장의 리뷰는 화면 집계/필터/
  rating/trend/NEW 입력에서 제외하지만 DB의 행은 수정하지 않는다.
- 최신 100개 run에서 전체 active 매장이 시도된 daily run을 기준으로 이후 targeted
  daily 결과를 매장별 overlay한다. NOT_CHECKED, bootstrap, backfill은 기존 daily 상태를
  덮어쓰지 않는다. 이후 daily 실패/uncertain write는 그대로 노출한다. 기준 기록이
  조회 범위에 없으면 전체 실행 기록 미확인을 표시하며 완전성을 주장하지 않는다.
- 최신 run ID는 별도 유지하여 first_seen_run_id/NEW 동작을 바꾸지 않는다.
- 실제 SELECT 결과 run 141 + targeted 143은 daily 완료 58, backlog 3,679, uncertain 0.
  그 사이 별도 legacy run 142는 최신순 검증 실패 58건으로 존재한다. 이 결과를 없애거나
  daily 성공으로 바꾸지 않고 legacy 실행 실패 경고로 별도 표시한다. GitHub writer는
  계속 disabled_manually이다.

배포 준비는 개발 브랜치 commit/push까지만 진행한다. main merge/배포와 수동 historical
실행은 별도 승인 대상으로 남긴다. 단위 검증은 실제 inline JS를 실행하며 country/store/
period/NEW/LOW/keyword, rating·trend 날짜 처리, inactive 제외, targeted overlay와
NEW ID 유지, 실패/미시도/uncertain 결과를 포함한다. 실제 DB run 데이터의 VM 대조는
브라우저 시각 검증 또는 새 수집 실행을 대신하지 않는다.

## Run 147 — 일일 frontier ID 누락 복구

Saemaeul Melbourne은 최신순 행동 검증을 통과했지만 이전 ID 30개 중 29개만
관측했다. 110개 관측, 신규 삽입 5개, 미해결 7개에서 180초 매장 예산을
소진했다. 이 run에는 ID 순서가 남아 있지 않아 빠진 ID나 그 원인은 확인할 수 없다.

일일 모드는 먼저 DOM ID와 순서를 확인한다. 경계 탐색 중에는 본문을 열거나
과거 리뷰 전체를 조회하지 않는다. 경계가 확인되면 그 앞과 사이에 있는 아직
저장되지 않은 후보만 검증한다. 경계 뒤의 body audit과 오래된 backlog 처리는
historical backfill에서 수행한다. 일일 경계를 못 찾으면 daily_unresolved는
미확정(null)이고 관측 후보는 보호된 로컬 체크포인트에 남는다.

기본 30-ID 경계와 엄격한 DB baseline 판정은 그대로다. 보조 경계의 조건은 다음과 같다.

1. 이전에 성공한 일일 실행이 저장한 현재 frontier generation의 실제 연속 40-ID
   관측이 있어야 한다. 앞 30개는 해당 primary head이고 뒤 10개가 보조 구간이다.
   가능한 경우 정상 완료 경계 이후 최대 두 번의 일반 스크롤로 보조 구간을 확보한다.
2. 현재 최신순 검증이 유효하고, 처음 90개 안에서 이전 primary 30개 중 정확히
   하나가 미관측이며 나머지 29개가 이전 순서 그대로 보조 구간 앞에 있어야 한다.
   뒤 10개는 같은 순서의 연속 구간으로 전부 관측돼야 한다.
3. 미관측 primary ID와 보조 구간의 10개 ID 각각에 대해 현재 같은 매장의
   source link와 로컬 확정 receipt의 source hash 및 review ID가 일치해야 한다.
   이후 동일 DOM 순서를 재확인하고 보조 구간 끝까지 날짜 순서 증거를 확인한다.
4. 보조 구간 전까지 끼어든 모든 신규 후보를 기존 identity/body 규칙으로 검증하고
   저장 결과를 확정해야 한다. 미해결 후보, pending 요청, 시간 제한, 최신순·매장
   문맥 이탈이 있으면 daily 완료나 frontier 갱신을 허용하지 않는다.

이전 30개만 저장한 설치에서는 성공한 일일 관측으로 보조 구간을 확보하기 전까지
이 경로를 사용할 수 없다. 29/30 자체는 통과 조건이 아니다. 누락을 삭제로 단정하지
않으며 전체 과거 범위 완료나 DB baseline 전진의 근거로 쓰지 않는다.

동일 Windows 사용자 DPAPI로 보호한 journal의 `daily_frontier_checkpoints`에는
store/run별 누락 frontier 해시, 관측 순서 해시, 1부터 시작하는 overlap 위치,
미해결 사유를 저장한다. 로그와 일반 배치 보고서에는 해시 원문, 리뷰 ID 원문,
작성자나 credential을 넣지 않는다. journal 변경은 새 로컬 테이블에 한정되며
운영 DB migration은 필요하지 않다.

### Run 148 — 보조 구간이 없는 매장의 부분 저장과 복구 절차

Run 148에서 270개 ID를 봤지만 3세대 frontier의 8번째 ID는 확인하지 못했다.
나머지 29개는 이전 상대 순서를 유지했고 마지막 일치는 36번째였다. 누락 ID는
run 133의 확정 삽입 receipt와 일치한다. 이 receipt는 저장을 증명한다. Run 137과
141의 40개 관측은 당시 보고서의 개수만 남았으며, 순서가 검증된 tail은 복원할
수 없다. Run 148이 이 매장의 첫 보호된 순서 체크포인트이고 보조 관측은 없다.
따라서 누락 원인과 과거 연속 범위는 여전히 미확정이다.

보조 구간이 없는 매장도 기존 30개를 이후 정상적으로 모두 재관측하면 기본 경계를
사용하고 조건이 맞을 때 보조 구간을 저장한다. 그 전에는 매장 전체 예산의 25%를
최대 45초까지 후보 처리에 남긴다. 180초 예산에서 경계 탐색은 매장 시작 후 약
135초에 마무리한다. 이전 기본/보조 경계를 증명하지 못하면 `DAILY_DISCOVERY_BUDGET`
상태를 남기고, 최초 30개 ID와 표시 날짜 순서를 다시 확인한다. 동일 매장과 리뷰 탭,
최신순 검증, 안정된 ID 순서가 모두 필요하다. 해당 구간에서 이미 저장된 ID, 이전
head ID 및 journal에 이미 보류된 후보를 제외한 후보만 최대 5개씩 본문과 identity를
검증한다. 마지막 8초에는 새 본문 묶음을 시작하지 않는다. RPC의 기존 receipt 및
deadline 검사와 중복 방지 규칙을 적용한다. 본문 검증 후에도 동일 접두 구간을
확인한 뒤에만 저장한다.

부분 저장은 완료나 frontier 갱신의 증거가 되지 않는다. `daily_unresolved`는
미확정이고 `partial_prefix_candidates`, `partial_prefix_unresolved`는 검증된
접두 구간의 별도 집계다. 출처가 불확실한 나머지 관측은 진단에만 남는다. Run 148의
실제 첫 30개에서 미해결이던 한 건은 이미 legacy identity 보류 상태였다. 따라서
해당 기록으로 신규 삽입을 예측할 수 없다.

계속 재관측하지 못하는 매장은 **별도 승인된 매장 단위 reconciliation**으로 다룬다.

1. 원래 frontier의 세대·head, 보조 증거, pending 요청, 모든 관련 receipt를 고정해
   비교 기준으로 보존한다. 접속 제한, 불안정한 정렬 또는 미확정 쓰기가 있으면
   중단한다.
2. 동일 매장에서 독립적으로 검증한 최신순 관측을 수집한다. 이전에 검증된 실제
   연속 순서가 발견되면 현재 관측과 동일 ID·순서 및 receipt를 대조하여 보조 경계
   조건을 적용한다. receipt 순서나 DB 작성 날짜로 과거 DOM 순서를 재구성하지 않는다.
3. 이전 연속 경계를 증명할 자료가 없다면 rebaseline 제안에 전체 피드의 연속
   로딩, 정확한 고유 ID 집합, 시작·끝의 동일 Maps 표시 총계, 독립 재관측에서
   동일 ID 집합 및 검증된 최신 head 순서가 필요하다. UI 총계 일치 하나만으로는
   부족하다. 확인 불가 구간과 모호한 source/legacy 대조는 기록하고 강제 연결하지
   않는다. 신규·미확정 후보를 대조하고 receipt들을 확정하기 전에는 교체하지 않는다.
4. 실제 교체는 범위와 증거를 검토받은 뒤 별도 승인으로만 수행한다. 해당 매장
   generation이 수집 전과 동일하고 pending이 없는지 transaction 안에서 재확인해
   새 head 및 검증된 tail을 함께 저장한다. 기존 리뷰, 역사 backlog, 이전 증거,
   다른 매장 frontier와 DB baseline을 유지한다. 요건을 충족하지 못하면 기존
   frontier를 유지한 채 제한된 부분 저장만 허용한다.

위 절차는 복구 설계이며 reset 명령이나 실행 자동화를 추가하지 않는다.
