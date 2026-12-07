"""Actual SourceWriter/RPC regressions, synthetic isolated PostgREST only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import subprocess
import types
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from uuid import uuid4
import ast
import shutil

sys.path.insert(0,str(Path(__file__).resolve().parent))
if importlib.util.find_spec('playwright') is None:
    package = types.ModuleType('playwright')
    sync = types.ModuleType('playwright.sync_api')
    sync.sync_playwright = Mock(side_effect=AssertionError('browser launch forbidden in storage tests'))
    sys.modules['playwright'] = package
    sys.modules['playwright.sync_api'] = sync
import local_review_append_pilot as pilot
import local_review_append_batch as batch
import scraper as production


def card(identity, *, author='Synthetic reviewer', body='Synthetic body', date='2 days ago'):
    return dict(source_id=identity,author=author,body=body,body_scope='PRIMARY',rating=5,date_label=date,
                publication_label_verified=True)


def evidence(records):
    return {hashlib.sha256(r['source_id'].encode()).hexdigest():dict(
        scope='PRIMARY',fingerprint=hashlib.sha256(r['body'].encode()).digest(),click_error=False,
        more_remaining=0,original_remaining=0,more_verified=True,original_verified=True,
        rating_only_verified=r['body']=='' and r.get('body_absence_evidence')=='NO_KNOWN_TEXT_NODES') for r in records}


class WriterPlanning(unittest.TestCase):
    def test_daily_discovery_reserves_up_to_45_seconds_within_the_existing_deadline(self):
        self.assertEqual(batch.daily_discovery_deadline(280, 100), 235)
        self.assertEqual(batch.daily_discovery_deadline(160, 100), 145)
        self.assertIsNone(batch.daily_discovery_deadline(None, 100))

    def test_cli_rejects_retired_backfill_and_oversized_daily_budget_before_auth(self):
        from contextlib import redirect_stderr
        from io import StringIO
        common=['batch','--target-url','https://fixture.supabase.co']
        for flags in (['--mode','backfill'],['--mode','initial-history'],['--store-seconds','181']):
            with self.subTest(flags=flags), patch.object(sys,'argv',common+flags), \
                 patch.object(pilot,'backend_config') as auth, redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as err:
                    batch.main()
                self.assertEqual(err.exception.code,2)
                auth.assert_not_called()

    def test_daily_publication_requires_clear_date_bounds_and_unedited_metadata(self):
        now = 1_800_000_000
        cutoff = now - 6*3600
        check = pilot.publication_age_result
        row = card('proof',date='2 hours ago')
        self.assertIsNone(check(row,cutoff,now))
        self.assertEqual(check(row,None,now),'publication_baseline_unavailable')
        self.assertEqual(check(row,cutoff,now,display_since=cutoff+3600),'publication_date_overlaps_daily_window')
        self.assertEqual(check(dict(row,date_label='8 hours ago'),cutoff,now),'publication_predates_daily_window')
        self.assertEqual(check(dict(row,date_label='6 hours ago'),cutoff,now),'publication_date_overlaps_daily_window')
        self.assertEqual(check(dict(row,date_label='Edited 2 hours ago'),cutoff,now),'publication_date_unverified')
        self.assertEqual(check(dict(row,publication_label_verified=False),cutoff,now),'publication_date_unverified')
        self.assertEqual(check(dict(row,date_label=None),cutoff,now),'publication_date_unverified')

    @unittest.skipUnless(shutil.which('node'),'Node required for publication metadata fixture')
    def test_daily_publication_dom_rejects_edited_and_fallback_labels(self):
        source=pilot.probe.REVIEW_DATE_METADATA_JS
        js=r"""
const readDates=eval('('+JSON.parse(require('fs').readFileSync(0,'utf8'))+')');
function node(innerText,title=''){
    return {innerText,children:[],getClientRects:()=>[1],closest:()=>null,
            getAttribute:attr=>attr==='title'?title:''};
}
for(const mode of ['published','rsqaWe','rsqaWe-edited','rsqaWe-hidden','rsqaWe-ambiguous','edited','hidden-marker','separate-marker','fallback']){
    const date=node(mode==='edited'?'Edited 2 hours ago':'2 hours ago',['hidden-marker','rsqaWe-edited'].includes(mode)?'Edited':'');
    if(mode==='rsqaWe-hidden')date.getClientRects=()=>[];
    const nodes=mode==='separate-marker'?[date,node('Edited')]:mode==='rsqaWe-ambiguous'?[date,node('3 hours ago')]:[date];
    const card={querySelectorAll:sel=>sel==='span,time'?nodes:
        mode.startsWith('rsqaWe')?(sel.includes('.DU9Pgb > span.rsqaWe')?[date]:[]):mode==='fallback'?[]:[date]};
    console.log(JSON.stringify([mode,readDates(card).publicationLabelVerified]));
}
"""
        result=subprocess.run(['node','-e',js],input=json.dumps(source),text=True,capture_output=True,check=True)
        self.assertEqual(dict(json.loads(line) for line in result.stdout.splitlines()),
                         {'published':True,'rsqaWe':True,'rsqaWe-edited':False,'rsqaWe-hidden':False,
                          'rsqaWe-ambiguous':False,'edited':False,'hidden-marker':False,'separate-marker':False,'fallback':False})

    def test_daily_overlap_quorum_requires_current_linked_tail_and_stable_ids(self):
        from review_incremental_boundary import daily_overlap
        head=[f'{i:064x}' for i in range(30)]
        new=f'{99:064x}'
        visible=[new]+head[:7]+head[8:]
        self.assertEqual(daily_overlap(head,visible,set(head)),
                         dict(end=30,matched=29,linked_tail=10,candidates=[new]))
        self.assertIsNone(daily_overlap(head,visible,set(head[:24])))
        self.assertIsNone(daily_overlap(head,head[:18]+[new]*12,set(head)))
        unrelated=[f'{i:064x}' for i in range(40,60)]
        self.assertIsNone(daily_overlap(head,head[:10]+unrelated,set(head+unrelated)))

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI required')
    def test_frontier_diagnostic_checkpoint_is_dpapi_protected(self):
        from review_source_attempt_journal import frontier_checkpoint_blob
        payload = b'{"ordered_observed_hashes":["synthetic-window"]}'
        protected = frontier_checkpoint_blob(payload)
        self.assertNotIn(payload, protected)
        self.assertEqual(frontier_checkpoint_blob(protected, decrypt=True), payload)

    def test_local_frontier_requires_all_30_ids_and_accounts_for_interleaved_new_ids(self):
        from review_incremental_boundary import observed_frontier_prefix, observed_frontier_reached, observed_frontier_summary
        head=[f'{i:064x}' for i in range(30)]
        # Actual Wolter shape: prior index 7 moves to the front; all 30 survive.
        moved=[head[7]]+head[:7]+head[8:]
        self.assertTrue(observed_frontier_reached(head,moved))
        self.assertEqual(observed_frontier_prefix(head,moved),[])
        self.assertEqual(observed_frontier_summary(head,moved)['status'],'COMPLETE_REORDERED_OVERLAP')
        fresh=[f'{i:064x}' for i in range(100,251)]
        observed=fresh[:100]+moved[:10]+fresh[100:]+moved[10:]
        self.assertEqual(observed_frontier_prefix(head,observed),fresh)
        for bad in (moved[:-1],moved+[moved[0]],['x']+moved):
            self.assertFalse(observed_frontier_reached(head,bad))
            self.assertIsNone(observed_frontier_prefix(head,bad))
        self.assertFalse(observed_frontier_reached(head[:29],moved))
        self.assertFalse(observed_frontier_reached(head,fresh))
        # Committed DB baselines retain their original strict ordered proof.
        from review_incremental_boundary import preview_boundary
        result=preview_boundary('S',dict(store_id='S',head=head,committed=True,newest_verified=True),
            moved,set(head),newest_verified=True,registry_verified=True,context_verified=True)
        self.assertNotEqual(result['status'],'INCREMENTAL_BOUNDARY_CANDIDATE')

    def test_daily_budget_resume_excludes_all_completed_stores_and_historical_passes(self):
        tasks=[];rows=[]
        for i in range(58):
            task=dict(store_id=str(uuid4()),name='Store '+str(i),country='Synthetic',pair='fixture',hold_reason=None)
            tasks.append(task)
            rows.append(dict(store_id=task['store_id'],store=task['name'],country=task['country'],place_pair='fixture',
                             status='DAILY_COMPLETE',daily_status='COMPLETED',database_writes=False))
        rows[-1].update(status='PARTIAL_NO_READY_ROWS',daily_status='PARTIAL',stop_reason='COLLECTION_TIME_BUDGET')
        report=dict(mode='APPEND',capture_mode='recent',state='FINISHED',backend='fixture',stores=rows)
        selected,reconcile=batch.select_resume_tasks(tasks,report,'recent','fixture')
        self.assertEqual(selected,[tasks[-1]])
        self.assertEqual(reconcile,{tasks[-1]['store_id']})
        rows[-1]['stop_reason']='DAILY_DISCOVERY_BUDGET'
        self.assertEqual(batch.select_resume_tasks(tasks,report,'recent','fixture')[0],[tasks[-1]])
        self.assertEqual(batch.select_resume_tasks(tasks,report,'backfill','fixture')[0],[])
        report['capture_mode']='backfill'
        self.assertEqual(batch.select_resume_tasks(tasks,report,'recent','fixture')[0],[])
        report['capture_mode']='recent';rows[-1]['stop_reason']='NO_FURTHER_SCROLL_OR_NEW_IDS'
        self.assertEqual(batch.select_resume_tasks(tasks,report,'recent','fixture')[0],[])

    def planning_writer(self):
        writer=pilot.SourceWriter.__new__(pilot.SourceWriter)
        writer.store=dict(id=str(uuid4()),store_name='Fixture',sv='A',country='Synthetic')
        writer.history,writer.known,writer.linked_rows,writer.held,writer.run_id={},set(),set(),{},None
        return writer




    @unittest.skipUnless(os.name=='nt' and shutil.which('powershell.exe'),'Windows PowerShell required')
    def test_scheduler_disabled_0900_xml_and_dpapi_roundtrip(self):
        script=Path(pilot.__file__).with_name('local_review_scheduler.ps1')
        command=r'''
$ErrorActionPreference='Stop'
$env:PSModulePath=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'
$source=Get-Content -Raw -Encoding UTF8 -LiteralPath 'SCRIPT'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseInput($source,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'syntax'}
foreach($name in @('Escape-Xml','New-AppendTaskXml','Protect-AppendDirectory')){
 $fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
 Invoke-Expression $fn.Extent.Text
}
function Get-TimeZone { [pscustomobject]@{Id='Korea Standard Time'} }
$Zone='Korea Standard Time';$PowerShell='powershell.exe';$RepoRoot='C:\fixture';$PSCommandPath='C:\fixture\launcher.ps1'
[xml]$xml=New-AppendTaskXml
$ns=New-Object System.Xml.XmlNamespaceManager($xml.NameTable);$ns.AddNamespace('t',$xml.DocumentElement.NamespaceURI)
if($xml.SelectSingleNode('//t:Settings/t:Enabled',$ns).InnerText -ne 'false'){throw 'enabled'}
if($xml.SelectSingleNode('//t:LogonType',$ns).InnerText -ne 'InteractiveToken'){throw 'user'}
if($xml.SelectSingleNode('//t:MultipleInstancesPolicy',$ns).InnerText -ne 'IgnoreNew'){throw 'overlap'}
if($xml.SelectSingleNode('//t:StartWhenAvailable',$ns).InnerText -ne 'true'){throw 'missed_start'}
$boundary=[datetime]$xml.SelectSingleNode('//t:StartBoundary',$ns).InnerText
if($boundary.Hour -ne 9 -or $boundary.Minute -ne 0 -or $boundary.Second -ne 0){throw 'time'}
if($boundary -le (Get-Date)){throw 'past_start'}
$AppendRoot=Join-Path $env:TEMP ([guid]::NewGuid().ToString('N'))
$identity=[System.Security.Principal.WindowsIdentity]::GetCurrent()
$principal=New-Object System.Security.Principal.WindowsPrincipal($identity)
if($principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'requires_standard_user_test'}
Protect-AppendDirectory
if(-not (Get-Acl -LiteralPath $AppendRoot).AreAccessRulesProtected){throw 'acl'}
function Assert-PrivateAcl($target) {
 $actual=Get-Acl -LiteralPath $target
 $rules=@($actual.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier]))
 $expected=@($identity.User.Value,'S-1-5-18')
 if($rules.Count -ne 2){throw 'acl_rule_count'}
 foreach($rule in $rules){
  if($rule.IdentityReference.Value -notin $expected -or $rule.AccessControlType -ne 'Allow' -or
     $rule.FileSystemRights -ne 'FullControl'){throw 'acl_permissions'}
 }
 if(@($rules.IdentityReference.Value|Select-Object -Unique).Count -ne 2){throw 'acl_identities'}
}
Assert-PrivateAcl $AppendRoot
$rules=(Get-Acl -LiteralPath $AppendRoot).GetAccessRules($true,$false,[System.Security.Principal.SecurityIdentifier])
foreach($rule in $rules){if($rule.InheritanceFlags -ne 'ContainerInherit, ObjectInherit'){throw 'acl_inheritance'}}
$path=Join-Path $AppendRoot 'fixture.xml'
try {
 $secret=ConvertTo-SecureString 'synthetic-only' -AsPlainText -Force
 $c=New-Object System.Management.Automation.PSCredential('fixture',$secret)
 $c|Export-Clixml -LiteralPath $path
 $recovered=Import-Clixml -LiteralPath $path
 if($recovered.GetNetworkCredential().Password -ne 'synthetic-only'){throw 'roundtrip'}
 if((Get-Content -Raw -LiteralPath $path).Contains('synthetic-only')){throw 'plaintext'}
 Assert-PrivateAcl $path
 $before=[System.IO.File]::ReadAllBytes($path)
 $owner=(Get-Acl -LiteralPath $AppendRoot).Owner
 # Reapplying folder protection must not rewrite even a synthetic credential.
 Protect-AppendDirectory
 Assert-PrivateAcl $AppendRoot
 Assert-PrivateAcl $path
 if((Get-Acl -LiteralPath $AppendRoot).Owner -ne $owner){throw 'owner_changed'}
 if([Convert]::ToBase64String($before) -ne [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($path))){throw 'credential_changed'}
 if((Import-Clixml -LiteralPath $path).GetNetworkCredential().Password -ne 'synthetic-only'){throw 'reapply_dpapi'}
 'STANDARD_USER_ACL_PASS'
 'SCHEDULER_XML_AND_DPAPI_PASS'
} finally {if(Test-Path $path){Remove-Item -LiteralPath $path};Remove-Item -LiteralPath $AppendRoot}
'''
        command=command.replace('SCRIPT',str(script).replace("'","''"))
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('SCHEDULER_XML_AND_DPAPI_PASS',result.stdout)
        self.assertIn('STANDARD_USER_ACL_PASS',result.stdout)


    def test_exact_multiple_store_selection_and_status_reporting(self):
        tasks=[dict(store_id=str(uuid4()),name=n,country='Fixture',hold_reason=None) for n in ('A','B','C')]
        self.assertEqual([t['name'] for t in batch.select_store_names(tasks,['A','C'])],['A','C'])
        for names in (['A','A'],['missing'],['a']):
            with self.assertRaises(ValueError):batch.select_store_names(tasks,names)
        tasks[1]['hold_reason']='DUPLICATE_PLACE_MAPPING'
        with self.assertRaises(ValueError):batch.select_store_names(tasks,['B'])
        daily=batch.status_for_run(tasks[0],dict(status='DAILY_COMPLETE',daily_status='COMPLETED',
            observed=30,historical_backlog=36,database_writes=False))
        self.assertTrue(daily['ok'])
        self.assertEqual(daily['collection_status'],'PARTIAL')
        self.assertEqual(daily['historical_backlog'],36)
        uncertain=batch.status_for_run(tasks[0],dict(status='DAILY_COMPLETE',daily_status='COMPLETED',
            observed=30,database_writes='UNKNOWN'))
        self.assertFalse(uncertain['ok'])
        self.assertEqual(uncertain['collection_reason'],'WRITE_OUTCOME_UNCERTAIN')
        blocked=batch.status_for_run(tasks[0],dict(status='ACCESS_RESTRICTED_STOPPED',daily_status='COMPLETED',observed=30))
        self.assertFalse(blocked['ok'])
        self.assertNotEqual(blocked['daily_status'],'COMPLETED')
        self.assertEqual(batch.status_for_run(tasks[1],dict(status='MAPPING_HELD'))['collection_status'],'FAILED')
        self.assertEqual(batch.status_for_run(tasks[2],dict(status='NOT_ATTEMPTED'))['collection_status'],'NOT_CHECKED')

    def test_store_page_isolation_releases_dom_and_stops_on_restriction(self):
        context=Mock()
        page=Mock()
        page.is_closed.return_value=False
        page.evaluate.return_value=1234
        context.pages=[page]
        with patch.object(pilot.probe,'blocked',return_value=False):
            result=batch.isolate_store_pages(context)
        page.close.assert_called_once()
        context.new_page.assert_called_once()
        self.assertEqual(result['js_heap_bytes_before_cleanup'],1234)
        with patch.object(pilot.probe,'blocked',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'ACCESS_RESTRICTED_STOPPED'):
                batch.isolate_store_pages(context)



    def test_monotonic_head_uses_one_discriminating_ui_contrast_then_newest(self):
        before,dates,samples=self.sort_samples()
        original=(before,['a month ago']*8)
        contrast=(['low'+str(i) for i in range(8)],['2 years ago','a week ago']+['a month ago']*6)
        after=samples[-1]
        page=Mock()
        page.get_by_role.return_value.filter.return_value.count.return_value=1
        lowest=page.locator.return_value.filter.return_value.filter.return_value
        lowest.count.return_value=1
        option=Mock()
        option.get_attribute.return_value='false'
        options=[dict(label=label,role='menuitemradio',state={'aria-checked':'false','aria-selected':None,'aria-pressed':None,'aria-current':None},native_checked=[],indicators=[])
                 for label in ('most relevant','newest','highest rating','lowest rating')]
        with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True),patch.object(pilot.probe,'sort_menu_evidence',return_value=options), \
             patch.object(pilot.probe,'newest_menu_item',side_effect=[None,None,option,None,option,None]), \
             patch.object(pilot.probe,'ordered_date_sample',side_effect=[original,contrast,contrast,after,after,after]):
            proof=[]
            result=pilot.probe.verify_newest_sort(page,'thailand',Mock(),proof)
        self.assertEqual(result,'NEWEST_SORT_BEHAVIOR_VERIFIED')
        lowest.first.click.assert_called_once_with(timeout=5000)
        option.click.assert_called_once_with(timeout=5000)
        self.assertTrue(next(e for e in proof if e['stage']=='lowest_rating_contrast')['stable_discriminating_head'])

    def test_tied_head_may_request_whole_feed_but_never_claim_newest(self):
        before,dates,samples=self.sort_samples();page=Mock();option=Mock()
        option.get_attribute.return_value='false'
        page.get_by_role.return_value.filter.return_value.count.return_value=1
        options=[dict(label=label,role='menuitemradio',state={'aria-checked':'false','aria-selected':None,'aria-pressed':None,'aria-current':None},native_checked=[],indicators=[])
                 for label in ('most relevant','newest','highest rating','lowest rating')]
        with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True),patch.object(pilot.probe,'sort_menu_evidence',return_value=options), \
             patch.object(pilot.probe,'newest_menu_item',side_effect=[option,None,option,None]), \
             patch.object(pilot.probe,'ordered_date_sample',side_effect=[(before,dates),(samples[-1][0],['a year ago']*30)]), \
             patch.object(pilot.probe,'verify_behavioral_newest') as verify:
            proof=[];result=pilot.probe.verify_newest_sort(page,'fixture',Mock(),proof,allow_full_feed=True)
        self.assertEqual(result,'NEWEST_SORT_ACTION_OBSERVED_ONLY')
        verify.assert_not_called();self.assertEqual(proof[-1]['reason'],'TIED_DATE_HEAD_SORT_UNVERIFIED')

    def test_legacy_duplicate_candidates_are_read_only_and_not_identity_proof(self):
        from review_source_reconcile import legacy_duplicate_candidates
        rows=[dict(store_id='one',author='Fixture',rating=5,text='A'*50,date='a month ago'),
              dict(store_id='one',author='Fixture',rating=5,text='A'*50+' expanded',date='a month ago'),
              dict(store_id='two',author='Fixture',rating=5,text='A'*50,date='a month ago')]
        before=deepcopy(rows)
        result=legacy_duplicate_candidates(rows,production)
        self.assertEqual(result['prefix_pairs'],1)
        self.assertEqual(result['same_raw_date_prefix_pairs'],1)
        self.assertFalse(result['duplicate_identity_proven'])
        self.assertEqual(result['mutations'],0)
        self.assertEqual(rows,before)



    def test_mongolia_proposal_is_unique_except_explicitly_held_redirect(self):
        from local_review_batch import canonical_place
        proposal=json.loads((Path(__file__).resolve().parents[1]/'docs/MONGOLIA_MAPPING_PROPOSAL.json').read_text(encoding='utf8'))
        self.assertFalse(proposal['auto_apply'])
        self.assertFalse(proposal['production_modified'])
        stores=proposal['stores']
        self.assertEqual(len(stores),7)
        approved=[s for s in stores if s['proposal_status']=='VERIFIED_SOURCE_LISTING_PROPOSAL']
        self.assertEqual(len(approved),6)
        self.assertEqual(len({s['place_pair'] for s in approved}),6)
        for store in stores:self.assertEqual(canonical_place(store['canonical_url']),store['place_pair'])
        held=next(s for s in stores if s['proposal_status'].startswith('HELD'))
        self.assertEqual(held['registered_name'],'Saemaeul Ayud')
        target=next(s for s in stores if s['store_id']==held['duplicate_of_store_id'])
        self.assertEqual(held['place_pair'],target['place_pair'])

    def test_backfill_generation_conflict_never_overwrites_high_water(self):
        from review_source_attempt_journal import AttemptJournal
        store=str(uuid4())
        with tempfile.TemporaryDirectory() as tmp:
            left=AttemptJournal(Path(tmp)/'progress.sqlite3')
            right=AttemptJournal(Path(tmp)/'progress.sqlite3')
            old=left.backfill_progress(store)
            left.record_backfill_progress(store,old,200,reconcile_next=True)
            with self.assertRaisesRegex(ValueError,'BACKFILL_PROGRESS_GENERATION_CONFLICT'):
                right.record_backfill_progress(store,old,10,reconcile_next=False)
            self.assertEqual(left.backfill_progress(store)['max_observed'],200)
            self.assertTrue(left.backfill_progress(store)['reconcile_next'])
            left.close();right.close()



    def test_monotonic_control_requires_temporal_dominance_and_stable_ids(self):
        before,dates,samples=self.sort_samples()
        control_dates=['8 months ago']*4+['2 years ago']*4
        evidence=pilot.probe.behavioral_newest_evidence(before,control_dates,samples,contrast=True)
        self.assertTrue(evidence['verified'])
        self.assertGreater(evidence['clear_newer_than_control'],0)
        self.assertEqual(evidence['clear_older_than_control'],0)
        self.assertFalse(pilot.probe.behavioral_newest_evidence(before,control_dates,samples)['verified'])
        for labels in (['a week ago']*8,['a month ago']*8,[None]*8):
            self.assertFalse(pilot.probe.behavioral_newest_evidence(before,labels,samples,contrast=True)['verified'])



    def resume_fixture(self):
        tasks=[dict(store_id=str(uuid4()),name='Fixture '+str(i),country='Synthetic',pair='pair'+str(i),hold_reason=None) for i in range(5)]
        statuses=['PARTIAL_APPEND_CONFIRMED','NOT_ATTEMPTED','STORE_EXECUTION_ERROR','MAPPING_HELD','DAILY_COMPLETE']
        report=dict(mode='APPEND',capture_mode='recent',state='STOPPED',backend='fixture',
            stores=[dict(store_id=t['store_id'],store=t['name'],country=t['country'],place_pair=t['pair'],status=status,
                         database_writes='UNKNOWN' if status=='STORE_EXECUTION_ERROR' else False)
                    for t,status in zip(tasks,statuses)])
        return tasks,report

    def test_resume_skips_completed_and_held_prioritizes_interrupted(self):
        tasks,report=self.resume_fixture()
        selected,reconcile=batch.select_resume_tasks(tasks,report,'backfill','fixture')
        self.assertEqual([t['store_id'] for t in selected],[tasks[2]['store_id'],tasks[1]['store_id']])
        self.assertEqual(reconcile,{tasks[2]['store_id']})
        self.assertEqual(report['stores'][0]['status'],'PARTIAL_APPEND_CONFIRMED')
        changed=deepcopy(tasks);changed[2]['pair']='different'
        with self.assertRaisesRegex(ValueError,'MAPPING_CHANGED'):
            batch.select_resume_tasks(changed,report,'backfill','fixture')
        with self.assertRaisesRegex(ValueError,'SCOPE_INVALID'):
            batch.select_resume_tasks(tasks,report,'backfill','other backend')
        report['stores'][2]['status']='ACCESS_RESTRICTED_STOPPED'
        with self.assertRaisesRegex(ValueError,'MANUAL_REVIEW'):
            batch.select_resume_tasks(tasks,report,'recent','fixture')

    def test_bounded_sessions_and_global_budget_leave_remaining_unattempted(self):
        tasks,_=self.resume_fixture()
        contexts=[Mock(),Mock()]
        pw=Mock();pw.chromium.launch_persistent_context.side_effect=contexts
        results=[dict(status='NOT_ATTEMPTED') for _ in tasks]
        now=[0]
        def run(*args,**kwargs):
            self.assertEqual(kwargs['mode'],'recent')
            self.assertLessEqual(kwargs['deadline'],100)
            now[0]+=1
            return dict(status='DAILY_COMPLETE',database_writes=False)
        def sleep(seconds):now[0]+=seconds
        with patch.object(batch,'run_store',side_effect=run),patch.object(batch,'isolate_store_pages',return_value={'open_pages':1}),patch.object(batch,'safe_emit',return_value=None):
            stop=batch.execute_stores(pw,'profile',None,tasks,results,True,1,'recent',Mock(),
                deadline=100,store_seconds=2,clock=lambda:now[0],sleep=sleep)
        self.assertIsNone(stop)
        self.assertEqual(pw.chromium.launch_persistent_context.call_count,2)
        for context in contexts:context.close.assert_called_once()
        results=[dict(status='NOT_ATTEMPTED') for _ in tasks]
        pw.reset_mock()
        stop=batch.execute_stores(pw,'profile',None,tasks,results,True,1,'recent',Mock(),
            deadline=5,store_seconds=2,clock=lambda:6,sleep=Mock())
        self.assertEqual(stop,'BATCH_TIME_BUDGET')
        pw.chromium.launch_persistent_context.assert_not_called()
        self.assertTrue(all(r['status']=='NOT_ATTEMPTED' for r in results))

    def test_interruption_checkpoint_and_cleanup_error_preserve_primary_failure(self):
        tasks,_=self.resume_fixture()
        results=[dict(status='NOT_ATTEMPTED') for _ in tasks]
        pw=Mock();context=pw.chromium.launch_persistent_context.return_value
        context.close.side_effect=OSError(5,'sensitive-token reviewer text')
        checkpoint=Mock()
        with patch.object(batch,'run_store',side_effect=KeyboardInterrupt),patch.object(batch,'safe_emit',return_value=None):
            with self.assertRaises(KeyboardInterrupt):
                batch.execute_stores(pw,'profile',None,tasks,results,True,1,'backfill',checkpoint,
                    deadline=100,store_seconds=20,clock=lambda:0,sleep=Mock())
        self.assertEqual(results[0]['status'],'INTERRUPTED')
        self.assertEqual(results[0]['database_writes'],'UNKNOWN')
        self.assertEqual(results[1]['status'],'NOT_ATTEMPTED')
        detail=checkpoint.call_args.args[1][0]
        self.assertEqual(detail['errno'],5)
        self.assertNotIn('sensitive-token',json.dumps(detail))
        self.assertNotIn('reviewer text',json.dumps(detail))

    def test_error_codes_are_preserved_without_messages_or_secrets(self):
        import sqlite3
        error=sqlite3.OperationalError('database is locked')
        error.sqlite_errorcode=5;error.sqlite_errorname='SQLITE_BUSY'
        detail=pilot.probe.sanitized_error(error,'journal')
        self.assertEqual(detail['sqlite_errorname'],'SQLITE_BUSY')
        self.assertEqual(detail['sqlite_reason'],'database is locked')
        with patch('builtins.print',side_effect=BrokenPipeError(32,'credential reviewer-body')):
            detail=batch.safe_emit('prefix',{'payload':'do not log'})
        self.assertEqual(detail['errno_name'],'EPIPE')
        self.assertNotIn('credential',json.dumps(detail))

    def test_atomic_checkpoint_retries_sharing_error_but_preserves_previous_on_disk_error(self):
        import errno
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'report.json'
            batch.discovery.checkpoint(path,{'version':1})
            replace=os.replace
            calls=[0]
            def sharing(*args):
                calls[0]+=1
                if calls[0]<3:raise PermissionError(errno.EACCES,'temporary sharing')
                return replace(*args)
            with patch.object(batch.discovery.os,'replace',side_effect=sharing),patch.object(batch.discovery.time,'sleep'):
                batch.discovery.checkpoint(path,{'version':2})
            self.assertEqual(json.loads(path.read_text())['version'],2)
            with patch.object(batch.discovery.os,'replace',side_effect=OSError(errno.ENOSPC,'disk full')):
                with self.assertRaises(OSError):batch.discovery.checkpoint(path,{'version':3})
            self.assertEqual(json.loads(path.read_text())['version'],2)



    @unittest.skipUnless(os.name=='nt','Windows CLI')
    def test_resume_plan_only_actual_cli_never_launches_browser_or_writes(self):
        tasks,report=self.resume_fixture()
        for i,t in enumerate(tasks):t['key']='fixture-'+str(i)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'parent.json';path.write_text(json.dumps(report))
            def read_only(method,*args,**kwargs):
                self.assertEqual(method,'GET')
                return []
            with patch.object(sys,'argv',['batch','--target-url','https://fixture.supabase.co','--resume-from',str(path),'--mode','recent','--plan-only']), \
                 patch.object(pilot,'backend_config',return_value=('fixture','fixture','')), \
                 patch.object(batch.discovery,'load_active_stores',return_value=[]), \
                 patch.object(batch.discovery,'load_registry_stores',return_value=[]), \
                 patch.object(batch.discovery,'build_registered_plan',return_value=tasks), \
                 patch.object(production,'supabase_request',side_effect=read_only), \
                 patch.object(batch,'safe_emit') as output,patch.object(batch,'run_store') as run:
                self.assertEqual(batch.main(),0)
            run.assert_not_called()
            planned=output.call_args.args[1]
            self.assertEqual(len(planned['targets']),2)
            self.assertFalse(planned['browser_launched'])
            self.assertFalse(planned['database_writes'])
            self.assertEqual(json.loads(path.read_text()),report)



    def test_bootstrap_resume_keeps_original_scope_and_skips_bootstrapped_stores(self):
        tasks,report=self.resume_fixture()
        expected,_=batch.select_resume_tasks(tasks,report,'backfill','fixture')
        selected,reconcile=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertEqual(selected,expected)
        self.assertEqual(reconcile,{tasks[2]['store_id']})
        report['capture_mode']='bootstrap'
        report['stores'][2].update(status='FRONTIER_BOOTSTRAPPED',database_writes=True)
        selected,_=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertEqual([t['store_id'] for t in selected],[tasks[1]['store_id']])
        report['stores'][1]['status']='BOOTSTRAP_INCOMPLETE'
        selected,_=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertEqual([t['store_id'] for t in selected],[tasks[1]['store_id']])

    def test_verified_ayud_resolution_is_bound_to_exact_active_registry_source(self):
        v=pilot.probe.VERIFIED_AYUD_SOURCE
        row=dict(id=v['id'],store_name=v['store_name'],country=v['country'],google_maps_url=v['source_url'],is_active=True)
        original=deepcopy(row)
        plan=batch.discovery.build_registered_plan([row])[0]
        self.assertIsNone(plan['hold_reason']);self.assertEqual(plan['url'],v['canonical_url'])
        self.assertEqual(plan['pair'],'0x5d969357e0a147af:0xd2812f2a7940c334')
        self.assertNotEqual(plan['pair'],'0x5d969326f6301cef:0x90899d73cbacfe34')
        key='verified-ayud-fixture'
        pilot.probe.STORE_CONFIG[key]=dict(url=v['canonical_url'],registered_store=dict(id=row['id'],name=row['store_name'],country=row['country']))
        try:
            with patch.object(pilot.probe,'audit_db_get',return_value=([row],1)):
                self.assertEqual(pilot.probe.verified_db_store(None,key),row)
            for changed in (dict(row,id=str(uuid4())),dict(row,store_name='Other'),dict(row,country='Other'),
                            dict(row,is_active=False),dict(row,google_maps_url='https://maps.app.goo.gl/TZkBdJpNoYyAXbVB8')):
                self.assertIsNone(batch.discovery.canonical_place(pilot.probe.registered_maps_url(changed)))
                with patch.object(pilot.probe,'audit_db_get',return_value=([changed],1)):
                    with self.assertRaises(ValueError):pilot.probe.verified_db_store(None,key)
        finally:pilot.probe.STORE_CONFIG.pop(key,None)
        self.assertEqual(row,original)

    def test_resume_excludes_only_verified_inactive_unattempted_mapping_holds(self):
        tasks,report=self.resume_fixture();retired=tasks[3]
        url='https://www.google.com/maps/place/fixture/data=!4m2!3m1!1s0x3:0x4'
        report['stores'][3]['place_pair']='0x3:0x4'
        inactive=[dict(id=retired['store_id'],store_name=retired['name'],country=retired['country'],google_maps_url=url,is_active=False)]
        active=[t for t in tasks if t is not retired]
        selected,_=batch.select_resume_tasks(active,report,'bootstrap','fixture',inactive_stores=inactive)
        self.assertEqual({t['store_id'] for t in selected},{tasks[1]['store_id'],tasks[2]['store_id']})
        with self.assertRaisesRegex(ValueError,'MAPPING_CHANGED'):
            batch.select_resume_tasks(active,report,'bootstrap','fixture')
        for changed in (dict(inactive[0],store_name='Other'),dict(inactive[0],google_maps_url=url.replace('0x3:0x4','0x5:0x6'))):
            with self.assertRaisesRegex(ValueError,'MAPPING_CHANGED'):
                batch.select_resume_tasks(active,report,'bootstrap','fixture',inactive_stores=[changed])
        report['stores'][3]['database_writes']='UNKNOWN'
        with self.assertRaisesRegex(ValueError,'RECONCILIATION'):
            batch.select_resume_tasks(active,report,'bootstrap','fixture',inactive_stores=inactive)

    def test_deactivated_receipt_check_is_read_only_and_never_hides_pending_writes(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'journal.sqlite3';sid=str(uuid4())
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE source_requests(store_id TEXT,result TEXT)')
                db.execute('INSERT INTO source_requests VALUES (?,NULL)',(sid,))
            db.close()
            before=path.read_bytes()
            with self.assertRaisesRegex(ValueError,'PENDING_RECEIPT'):
                batch.verify_deactivated_receipts(path,{sid})
            self.assertEqual(path.read_bytes(),before)
            batch.verify_deactivated_receipts(path,{str(uuid4())})
            self.assertEqual(path.read_bytes(),before)

    def test_explicit_bootstrap_includes_newly_verified_ayud_without_rerunning_completed(self):
        v=pilot.probe.VERIFIED_AYUD_SOURCE
        task=batch.discovery.build_registered_plan([dict(id=v['id'],store_name=v['store_name'],country=v['country'],google_maps_url=v['source_url'],is_active=True)])[0]
        previous=dict(mode='APPEND',capture_mode='recent',state='FINISHED',backend='fixture',stores=[dict(store_id=task['store_id'],store=task['name'],country=task['country'],place_pair=None,status='MAPPING_HELD',reason='SHORT_LINK_REQUIRES_VERIFIED_CANONICAL_URL',database_writes=False)])
        self.assertEqual(batch.select_resume_tasks([task],previous,'bootstrap','fixture')[0],[task])
        self.assertEqual(batch.select_resume_tasks([task],previous,'recent','fixture')[0],[])
        previous['stores'][0]['reason']='UNAPPROVED_OTHER_MAPPING_CHANGE'
        self.assertEqual(batch.select_resume_tasks([task],previous,'bootstrap','fixture')[0],[])

    def test_inactive_registry_loader_is_verified_get_only(self):
        row=dict(id=str(uuid4()),store_name='Inactive fixture',country='Synthetic',google_maps_url='https://example.invalid',is_active=False)
        with patch.object(pilot.probe,'audit_db_get',return_value=([row],1)) as get:
            self.assertEqual(batch.discovery.load_registry_stores(None,active=False),[row])
            self.assertEqual(get.call_args.args[2]['is_active'],'eq.false')
            with self.assertRaisesRegex(ValueError,'IDENTITY_CONFLICT'):batch.discovery.load_active_stores(None)


    def sort_samples(self):
        before=['old'+str(i) for i in range(8)]
        before_dates=['2 years ago','a week ago']+['a month ago']*6
        ids=['new'+str(i) for i in range(30)]
        dates=['a week ago']+['a month ago']*9+['6 months ago']*10+['2 years ago']*10
        return before,before_dates,[(ids[:10],dates[:10]),(ids,dates),(ids[:],dates[:])]

    def test_behavioral_sort_requires_changed_ids_stable_head_and_dates(self):
        before,dates,samples=self.sort_samples()
        result=pilot.probe.behavioral_newest_evidence(before,dates,samples)
        self.assertTrue(result['verified'])
        self.assertFalse(result['full_coverage_verified'])
        self.assertTrue(pilot.probe.newest_sort_verified('NEWEST_SORT_BEHAVIOR_VERIFIED'))
        self.assertFalse(pilot.probe.newest_sort_verified('NEWEST_SORT_ACTION_OBSERVED_ONLY'))

    def test_click_or_relative_date_order_alone_never_verifies_sort(self):
        before,dates,samples=self.sort_samples()
        self.assertFalse(pilot.probe.behavioral_newest_evidence(before,dates,samples[:1])['verified'])
        self.assertFalse(pilot.probe.behavioral_newest_evidence(before,['a week ago']*8,samples)['verified'])
        ids,labels=samples[-1]
        self.assertFalse(pilot.probe.behavioral_newest_evidence(ids,labels,samples)['verified'])

    def test_behavioral_sort_rejects_unknown_inverted_and_same_band_dates(self):
        before,dates,samples=self.sort_samples()
        for labels in ([None]*30,['2 years ago']+['a week ago']*29,['a month ago']*30):
            self.assertFalse(pilot.probe.behavioral_newest_evidence(before,dates,[(samples[-1][0],labels)]*2)['verified'])

    def test_behavioral_sort_rejects_reordered_duplicate_or_missing_ids(self):
        before,dates,samples=self.sort_samples()
        ids,labels=samples[-1]
        for changed in (list(reversed(ids)),[ids[0]]*30,None):
            self.assertFalse(pilot.probe.behavioral_newest_evidence(before,dates,[samples[-1],(changed,labels)])['verified'])

    def test_tied_head_requires_bounded_discriminating_tail_not_fabricated_tie_order(self):
        before,dates,_=self.sort_samples()
        ids=['tied'+str(i) for i in range(60)]
        tied=['a day ago']*30
        labels=tied+['a month ago']*15+['2 years ago']*15
        self.assertFalse(pilot.probe.behavioral_newest_evidence(before,dates,[(ids[:30],tied)]*2)['verified'])
        self.assertTrue(pilot.probe.behavioral_newest_evidence(before,dates,[(ids,labels)]*2)['verified'])
        for bad in ([None]+labels[1:],['2 years ago']+labels[1:]):
            self.assertFalse(pilot.probe.behavioral_newest_evidence(before,dates,[(ids,bad)]*2)['verified'])
        # A shared first review is allowed only with a discriminating changed order.
        self.assertTrue(pilot.probe.behavioral_newest_evidence([ids[0]]+before, ['2 years ago']+dates,[(ids,labels)]*2)['verified'])

    def test_observed_same_unit_numeric_labels_preserve_ordinal_evidence_without_timestamps(self):
        for unit in ('month','year'):
            labels=[f'a {unit} ago']*10+[f'2 {unit}s ago']*10+[f'3 {unit}s ago']*10
            check=pilot.probe.displayed_age_evidence(labels)
            self.assertTrue(check['displayed_order_consistent'])
            self.assertFalse(check['absolute_dates_verified'])
            self.assertFalse(check['publication_order_verified'])
            self.assertGreater(pilot.probe.displayed_age_evidence(labels[::-1])['clear_inversions'],0)
            ids=['ordinal'+str(i) for i in range(30)]
            self.assertTrue(pilot.probe.behavioral_newest_evidence(['before'+str(i) for i in range(8)],
                [f'3 {unit}s ago',f'a {unit} ago']+[f'2 {unit}s ago']*6,[(ids,labels)]*2)['verified'])
            self.assertFalse(pilot.probe.behavioral_newest_evidence(ids,labels,[(ids,labels)]*2)['verified'])
        self.assertFalse(pilot.probe.displayed_age_evidence(['a month ago']*30)['displayed_order_consistent'])

    def test_small_observation_generation_and_pending_guard_are_atomic(self):
        from review_source_attempt_journal import AttemptJournal
        with tempfile.TemporaryDirectory() as tmp:
            a=AttemptJournal(Path(tmp)/'small.sqlite3');b=AttemptJournal(Path(tmp)/'small.sqlite3')
            sid=str(uuid4());ids=['a'*64,'b'*64]
            try:
                a.record_progress(sid,ids,set(),{},small_feed_generation=0,unknown_history=True)
                before=a.small_feed(sid)
                with self.assertRaisesRegex(ValueError,'GENERATION_CONFLICT'):
                    b.record_progress(sid,['c'*64],set(),{},small_feed_generation=0)
                self.assertEqual(a.small_feed(sid),before)
                self.assertNotIn('c'*64,a.backlog(sid))
                a.prepare_request(dict(p_operation_id=str(uuid4()),p_store_id=sid,p_items=[],p_finalize=None))
                with self.assertRaisesRegex(ValueError,'PENDING_REQUEST'):
                    a.record_progress(sid,ids,set(),{},small_feed_generation=1)
                self.assertEqual(a.small_feed(sid),before)
                self.assertIsNone(a.frontier(sid))
                with a.db:a.db.execute('UPDATE small_feed_observations SET ids=? WHERE store_id=?',('["invalid"]',sid))
                with self.assertRaisesRegex(ValueError,'OBSERVATION_INVALID'):a.small_feed(sid)
            finally:a.close();b.close()

    def test_small_feed_requires_exact_stable_complete_ids_and_rechecked_total(self):
        ids=[f'{i:064x}' for i in range(4)]
        self.assertTrue(pilot.probe.small_feed_verified(ids,ids,4,4))
        complete=[f'{i:064x}' for i in range(125)]
        self.assertTrue(pilot.probe.small_feed_verified(complete,complete,125,125))
        for a,b,n,total in [(ids,ids,5,5),(ids,ids,4,5),(ids,ids[::-1],4,4),
                            ([ids[0]]*4,[ids[0]]*4,4,4),(ids,ids,251,251),([],[],0,0),
                            (['bad'],['bad'],1,1)]:
            self.assertFalse(pilot.probe.small_feed_verified(a,b,n,total))
        self.assertEqual(pilot.probe.wheel_step('adaptive',True,686,full_feed=True),2744)
        self.assertEqual(pilot.probe.wheel_step('adaptive',True,686),1372)
        self.assertEqual(pilot.probe.wheel_step('adaptive',False,686,full_feed=True),900)

    def test_sort_failure_resume_is_allowlisted_and_preserves_completed_scope(self):
        tasks,report=self.resume_fixture()
        report['capture_mode']='bootstrap'
        report['stores'][1]['status']='NEWEST_SORT_ACTION_OBSERVED_ONLY'
        report['stores'][2].update(status='FRONTIER_BOOTSTRAPPED',database_writes=True)
        selected,_=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertEqual([t['store_id'] for t in selected],[tasks[1]['store_id']])
        report['stores'][1]['status']='ACCESS_RESTRICTED_STOPPED'
        with self.assertRaisesRegex(ValueError,'MANUAL_REVIEW'):
            batch.select_resume_tasks(tasks,report,'bootstrap','fixture')

    def test_only_explicit_bootstrap_can_retry_verified_small_partial_from_daily_checkpoint(self):
        tasks,report=self.resume_fixture()
        report['stores'][0].update(status='PARTIAL_NO_READY_ROWS',small_full_feed_verified=True,daily_status='PARTIAL',daily_unresolved=2)
        selected,_=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertIn(tasks[0],selected);self.assertNotIn(tasks[3],selected);self.assertNotIn(tasks[4],selected)
        selected,_=batch.select_resume_tasks(tasks,report,'recent','fixture')
        self.assertNotIn(tasks[0],selected)
        report['stores'][0]['small_full_feed_verified']=False
        selected,_=batch.select_resume_tasks(tasks,report,'bootstrap','fixture')
        self.assertNotIn(tasks[0],selected)

    def test_behavioral_browser_probe_is_bounded_and_context_guarded(self):
        before,dates,samples=self.sort_samples()
        page=Mock()
        with patch.object(pilot.probe,'blocked',return_value=False), \
             patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True), \
             patch.object(pilot.probe,'ordered_date_sample',return_value=samples[-1]):
            result=pilot.probe.verify_behavioral_newest(page,'thailand',Mock(),before,dates,[])
            self.assertEqual(result,'NEWEST_SORT_BEHAVIOR_VERIFIED')
            page.mouse.click.assert_not_called()
            page.wait_for_timeout.assert_called_once_with(1800)
        with patch.object(pilot.probe,'blocked',return_value=True):
            self.assertEqual(pilot.probe.verify_behavioral_newest(page,'thailand',Mock(),before,dates,[]),
                             'ACCESS_RESTRICTED_STOPPED')

    def test_transient_empty_sort_result_waits_without_accepting_or_scrolling_stale_pane(self):
        before,dates,samples=self.sort_samples();page=Mock()
        with patch.object(pilot.probe,'blocked',return_value=False), \
             patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True), \
             patch.object(pilot.probe,'ordered_date_sample',side_effect=[(None,[]),samples[-1],samples[-1]]):
            result=pilot.probe.verify_behavioral_newest(page,'fixture',Mock(),before,dates,[])
        self.assertEqual(result,'NEWEST_SORT_BEHAVIOR_VERIFIED')
        page.mouse.wheel.assert_not_called()
        self.assertEqual([c.args[0] for c in page.wait_for_timeout.call_args_list],[1200,1800])

    def test_permanently_empty_sort_feed_is_bounded_and_never_verified(self):
        before,dates,_=self.sort_samples();page=Mock();proof=[]
        with patch.object(pilot.probe,'blocked',return_value=False), \
             patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True), \
             patch.object(pilot.probe,'ordered_date_sample',return_value=(None,[])), \
             patch.object(pilot.probe,'reveal_initial_cards',return_value='SUMMARY_PANE_UNVERIFIED') as reveal:
            result=pilot.probe.verify_behavioral_newest(page,'fixture',Mock(),before,dates,proof)
        self.assertEqual(result,'NEWEST_SORT_ACTION_OBSERVED_ONLY')
        self.assertEqual(page.wait_for_timeout.call_count,pilot.probe.NEWEST_BEHAVIOR_ROUNDS)
        page.mouse.wheel.assert_not_called()
        self.assertEqual(reveal.call_count,3)
        self.assertTrue(all(p['reason']=='CARD_IDS_NOT_AVAILABLE' for p in proof if p['stage']=='behavioral_feed_wait'))

    def test_post_sort_empty_feed_reuses_verified_summary_reveal_then_requires_order_evidence(self):
        before,dates,samples=self.sort_samples();page=Mock();proof=[]
        with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True), \
             patch.object(pilot.probe,'ordered_date_sample',side_effect=[(None,[]),(None,[]),samples[-1],samples[-1]]), \
             patch.object(pilot.probe,'reveal_initial_cards',return_value='SUMMARY_PANE_WHEEL') as reveal:
            status=pilot.probe.verify_behavioral_newest(page,'fixture',Mock(),before,dates,proof)
        self.assertEqual(status,'NEWEST_SORT_BEHAVIOR_VERIFIED')
        reveal.assert_called_once()
        self.assertTrue(proof[-1]['verified']);self.assertFalse(proof[-1]['full_coverage_verified'])

    def test_actionable_rejection_is_one_primary_category(self):
        raw=card('rejected')
        proof=evidence([raw])[hashlib.sha256(b'rejected').hexdigest()]
        cases=[({},'body_audit_missing'),
               (dict(proof,click_error=True,more_remaining=1),'body_control_click_failed'),
               (dict(proof,more_remaining=1,original_remaining=1),'more_control_unresolved'),
               (dict(proof,original_remaining=1),'original_control_unresolved'),
               (dict(proof,more_verified=False),'more_resolution_unverified'),
               (dict(proof,original_verified=False),'original_resolution_unverified'),
               (dict(proof,scope='AMBIGUOUS'),'customer_body_scope_unverified'),
               (dict(proof,fingerprint=b'changed'),'body_changed_after_audit')]
        for value,reason in cases:
            with self.subTest(reason=reason):
                writer=self.planning_writer()
                self.assertEqual(writer.plan([raw],{hashlib.sha256(b'rejected').hexdigest():value}),[])
                self.assertEqual(list(writer.held.values()),[reason])
        self.assertEqual(pilot.acceptance_rejection(dict(raw,author='',rating=None),{}),'author_missing')
        self.assertEqual(pilot.acceptance_rejection(dict(raw,rating=None),{}),'rating_missing_or_invalid')

    def test_resolved_more_and_unchanged_original_reach_actual_writer(self):
        raw=card('controls')
        page=Mock()
        node=Mock()
        page.locator.return_value.evaluate_all.return_value=['controls']
        page.locator.return_value.nth.return_value=node
        node.get_attribute.return_value='controls'
        opened={'more':True,'original':True}
        more,original=Mock(),Mock()
        more.click.side_effect=lambda **kw:opened.update(more=False)
        original.click.side_effect=lambda **kw:opened.update(original=False)
        def control(card,pattern):
            which='more' if pattern is pilot.probe.MORE_LABEL else 'original'
            return ((more if which=='more' else original),1,0) if opened[which] else (None,0,0)
        fingerprint=hashlib.sha256(raw['body'].encode()).digest()
        proof={}
        with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True),patch.object(pilot.probe,'body_control',side_effect=control), \
             patch.object(pilot.probe,'body_snapshot',return_value=(len(raw['body']),fingerprint,'PRIMARY')), \
             patch.object(pilot.probe,'detail_measure',return_value=1):
            metrics=pilot.probe.audit_body_sample(page,'synthetic',Mock(),evidence_sink=proof)
        self.assertEqual(metrics['more_length_increased'],0)
        self.assertEqual(metrics['original_text_changed'],0)
        value=proof[hashlib.sha256(b'controls').hexdigest()]
        self.assertTrue(value['more_verified'])
        self.assertTrue(value['original_verified'])
        self.assertEqual(len(self.planning_writer().plan([raw],proof)),1)
        value['original_remaining']=1
        self.assertEqual(self.planning_writer().plan([raw],proof),[])

    def test_displayed_body_policy_keeps_translation_and_never_checks_original_control(self):
        for body in ('English translation', 'ภาษาไทย'):
            with self.subTest(body=body):
                raw=card('displayed',body=body)
                page,node,more=Mock(),Mock(),Mock()
                page.locator.return_value.evaluate_all.return_value=['displayed']
                page.locator.return_value.nth.return_value=node
                node.get_attribute.return_value='displayed'
                opened={'more':True}
                more.click.side_effect=lambda **kw:opened.update(more=False)
                def control(card,pattern):
                    self.assertIs(pattern,pilot.probe.MORE_LABEL)
                    return (more,1,0) if opened['more'] else (None,0,0)
                fingerprint=hashlib.sha256(body.encode()).digest()
                proof={}
                with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
                     patch.object(pilot.probe,'selected',return_value=True),patch.object(pilot.probe,'body_control',side_effect=control), \
                     patch.object(pilot.probe,'body_snapshot',return_value=(len(body),fingerprint,'PRIMARY')), \
                     patch.object(pilot.probe,'detail_measure',return_value=1):
                    metrics=pilot.probe.audit_body_sample(page,'synthetic',Mock(),evidence_sink=proof,preserve_displayed=True)
                more.click.assert_called_once()
                self.assertEqual(metrics['original_control_evidence'],'SKIPPED_BY_DISPLAYED_BODY_POLICY')
                value=proof[hashlib.sha256(b'displayed').hexdigest()]
                self.assertEqual(value['body_policy'],'displayed')
                self.assertIsNone(value['original_remaining'])
                self.assertIsNone(value['original_verified'])
                self.assertIsNone(pilot.acceptance_rejection(raw,value))
                self.assertEqual(len(self.planning_writer().plan([raw],proof)),1)
                self.assertEqual(pilot.acceptance_rejection(raw,dict(value,more_remaining=1)),'more_control_unresolved')
                self.assertEqual(pilot.acceptance_rejection(raw,dict(value,fingerprint=b'changed')),'body_changed_after_audit')
                self.assertEqual(pilot.acceptance_rejection(dict(raw,body=''),value),'rating_only_unverified')

    def test_rating_only_more_requires_resolved_details_and_structural_evidence(self):
        for details_after in (0,3):
            with self.subTest(details_after=details_after):
                raw=card('rating-details',body='')
                raw['body_scope']='NOT_DETECTED'
                page,node,button=Mock(),Mock(),Mock()
                page.locator.return_value.evaluate_all.return_value=[raw['source_id']]
                page.locator.return_value.nth.return_value=node
                node.get_attribute.return_value=raw['source_id']
                node.evaluate.return_value=True
                state={'more':True}
                button.click.side_effect=lambda **kw:state.update(more=False)
                def control(card,pattern):
                    return (button,1,0) if pattern is pilot.probe.MORE_LABEL and state['more'] else (None,0,0)
                proof={}
                with patch.object(pilot.probe,'blocked',return_value=False),patch.object(pilot.probe,'same_place',return_value=True), \
                     patch.object(pilot.probe,'selected',return_value=True),patch.object(pilot.probe,'body_control',side_effect=control), \
                     patch.object(pilot.probe,'body_snapshot',return_value=(0,None,'NOT_DETECTED')), \
                     patch.object(pilot.probe,'detail_measure',side_effect=[0,details_after]):
                    pilot.probe.audit_body_sample(page,'synthetic',Mock(),evidence_sink=proof)
                planned=self.planning_writer().plan([raw],proof)
                self.assertEqual(len(planned),int(details_after>0))
                if planned:
                    self.assertFalse(planned[0]['row']['has_text'])

    @unittest.skipUnless(shutil.which('node'),'Node required for DOM acceptance fixture')
    def test_rating_only_accepts_span_rating_but_rejects_hidden_or_unknown_body(self):
        tree=ast.parse(Path(pilot.probe.__file__).read_text(encoding='utf8'))
        function=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='rating_only_structure')
        source=next(n.value for n in ast.walk(function) if isinstance(n,ast.Constant) and isinstance(n.value,str))
        js=r'''
const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
global.NodeFilter={SHOW_TEXT:4};
        for (const mode of ['rating','hidden','unknown','more','details','owner_more']) {
  const textNodes=['unknown','details'].includes(mode)?[{textContent:'Unrecognized customer content',parentElement:{getClientRects:()=>[1],closest:s=>mode==='details'&&s==='.RfDO5c'?{querySelector:()=>null}:null}}]:[];
  global.document={createTreeWalker:()=>({nextNode:()=>textNodes.shift()||null})};
  const rating={getClientRects:()=>[1],closest:()=>null,getAttribute:()=> '5 stars'};
  const card={
    querySelector:sel=>sel==='.d4r55'?{}:null,
    querySelectorAll:sel=>sel==='[aria-label]'?[rating]:
      sel==='.wiI7pd,.MyEned'&&mode==='hidden'?[{closest:()=>null}]:
      sel==='button,[role="button"]'&&['more','owner_more'].includes(mode)?[{getClientRects:()=>[1],closest:()=>mode==='owner_more'?{}:null,innerText:'More'}]:[]
  };
  console.log(JSON.stringify([mode,eval('('+source+')')(card)]));
}
'''
        result=subprocess.run(['node','-e',js],input=json.dumps(source),text=True,capture_output=True,check=True)
        self.assertEqual(dict(json.loads(line) for line in result.stdout.splitlines()),
                         dict(rating=True,hidden=False,unknown=False,more=False,details=True,owner_more=True))

    @unittest.skipUnless(shutil.which('node'),'Node required for DOM control fixture')
    def test_details_only_more_is_associated_but_owner_more_is_excluded(self):
        tree=ast.parse(Path(pilot.probe.__file__).read_text(encoding='utf8'))
        function=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='body_control')
        source=next(n.args[0].value for n in ast.walk(function) if isinstance(n,ast.Call)
                    and isinstance(n.func,ast.Attribute) and n.func.attr=='evaluate_all')
        js=r'''
const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
global.Node={DOCUMENT_POSITION_FOLLOWING:4};
for(const mode of ['details','owner','unknown']){
 const card={querySelectorAll:()=>[]};
 const region={parentElement:card,querySelector:()=>mode==='unknown'?null:{},querySelectorAll:()=>[]};
 const button={tagName:'BUTTON',classList:{contains:()=>true},hasAttribute:()=>true,
  parentElement:region,getClientRects:()=>[1],contains:()=>false,
  closest:s=>s==='.jftiEf[data-review-id]'?card:mode==='owner'?{}:null};
 console.log(JSON.stringify([mode,eval('('+source+')')([button])]));
}
'''
        result=subprocess.run(['node','-e',js],input=json.dumps(source),text=True,capture_output=True,check=True)
        rows=dict(json.loads(line) for line in result.stdout.splitlines())
        self.assertEqual(len(rows['details']['accepted']),1)
        self.assertEqual(rows['owner']['excluded'],1)
        self.assertEqual(rows['unknown']['unresolved'],1)

    @unittest.skipUnless(shutil.which('node'),'Node required for observed details fixture')
    def test_ayud_more_counts_observed_group_and_wait_labels_not_values_or_owner_text(self):
        tree=ast.parse(Path(pilot.probe.__file__).read_text(encoding='utf8'))
        function=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='detail_measure')
        source=next(n.args[0].value for n in ast.walk(function) if isinstance(n,ast.Call)
                    and isinstance(n.func,ast.Attribute) and n.func.attr=='evaluate')
        js=r'''
const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
for(const mode of ['before','after','unrelated','owner','hidden','body']){
 const labels=mode==='before'?['Price per person','₮20,000–40,000…']:
   mode==='unrelated'?['3-4 people','No wait','Wait time is unrelated prose','Group size preference']:
   ['Price per person','₮20,000–40,000','Group size','3-4 people','Wait time','No wait'];
 const nodes=labels.map(innerText=>({innerText,children:[],getClientRects:()=>mode==='hidden'?[]:[1],
   closest:()=>['owner','body'].includes(mode)?{}:null}));
 const card={querySelectorAll:()=>nodes};
 console.log(JSON.stringify([mode,eval('('+source+')')(card)]));
}
'''
        result=subprocess.run(['node','-e',js],input=json.dumps(source),text=True,capture_output=True,check=True)
        self.assertEqual(dict(json.loads(line) for line in result.stdout.splitlines()),
                         dict(before=1,after=3,unrelated=0,owner=0,hidden=0,body=0))

    def test_journal_refuses_a_different_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal=pilot.AttemptJournal(Path(tmp)/'journal.sqlite3')
            try:
                journal.bind_backend('https://synthetic-a.supabase.co')
                journal.bind_backend('https://synthetic-a.supabase.co')
                with self.assertRaisesRegex(ValueError,'JOURNAL_BACKEND_MISMATCH'):
                    journal.bind_backend('https://synthetic-b.supabase.co')
            finally:
                journal.close()

    def test_unknown_date_and_distinct_same_author_are_retained(self):
        writer = pilot.SourceWriter.__new__(pilot.SourceWriter)
        writer.store = dict(id=str(uuid4()),store_name='Fixture',sv='A',country='Synthetic')
        writer.history, writer.known, writer.linked_rows, writer.held, writer.run_id = {},set(),set(),{},None
        rows = [card('one',date=None),card('two',body='Different')]
        items = writer.plan(rows,evidence(rows))
        self.assertEqual(len(items),2)
        self.assertIsNone(items[0]['row']['review_date'])
        self.assertEqual(items[0]['row']['review_date_source'],'unknown')
        self.assertNotEqual(items[0]['row']['review_key'],items[1]['row']['review_key'])

    def test_missing_text_is_not_rating_only(self):
        writer = pilot.SourceWriter.__new__(pilot.SourceWriter)
        writer.store = dict(id=str(uuid4()),store_name='Fixture',sv='A',country='Synthetic')
        writer.history, writer.known, writer.linked_rows, writer.held, writer.run_id = {},set(),set(),{},None
        raw = card('empty',body='')
        self.assertEqual(writer.plan([raw],evidence([raw])),[])
        raw['body_absence_evidence']='NO_KNOWN_TEXT_NODES'
        self.assertFalse(writer.plan([raw],evidence([raw]))[0]['row']['has_text'])


@unittest.skipUnless(os.environ.get('SV_WRITER_TEST_API'),'isolated PostgREST fixture required')
class StorageTests(unittest.TestCase):
    def api(self, method, table, query=None, body=None, prefer=None):
        base=os.environ['SV_WRITER_TEST_API']
        assert urlsplit(base).hostname=='127.0.0.1'
        headers={'Authorization':'Bearer '+os.environ['SV_WRITER_TEST_TOKEN'],
                 'Content-Type':'application/json','Prefer':prefer or 'return=representation'}
        url=base+'/'+table+('?' + urlencode(query) if query else '')
        with urlopen(Request(url, data=json.dumps(body).encode() if body is not None else None,
                             headers=headers,method=method),timeout=10) as response:
            text=response.read()
        return json.loads(text) if text else None

    def setUp(self):
        marker=self.api('GET','sv_writer_fixture')
        self.assertEqual(marker,[{'marker':os.environ['SV_WRITER_TEST_MARKER']}])
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=dict(id=str(uuid4()),store_name='Synthetic fixture '+str(uuid4()),sv='A',country='Synthetic',is_active=True)
        self.api('POST','stores',body=self.store)
        self.patch=patch.object(production,'supabase_request',side_effect=self.api)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.history_patch=patch.object(pilot,'history_snapshot',side_effect=lambda config,store,**kwargs:{
            row['review_key']:pilot.probe.normalize_history_row(row) for row in self.api('GET','reviews',query={'store_id':'eq.'+store['id']})})
        self.history_patch.start()
        self.addCleanup(self.history_patch.stop)
        self.writers=[]
        self.addCleanup(lambda:[w.journal.close() for w in self.writers])

    def writer(self):
        writer=pilot.SourceWriter(None,self.store,Path(self.tmp.name)/'journal.sqlite3',commit=True)
        self.writers.append(writer)
        return writer

    def saved(self):
        return self.api('GET','reviews',query={'store_id':'eq.'+self.store['id'],'order':'id.asc'})

    def test_duplicate_source_and_idempotent_replay_preserve_first_payload(self):
        writer=self.writer()
        raw=card('stable')
        writer.append([raw,raw],evidence([raw]))
        before=self.saved()
        edited=card('stable',body='Changed payload')
        self.writer().append([edited],evidence([edited]))
        self.assertEqual(self.saved(),before)
        self.assertEqual(len(before),1)

    def test_distinct_same_author_rating_only_and_unknown_date(self):
        writer=self.writer()
        rows=[card('one'),card('two',body='Second review'),card('empty',body='',date=None)]
        rows[-1]['body_absence_evidence']='NO_KNOWN_TEXT_NODES'
        writer.append(rows,evidence(rows))
        saved=self.saved()
        self.assertEqual(len(saved),3)
        empty=next(r for r in saved if not r['has_text'])
        self.assertEqual(empty['text'],'')
        self.assertIsNone(empty['review_date'])
        self.assertEqual(empty['review_date_source'],'unknown')

    def test_interrupted_chunk_and_lost_response_recover_after_process_restart(self):
        writer=self.writer()
        raw=card('first')
        writer.append([raw],evidence([raw]))
        before=self.saved()
        second=card('second',body='Other')
        real=self.api
        def lose_response(method,table,**kwargs):
            result=real(method,table,**kwargs)
            if table=='rpc/append_review_sources':
                raise OSError('synthetic response loss')
            return result
        with patch.object(production,'supabase_request',side_effect=lose_response):
            with self.assertRaises(OSError): writer.append([second],evidence([second]))
        self.assertEqual(len(writer.journal.pending_requests(self.store['id'])),1)
        writer.journal.close()
        self.writers.remove(writer)
        child = '''
import json,os
from pathlib import Path
from unittest.mock import patch
import test_live_source_writer as tests
case=tests.StorageTests()
store=json.loads(os.environ['SV_TEST_STORE'])
with patch.object(tests.production,'supabase_request',side_effect=case.api), patch.object(
    tests.pilot,'history_snapshot',side_effect=lambda config,s:{r['review_key']:r for r in case.api('GET','reviews',query={'store_id':'eq.'+s['id']})}):
    writer=tests.pilot.SourceWriter(None,store,Path(os.environ['SV_TEST_JOURNAL']),commit=True)
    assert writer.journal.pending_requests(store['id'])==[]
    writer.journal.close()
'''
        completed=subprocess.run([sys.executable,'-B','-c',child],cwd=Path(__file__).resolve().parent,
            env={**os.environ,'SV_TEST_STORE':json.dumps(self.store),'SV_TEST_JOURNAL':str(Path(self.tmp.name)/'journal.sqlite3')},
            capture_output=True,text=True)
        self.assertEqual(completed.returncode,0,completed.stderr)
        recovered=self.writer()
        self.assertEqual(recovered.journal.pending_requests(self.store['id']),[])
        self.assertEqual(len(self.saved()),2)
        self.assertTrue(all(r in self.saved() for r in before))
        recovered.append([second],evidence([second]))
        self.assertEqual(len(self.saved()),2)

    def test_request_loss_before_commit_replays_exact_envelope(self):
        writer=self.writer()
        raw=card('lost-before-commit')
        with patch.object(production,'supabase_request',side_effect=OSError('offline')):
            with self.assertRaises(OSError):writer.append([raw],evidence([raw]))
        self.assertEqual(len(self.saved()),0)
        self.writer()
        self.assertEqual(len(self.saved()),1)

    def test_legacy_link_preserves_every_historical_field_and_key(self):
        writer=self.writer()
        raw=card('legacy')
        item=writer.plan([raw],evidence([raw]))[0]
        item['row']['review_key']='a'*64
        self.api('POST','reviews',body=item['row'])
        before=self.saved()
        self.writer().append([raw],evidence([raw]))
        self.assertEqual(self.saved(),before)
        self.assertEqual(len(self.writer().known),1)

    def test_relative_date_drift_links_unique_body_without_historical_changes(self):
        writer=self.writer()
        original=card('old-date',date='2 days ago')
        old=writer.plan([original],evidence([original]))[0]['row']
        self.api('POST','reviews',body=old)
        before=self.saved()
        current=card('live-source',date='3 weeks ago',author='SYNTHETIC REVIEWER')
        writer=self.writer()
        writer.append([current],evidence([current]))
        self.assertEqual(self.saved(),before)
        self.assertEqual(writer.outcomes,{'linked_legacy':1})
        self.assertFalse(writer.held)

    def test_legacy_date_fallback_preserves_the_rpc_preimage(self):
        writer=self.writer()
        raw=card('fallback')
        old=writer.plan([raw],evidence([raw]))[0]['row']
        old.update(date='',relative_date='2 days ago')
        self.api('POST','reviews',body=old)
        before=self.saved()
        current=card('new-live-id',date='3 weeks ago')
        writer=self.writer()
        writer.append([current],evidence([current]))
        self.assertEqual(self.saved(),before)
        self.assertEqual(writer.outcomes,{'linked_legacy':1})

    def test_legacy_whitespace_difference_links_without_rewriting_text(self):
        writer=self.writer()
        raw=card('whitespace')
        old=writer.plan([raw],evidence([raw]))[0]['row']
        old['text']='Synthetic\n\n body'
        self.api('POST','reviews',body=old)
        before=self.saved()
        writer=self.writer()
        writer.append([raw],evidence([raw]))
        self.assertEqual(self.saved(),before)
        self.assertEqual(writer.outcomes,{'linked_legacy':1})

    def test_multiple_whitespace_equivalent_targets_remain_held(self):
        writer=self.writer()
        raw=card('whitespace-ambiguous')
        old=writer.plan([raw],evidence([raw]))[0]['row']
        self.api('POST','reviews',body=[dict(old,review_key='e'*64),dict(old,text='Synthetic\n body',review_key='f'*64)])
        writer=self.writer()
        writer.append([raw],evidence([raw]))
        self.assertEqual(len(self.saved()),2)
        self.assertEqual(list(writer.held.values()),['legacy_identity_ambiguous'])

    def test_conflicting_absolute_dates_are_held(self):
        writer=self.writer()
        raw=card('old-calendar',date='2026-11-01')
        old=writer.plan([raw],evidence([raw]))[0]['row']
        self.api('POST','reviews',body=old)
        current=card('different-calendar',date='2026-11-02')
        writer=self.writer()
        writer.append([current],evidence([current]))
        self.assertEqual(len(self.saved()),1)
        self.assertEqual(list(writer.held.values()),['legacy_absolute_date_conflict'])

    def test_ambiguous_legacy_dates_do_not_block_independent_new_review(self):
        writer=self.writer()
        original=card('old-date')
        old=writer.plan([original],evidence([original]))[0]['row']
        first=dict(old,review_key='c'*64,date='2 days ago')
        second=dict(old,review_key='d'*64,date='3 days ago')
        self.api('POST','reviews',body=[first,second])
        before=self.saved()
        ambiguous=card('ambiguous',date='3 weeks ago')
        valid=card('valid-new',author='Different synthetic reviewer')
        writer=self.writer()
        writer.append([ambiguous,valid],evidence([ambiguous,valid]))
        self.assertEqual(writer.outcomes,{'inserted':1})
        self.assertEqual(list(writer.held.values()),['legacy_identity_ambiguous'])
        self.assertEqual(len(self.saved()),3)
        self.assertTrue(all(row in self.saved() for row in before))

    def test_rating_only_legacy_date_drift_remains_ambiguous(self):
        writer=self.writer()
        raw=card('old-rating',body='')
        raw['body_absence_evidence']='NO_KNOWN_TEXT_NODES'
        old=writer.plan([raw],evidence([raw]))[0]['row']
        self.api('POST','reviews',body=old)
        changed=dict(raw,source_id='live-rating',date_label='3 weeks ago')
        writer=self.writer()
        writer.append([changed],evidence([changed]))
        self.assertEqual(len(self.saved()),1)
        self.assertEqual(list(writer.held.values()),['legacy_rating_only_date_unverified'])

    def test_more_than_100_and_partial_run_do_not_skip_boundary(self):
        writer=self.writer()
        old=[card('old'+str(i),author='Old '+str(i)) for i in range(30)]
        writer.append(old,evidence(old))
        prior=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in old]
        self.assertTrue(writer.finish(prior,newest_verified=True,complete=True))
        writer=self.writer()
        new=[card('new'+str(i),author='New '+str(i)) for i in range(151)]
        writer.append(new[:100],evidence(new[:100]))
        new_ids=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in new]
        self.assertFalse(writer.finish(new_ids[:100],newest_verified=True,complete=False))
        writer=self.writer()
        writer.append(new,evidence(new))
        observed=new_ids+prior
        self.assertTrue(writer.boundary(observed))
        self.assertFalse(writer.finish(observed,newest_verified=False,complete=False))
        self.assertTrue(writer.finish(observed,newest_verified=True,complete=False))
        self.assertEqual(len(self.saved()),181)

    def test_daily_observed_frontier_preserves_old_backlog_without_advancing_db_baseline(self):
        writer=self.writer()
        old=[card('old-head'+str(i),author='Old '+str(i)) for i in range(31)]
        proof=evidence(old)
        proof.pop(hashlib.sha256(old[0]['source_id'].encode()).hexdigest())
        writer.append(old,proof)
        prior=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in old]
        writer.observed=prior
        progress=writer.save_progress(newest_verified=True,complete=True,finished=True)
        self.assertTrue(progress['observed_frontier_saved'])
        self.assertEqual(progress['historical_backlog'],1)
        self.assertFalse(writer.finish(prior,newest_verified=True,complete=True))
        restarted=self.writer()
        new=[card('daily'+str(i),author='Daily '+str(i)) for i in range(5)]
        restarted.append(new,evidence(new))
        restarted.observed=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in new]+prior[:30]
        self.assertTrue(restarted.frontier_reached())
        self.assertFalse(restarted.boundary(restarted.observed))
        self.assertFalse(restarted.finish(restarted.observed,newest_verified=True,complete=False))
        progress=restarted.save_progress(newest_verified=True,finished=True)
        self.assertEqual(progress['historical_backlog'],1)
        self.assertEqual(len(self.saved()),35)
        self.assertEqual(self.api('GET','review_source_baselines',query={'store_id':'eq.'+self.store['id']}),[])

    def test_unverified_sort_cannot_save_observed_frontier(self):
        writer=self.writer()
        writer.observed=[f'{i:064x}' for i in range(30)]
        result=writer.save_progress(newest_verified=False,finished=True)
        self.assertFalse(result['observed_frontier_saved'])
        self.assertIsNone(writer.journal.frontier(self.store['id']))
        self.assertEqual(result['historical_backlog'],30)

    def test_partial_history_is_explicit_and_frontier_generation_is_protected(self):
        writer=self.writer()
        writer.observed=[f'{i:064x}' for i in range(30)]
        result=writer.save_progress(newest_verified=True,finished=True)
        self.assertTrue(result['historical_coverage_unknown'])
        left,right=self.writer(),self.writer()
        left.observed=right.observed=writer.observed
        left.save_progress(newest_verified=True,finished=True)
        with self.assertRaisesRegex(ValueError,'LOCAL_FRONTIER_GENERATION_CONFLICT'):
            right.save_progress(newest_verified=True,finished=True)
        missed=self.writer()
        old_head=missed.daily_frontier['head']
        missed.observed=[f'{i:064x}' for i in range(100,130)]
        result=missed.save_progress(newest_verified=True,finished=True)
        self.assertFalse(result['observed_frontier_saved'])
        self.assertEqual(missed.journal.frontier(self.store['id'])['head'],old_head)

    def test_unresolved_body_blocks_boundary(self):
        writer=self.writer()
        rows=[card(str(i),author=str(i)) for i in range(31)]
        proof=evidence(rows)
        proof.pop(hashlib.sha256(rows[-1]['source_id'].encode()).hexdigest())
        writer.append(rows,proof)
        observed=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in rows]
        self.assertFalse(writer.finish(observed,newest_verified=True,complete=True))
        self.assertEqual(len(self.saved()),30)

    def test_concurrent_source_insertion_is_database_idempotent(self):
        writer=self.writer()
        raw=card('parallel')
        items=writer.plan([raw],evidence([raw]))
        def submit(_):
            return self.api('POST','rpc/append_review_sources',body=dict(
                p_operation_id=str(uuid4()),p_store_id=self.store['id'],p_items=items,p_finalize=None))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(submit,range(2)))
        self.assertEqual(sorted(r['outcomes'][0]['status'] for r in results),['existing_source','inserted'])
        self.assertEqual(len(self.saved()),1)

    def test_backfill_stream_commits_before_end_and_restart_skips_stored_bodies(self):
        writer=self.writer()
        rows=[card('stream'+str(i),author='Reviewer '+str(i)) for i in range(40)]
        by_id={r['source_id']:r for r in rows}
        page=Mock()
        def fields(*args,selected_ids,**kwargs):
            return {},[by_id[i] for i in selected_ids]
        def audit(*args,selected_ids,evidence_sink,**kwargs):
            evidence_sink.update(evidence([by_id[i] for i in selected_ids]))
            return dict(context_lost=False,identity_mismatch=0)
        with patch.object(pilot.probe,'audit_loaded_fields',side_effect=fields), \
             patch.object(pilot.probe,'audit_body_sample',side_effect=audit) as audit_mock:
            page.locator.return_value.evaluate_all.return_value=[r['source_id'] for r in rows[:20]]
            state=writer.collect_window(page,Mock(),'synthetic',recent=False)
            self.assertEqual(state['committed'],20)
            self.assertEqual(len(self.saved()),20)
            restarted=self.writer()
            page.locator.return_value.evaluate_all.return_value=[r['source_id'] for r in rows]
            state=restarted.collect_window(page,Mock(),'synthetic',recent=False)
            self.assertEqual(state['committed'],40)
            self.assertEqual(audit_mock.call_count,2)
            self.assertEqual(audit_mock.call_args.kwargs['selected_ids'],set(r['source_id'] for r in rows[20:]))
        self.assertEqual(len(self.saved()),40)

    def test_initial_partial_and_stale_generation_do_not_advance(self):
        writer=self.writer()
        rows=[card(str(i),author=str(i)) for i in range(30)]
        writer.append(rows,evidence(rows))
        observed=[production.hash_google_source_review_id(self.store['id'],r['source_id']) for r in rows]
        self.assertFalse(writer.finish(observed,newest_verified=True,complete=False))
        stale=self.writer()
        self.assertTrue(writer.finish(observed,newest_verified=True,complete=True))
        self.assertFalse(stale.finish(observed,newest_verified=True,complete=True))

    def test_unlinked_same_author_distinct_review_stays_held_until_reconciled(self):
        writer=self.writer()
        legacy=card('old')
        row=writer.plan([legacy],evidence([legacy]))[0]['row']
        row['review_key']='b'*64
        self.api('POST','reviews',body=row)
        writer=self.writer()
        new=card('new',body='Distinct legitimate review')
        writer.append([new],evidence([new]))
        self.assertEqual(len(self.saved()),1)
        self.assertTrue(writer.held)
        writer.append([legacy],evidence([legacy]))
        writer.append([new],evidence([new]))
        self.assertEqual(len(self.saved()),2)
        self.assertFalse(writer.held)

    def test_invalid_second_row_rolls_back_first_row_and_receipt(self):
        writer=self.writer()
        rows=[card('first'),card('second',body='second')]
        items=writer.plan(rows,evidence(rows))
        items[1]['row']['store_id']=str(uuid4())
        operation=str(uuid4())
        with self.assertRaises(HTTPError):
            self.api('POST','rpc/append_review_sources',body=dict(
                p_operation_id=operation,p_store_id=self.store['id'],p_items=items,p_finalize=None))
        self.assertEqual(self.saved(),[])
        self.assertEqual(self.api('GET','review_source_receipts',query={'operation_id':'eq.'+operation}),[])
        self.assertEqual(self.writer().known,set())

    def test_same_operation_cannot_be_reused_with_a_different_payload(self):
        writer=self.writer()
        raw=card('receipt')
        request=dict(p_operation_id=str(uuid4()),p_store_id=self.store['id'],
                     p_items=writer.plan([raw],evidence([raw])),p_finalize=None)
        first=self.api('POST','rpc/append_review_sources',body=request)
        self.assertEqual(self.api('POST','rpc/append_review_sources',body=request),first)
        changed=deepcopy(request)
        changed['p_items'][0]['row']['text']='different'
        with self.assertRaises(HTTPError):
            self.api('POST','rpc/append_review_sources',body=changed)
        self.assertEqual(self.saved()[0]['text'],'Synthetic body')

    def test_interruption_between_250_row_chunks_preserves_committed_prefix(self):
        writer=self.writer()
        rows=[card('chunk'+str(i),author='Chunk '+str(i)) for i in range(251)]
        real=self.api
        posts=0
        def interrupt(method,table,**kwargs):
            nonlocal posts
            if table=='rpc/append_review_sources':
                posts+=1
                if posts==2:
                    raise OSError('interrupted before second chunk')
            return real(method,table,**kwargs)
        with patch.object(production,'supabase_request',side_effect=interrupt):
            with self.assertRaises(OSError):writer.append(rows,evidence(rows))
        self.assertEqual(len(self.saved()),250)
        recovered=self.writer()
        self.assertEqual(len(self.saved()),251)
        recovered.append(rows,evidence(rows))
        self.assertEqual(len(self.saved()),251)

    def test_receipts_and_review_rows_are_not_mutable_through_fixture_role(self):
        writer=self.writer()
        raw=card('immutable')
        writer.append([raw],evidence([raw]))
        before=self.saved()
        for method,table,body in [('PATCH','reviews',{'text':'overwritten'}),
                                  ('DELETE','reviews',None),
                                  ('PATCH','review_source_receipts',{'result':{}})]:
            with self.assertRaises(HTTPError):
                self.api(method,table,query={'store_id':'eq.'+self.store['id']},body=body)
        self.assertEqual(self.saved(),before)



    def test_crawl_run_daily_completion_backlog_uncertainty_and_new_review_link(self):
        started=production.now_kst()
        run_id=production.create_crawl_run(4)
        writer=pilot.SourceWriter(None,self.store,Path(self.tmp.name)/'crawl-journal.sqlite3',commit=True,run_id=run_id)
        self.writers.append(writer)
        writer.append([card('new-for-run')],evidence([card('new-for-run')]))
        tasks=[dict(store_id=self.store['id'] if i==0 else str(uuid4()),name='Store '+str(i),country='Fixture') for i in range(4)]
        results=[dict(status='DAILY_COMPLETE',daily_status='COMPLETED',observed=30,
                      confirmed_new=1,historical_backlog=36,database_writes=False),
                 dict(status='PARTIAL_NO_READY_ROWS',observed=10,database_writes='UNKNOWN'),
                 dict(status='MAPPING_HELD')]
        batch.finish_dashboard_run(run_id,tasks,tasks[:3],results,started)
        row=self.api('GET','crawl_runs',query={'id':'eq.'+str(run_id)})[0]
        self.assertEqual((row['success_count'],row['failed_count'],row['total_stores']),(1,2,4))
        self.assertEqual([r['collection_status'] for r in row['stores']],['PARTIAL','FAILED','FAILED','NOT_CHECKED'])
        self.assertEqual(row['stores'][0]['daily_status'],'COMPLETED')
        self.assertEqual(row['stores'][0]['historical_backlog'],36)
        self.assertEqual(self.saved()[0]['first_seen_run_id'],run_id)
        # Pass the real PostgREST result through the actual dashboard inline JS.
        node=shutil.which('node') or shutil.which('node.exe')
        if node:
            script=r"""
const fs=require('fs'),vm=require('vm');
const row=JSON.parse(fs.readFileSync(0,'utf8'));
const html=fs.readFileSync('index.html','utf8'),src=[...html.matchAll(/<script\s*>([\s\S]*?)<\/script>/gi)][0][1];
const c=vm.createContext({window:{matchMedia:()=>({matches:false}),addEventListener:()=>{}},document:{},fetch:()=>{throw Error('network')}});
vm.runInContext(src.replace(/^\s*init\(\);\s*$/gm,'')+';globalThis.check=summarizeCollectionRun;',c);
const r=c.check(row);
if(r.dailyCompleted!==1||r.historicalBacklog!==36||r.mappingFailed!==1||r.uncertainWrites!==1||r.failedNames.includes('Store 0'))process.exit(2);
"""
            subprocess.run([node,'-e',script],input=json.dumps(row),text=True,check=True,
                           cwd=Path(__file__).resolve().parents[1])
            print('DASHBOARD_POSTGREST_INTEGRATION_PASS')



    def test_backfill_advances_past_deferred_prefix_and_fairly_retries_history(self):
        old,new=card('old-held',author='Old'),card('new-tail',author='New')
        def collect(writer,records,proof):
            page=Mock()
            page.locator.return_value.evaluate_all.return_value=[r['source_id'] for r in records]
            def fields(*args,selected_ids,**kwargs):
                return {},[r for r in records if r['source_id'] in selected_ids]
            def audit(*args,evidence_sink,selected_ids,**kwargs):
                evidence_sink.update(proof)
                return dict(context_lost=False,identity_mismatch=0)
            with patch.object(pilot.probe,'audit_loaded_fields',side_effect=fields),patch.object(pilot.probe,'audit_body_sample',side_effect=audit):
                writer.collect_window(page,Mock(),'fixture',recent=False)
        first=self.writer()
        collect(first,[old],{})
        first.save_progress(finished=True)
        second=self.writer()
        collect(second,[old,new],evidence([new]))
        result=second.save_progress(finished=True)
        self.assertEqual(result['deferred_historical'],1)
        self.assertEqual(result['backfill_max_observed'],2)
        self.assertEqual(len(self.saved()),1)
        before=self.saved()
        stalled=self.writer()
        collect(stalled,[old,new],{})
        stalled.save_progress(finished=True)
        self.assertTrue(stalled.journal.backfill_progress(self.store['id'])['reconcile_next'])
        retry=self.writer()
        collect(retry,[old,new],evidence([old]))
        retry.save_progress(finished=True,complete=True)
        self.assertEqual(len(self.saved()),2)
        self.assertIn(before[0],self.saved())
        self.assertEqual(retry.journal.backlog(self.store['id']),{})
        self.assertEqual(self.api('GET','review_source_baselines',query={'store_id':'eq.'+self.store['id']}),[])

    def test_backfill_generation_conflict_and_uncertain_post_preserve_progress(self):
        left,right=self.writer(),self.writer()
        prior=left.journal.backfill_progress(self.store['id'])
        left.journal.record_backfill_progress(self.store['id'],prior,30,reconcile_next=False)
        with self.assertRaisesRegex(ValueError,'BACKFILL_PROGRESS_GENERATION_CONFLICT'):
            right.journal.record_backfill_progress(self.store['id'],prior,999,reconcile_next=False)
        writer=self.writer()
        writer.backfill_active=True
        raw=card('uncertain-tail')
        api=self.api
        def lose(method,table,**kwargs):
            result=api(method,table,**kwargs)
            if table=='rpc/append_review_sources':raise OSError('lost response')
            return result
        with patch.object(production,'supabase_request',side_effect=lose):
            with self.assertRaises(OSError):writer.append([raw],evidence([raw]))
        before=writer.journal.backfill_progress(self.store['id'])
        writer.save_progress(finished=True,complete=True)
        self.assertEqual(writer.journal.backfill_progress(self.store['id']),before)
        self.assertIsNone(writer.journal.frontier(self.store['id']))



    def test_resume_receipt_preflight_confirms_lost_response_without_any_rpc(self):
        writer=self.writer();raw=card('preflight-lost')
        api=self.api
        def lost(method,table,**kwargs):
            result=api(method,table,**kwargs)
            if table=='rpc/append_review_sources':raise OSError('response lost')
            return result
        with patch.object(production,'supabase_request',side_effect=lost):
            with self.assertRaises(OSError):writer.append([raw],evidence([raw]))
        before=self.saved()
        self.assertEqual(len(writer.journal.pending_requests(self.store['id'])),1)
        def reads_only(method,table,**kwargs):
            self.assertEqual(method,'GET')
            return api(method,table,**kwargs)
        with patch.object(production,'supabase_request',side_effect=reads_only):
            recovered=pilot.SourceWriter(None,self.store,Path(self.tmp.name)/'journal.sqlite3',commit=False,verify_receipts=True)
            self.writers.append(recovered)
        self.assertEqual(recovered.recovered_operations,1)
        self.assertEqual(recovered.journal.pending_requests(self.store['id']),[])
        self.assertEqual(self.saved(),before)

    def test_confirmed_missing_receipt_blocks_resume_without_retry(self):
        writer=self.writer();raw=card('confirmed-missing')
        writer.append([raw],evidence([raw]))
        before=self.saved()
        read=pilot.SourceWriter.read_rows
        def missing(w,table,*args):
            return [] if table=='review_source_receipts' else read(w,table,*args)
        with patch.object(pilot.SourceWriter,'read_rows',missing):
            with self.assertRaisesRegex(ValueError,'SOURCE_CONFIRMED_RECEIPT_MISSING'):
                pilot.SourceWriter(None,self.store,Path(self.tmp.name)/'journal.sqlite3',commit=True,verify_receipts=True)
        self.assertEqual(self.saved(),before)

    def test_expired_budget_cannot_prepare_post_or_advance_frontier(self):
        writer=self.writer();writer.deadline=0;raw=card('expired')
        with self.assertRaises(pilot.probe.CollectionBudgetExpired):writer.append([raw],evidence([raw]))
        self.assertEqual(self.saved(),[])
        self.assertEqual(writer.journal.pending_requests(self.store['id']),[])
        self.assertIsNone(writer.journal.frontier(self.store['id']))

    def test_daily_without_observation_requires_bootstrap_before_browser(self):
        task=dict(key='daily-baseline',store_id=self.store['id'],name=self.store['store_name'],country='Synthetic',
                  pair='fixture',url='https://www.google.com/maps/place/fixture')
        (Path(self.tmp.name)/'SVReviewMaster').mkdir()
        with patch.dict(os.environ,LOCALAPPDATA=self.tmp.name),patch.object(pilot.probe,'verified_db_store',return_value=self.store),patch.object(pilot.probe,'run_once',return_value={'status':'BASELINE_REQUIRED'}) as capture:
            result=batch.run_store(Mock(),None,task,True,1,mode='recent')
        capture.assert_not_called()
        self.assertEqual(result['status'],'BASELINE_REQUIRED')
        self.assertEqual(result['daily_status'],'NOT_CHECKED')
        self.assertEqual(self.saved(),[])
        row=batch.status_for_run(task,result)
        self.assertEqual(row['collection_status'],'NOT_CHECKED')



    def test_bounded_stop_records_backfill_progress_without_daily_advancement(self):
        writer=self.writer();writer.backfill_active=True
        writer.observed=[f'{i:064x}' for i in range(30)]
        result=writer.save_progress(finished=False,bounded_stop=True,newest_verified=True)
        self.assertEqual(result['backfill_max_observed'],30)
        self.assertFalse(result['observed_frontier_saved'])
        self.assertIsNone(writer.journal.frontier(self.store['id']))
        self.assertEqual(len(writer.journal.backlog(self.store['id'])),30)



    def run_frontier_capture(self,records,proof,*,mode='bootstrap',verified=True,stop=None,verify_receipts=False,
                             small=False,small_ui=False,discovery=None,run_id=None,partial=False,published_at=None):
        (Path(self.tmp.name)/'SVReviewMaster').mkdir(exist_ok=True)
        task=dict(key='frontier-fixture',store_id=self.store['id'],name=self.store['store_name'],
                  country='Synthetic',pair='fixture',url='https://www.google.com/maps/place/fixture')
        page=Mock()
        page.locator.return_value.evaluate_all.return_value=[r['source_id'] for r in records]
        selected=[]
        def fields(*args,selected_ids,**kwargs):
            return {},[r for r in records if r['source_id'] in selected_ids]
        def audit(*args,selected_ids,evidence_sink,**kwargs):
            selected.extend(selected_ids)
            evidence_sink.update({h:v for h,v in proof.items() if any(hashlib.sha256(i.encode()).hexdigest()==h for i in selected_ids)})
            return dict(context_lost=False,identity_mismatch=0)
        def capture(*args,stream,**kwargs):
            self.assertEqual(kwargs['stream_recent'], mode!='initial-history')
            if mode!='initial-history':
                self.assertFalse(kwargs['allow_stream_fallback'])
            if mode=='recent' and not small:
                self.assertFalse(kwargs['allow_bounded_full_feed'])
            if not verified:
                return dict(status='NEWEST_SORT_ACTION_OBSERVED_ONLY',expected_total_user_observed=1000)
            if small:
                stream(page,Mock(),recent_verified=False,full_feed_verified=True)
                return dict(status='STREAM_CAPTURE_FINISHED',stop_reason='SMALL_FULL_FEED_VERIFIED',
                            full_feed_daily_verified=True,newest_sort_status='NEWEST_SORT_UI_VERIFIED' if small_ui else 'NEWEST_SORT_ACTION_OBSERVED_ONLY',
                            expected_total_user_observed=len(records))
            for snapshot in discovery or []:
                page.locator.return_value.evaluate_all.return_value = snapshot
                self.assertFalse(stream(page,Mock(),recent_verified=True)['boundary_reached'])
                self.assertEqual(selected, [])
            page.locator.return_value.evaluate_all.return_value=[r['source_id'] for r in records]
            state=stream(page,Mock(),recent_verified=mode!='initial-history')
            if partial:
                self.assertFalse(state['boundary_reached'])
                self.assertEqual(selected, [])
                self.assertIsNotNone(kwargs['stream_discovery_deadline'])
                flushed=stream(page,Mock(),recent_verified=True,partial_append=True)
                self.assertFalse(flushed['boundary_reached'])
                return dict(status='STREAM_CAPTURE_FINISHED',stop_reason='DAILY_DISCOVERY_BUDGET',
                            newest_sort_status='NEWEST_SORT_BEHAVIOR_VERIFIED',expected_total_user_observed=2557)
            if mode=='bootstrap' and len(records)>=30:
                self.assertEqual(state['observed'],30)
                self.assertTrue(state['boundary_reached'])
                self.assertEqual(state['boundary_kind'],'bootstrap')
            elif mode=='recent' and stop!='COLLECTION_TIME_BUDGET':
                self.assertTrue(state['boundary_reached'])
            # Real probe flushes the same stable prefix again before returning.
            stream(page,Mock(),recent_verified=mode!='initial-history')
            return dict(status='COLLECTION_TIME_BUDGET' if stop=='COLLECTION_TIME_BUDGET' else 'STREAM_CAPTURE_FINISHED',
                        stop_reason=stop or ('FRONTIER_BOOTSTRAP_HEAD_REACHED' if len(records)>=30 and mode=='bootstrap'
                                             else 'OBSERVED_FRONTIER_REACHED' if mode=='recent' else 'EXPECTED_TOTAL_REACHED'),
                        newest_sort_status='NEWEST_SORT_BEHAVIOR_VERIFIED',expected_total_user_observed=len(records))
        if published_at is None:
            published_at = 1_800_000_000 - (10*86400 if mode=='bootstrap' else 0)
        with patch.dict(os.environ,LOCALAPPDATA=self.tmp.name), \
             patch.object(pilot,'publication_time',return_value=published_at), \
             patch.object(pilot.probe,'verified_db_store',return_value=self.store), \
             patch.object(pilot.probe,'run_once',side_effect=capture) as browser, \
             patch.object(pilot.probe,'blocked',return_value=False), \
             patch.object(pilot.probe,'same_place',return_value=True), \
             patch.object(pilot.probe,'selected',return_value=True), \
             patch.object(pilot.probe,'ordered_date_sample',side_effect=lambda _,limit: (
                 [hashlib.sha256(r['source_id'].encode()).hexdigest() for r in records[:limit]],
                 [f'{i+1} days ago' for i in range(limit)])), \
             patch.object(pilot.probe,'audit_loaded_fields',side_effect=fields), \
             patch.object(pilot.probe,'audit_body_sample',side_effect=audit):
            result=batch.run_store(Mock(),None,task,True,run_id,mode=mode,
                                   verify_receipts=verify_receipts,
                                   deadline=pilot.time.monotonic()+180 if partial else None)
        return result,selected,browser.call_count

    def frontier_journal(self):
        from review_source_attempt_journal import AttemptJournal
        return AttemptJournal(Path(self.tmp.name)/'SVReviewMaster/review-source-requests.sqlite3')

    def test_melbourne_missing_eighth_id_same_total_completes_without_secondary(self):
        old=[card(f'melbourne-old-{i}',author=f'Prior reviewer {i}') for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        journal=self.frontier_journal()
        before=journal.frontier(self.store['id'])
        self.assertIsNone(journal.frontier_observation(self.store['id'],before['generation']))
        older=production.hash_google_source_review_id(self.store['id'],'older-historical')
        journal.record_progress(self.store['id'],[older],set(),{older:'legacy_identity_ambiguous'})
        journal.close()
        original_rows=self.saved()
        fresh=card('melbourne-new',author='New reviewer')
        live=[fresh]+old[:7]+old[8:]
        self.assertEqual(len(live),len(old))
        result,audited,_=self.run_frontier_capture(live,evidence(live),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['daily_frontier_overlap']['matched'],29)
        self.assertEqual(result['daily_frontier_overlap']['linked_tail'],10)
        self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(audited,[fresh['source_id']])
        self.assertTrue(result['observed_frontier_saved'])
        self.assertFalse(result['boundary_advanced'])
        self.assertEqual(result['historical_backlog'],1)
        self.assertTrue(all(row in self.saved() for row in original_rows))
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id'])['generation'],before['generation']+1)
        self.assertEqual(journal.backlog(self.store['id']),{older:'legacy_identity_ambiguous'})
        journal.close()
        result,audited,_=self.run_frontier_capture(live,evidence(live),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['confirmed_new'],0)
        self.assertEqual(audited,[])
        self.assertFalse(result['database_writes'])

    def test_historical_backlog_card_inside_recent_prefix_is_not_inserted(self):
        prior=[card(f'historical-guard-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(prior,evidence(prior))
        recent=card('historical-guard-new',author='New reviewer')
        old=card('historical-guard-uncollected',author='Historical reviewer')
        old_hash=production.hash_google_source_review_id(self.store['id'],old['source_id'])
        journal=self.frontier_journal()
        journal.record_progress(self.store['id'],[old_hash],set(),{old_hash:'capture_unresolved'})
        journal.close()
        observed=[recent]+prior[:7]+[old]+prior[8:]
        result,audited,_=self.run_frontier_capture(observed,evidence(observed),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['excluded_historical_candidates'],1)
        self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(audited,[recent['source_id']])
        self.assertEqual(len(self.saved()),31)
        journal=self.frontier_journal()
        self.assertEqual(journal.backlog(self.store['id']),{old_hash:'capture_unresolved'})
        self.assertEqual(journal.daily_candidates(self.store['id']),{})
        journal.close()

    def test_daily_uncollected_older_id_is_excluded_and_ambiguous_id_retries_independently(self):
        now = 1_800_000_000
        prior=[card(f'publication-prior-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(prior,evidence(prior),published_at=now-6*3600)
        before=self.saved()
        older=card('unlisted-old',author='Previously uncollected',date='3 days ago')
        new=card('publication-new',author='Confirmed recent',date='2 hours ago')
        unresolved=card('publication-held',author='Unverified date',date='2 hours ago')
        unresolved['publication_label_verified']=False
        old_hash=production.hash_google_source_review_id(self.store['id'],older['source_id'])
        held_hash=production.hash_google_source_review_id(self.store['id'],unresolved['source_id'])
        journal=self.frontier_journal()
        self.assertEqual(journal.backlog(self.store['id']),{})
        frontier=journal.frontier(self.store['id'])
        journal.close()
        visible=[new,unresolved]+prior[:7]+[older]+prior[8:]
        result,audited,_=self.run_frontier_capture(visible,evidence(visible),mode='recent',published_at=now)
        self.assertEqual(result['status'],'PARTIAL_APPEND_CONFIRMED')
        self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(result['daily_unresolved'],1)
        self.assertEqual(result['excluded_historical_candidates'],1)
        self.assertEqual(audited,[new['source_id']])
        self.assertTrue(all(row in self.saved() for row in before))
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id']),frontier)
        self.assertEqual(journal.publication_cutoff(self.store['id']),now-6*3600)
        self.assertEqual(journal.daily_candidates(self.store['id']),{held_hash:'publication_date_unverified'})
        self.assertEqual(journal.backlog(self.store['id']),{old_hash:'publication_predates_daily_window'})
        journal.close()
        unresolved['publication_label_verified']=True
        result,audited,_=self.run_frontier_capture(visible,evidence(visible),mode='recent',published_at=now+60)
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(audited,[unresolved['source_id']])
        result, audited,_=self.run_frontier_capture(visible,evidence(visible),mode='recent',published_at=now+120)
        self.assertEqual(result['confirmed_new'],0)
        self.assertEqual(audited,[])
        self.assertEqual(len(self.saved()),32)
        self.assertTrue(all(row in self.saved() for row in before))

    def test_unanchored_retry_requires_verified_cutoff_before_durable_first_observation(self):
        now=1_800_000_000
        prior=[card(f'retry-prior-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(prior,evidence(prior),published_at=now-7200)
        anchored=card('unanchored-known-first',author='Retry with evidence',date='5 minutes ago')
        legacy=card('unanchored-unknown-first',author='Legacy pending review',date='5 minutes ago')
        verified=card('independent-new',author='Independently new',date='5 minutes ago')
        hashes=[production.hash_google_source_review_id(self.store['id'],row['source_id']) for row in (anchored,legacy)]
        journal=self.frontier_journal()
        journal.record_daily_candidates(self.store['id'],hashes[:1],set(),
            {hashes[0]:'publication_baseline_unavailable'},observation_started_at=now-3600)
        journal.record_daily_candidates(self.store['id'],hashes[1:],set(),
            {hashes[1]:'publication_baseline_unavailable'})
        # A retry cannot replace a stored first observation or date a legacy hold.
        journal.record_daily_candidates(self.store['id'],hashes,set(),{},observation_started_at=now)
        self.assertEqual(journal.daily_candidate_observation_starts(self.store['id']),{hashes[0]:now-3600})
        journal.close()
        visible=[anchored,legacy,verified]+prior
        result,audited,_=self.run_frontier_capture(visible,evidence(visible),mode='recent',published_at=now)
        self.assertEqual(result['status'],'PARTIAL_APPEND_CONFIRMED')
        self.assertEqual(result['confirmed_new'],2)
        self.assertEqual(set(audited),{anchored['source_id'],verified['source_id']})
        journal=self.frontier_journal()
        self.assertEqual(journal.daily_candidates(self.store['id']),{hashes[1]:'publication_baseline_unavailable'})
        self.assertEqual(journal.daily_candidate_observation_starts(self.store['id']),{})
        journal.close()
        result,_,_=self.run_frontier_capture(visible,evidence(visible),mode='recent',published_at=now+60)
        self.assertEqual(result['confirmed_new'],0)

    def test_unanchored_retry_rejects_cutoff_equal_to_or_after_first_observation(self):
        writer=pilot.SourceWriter.__new__(pilot.SourceWriter)
        writer.candidate_observation_starts={'recorded':100}
        writer.unanchored_daily_ids={'recorded','legacy'}
        writer.publication_display_since=400
        for cutoff in (None,100,101):
            writer.publication_cutoff=cutoff
            self.assertIsNone(writer.candidate_publication_cutoff('recorded'))
            self.assertIsNone(writer.candidate_publication_cutoff('legacy'))
        writer.publication_cutoff=99
        self.assertEqual(writer.candidate_publication_cutoff('recorded'),99)

    def test_legacy_frontier_without_date_reference_starts_safe_and_retains_individual_hold(self):
        now = 1_800_000_000
        prior=[card(f'legacy-time-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(prior,evidence(prior))
        journal=self.frontier_journal()
        with journal.db:
            journal.db.execute('DELETE FROM daily_publication_cutoffs WHERE store_id=?',(self.store['id'],))
        old=journal.frontier(self.store['id'])
        journal.close()
        unanchored=card('legacy-uncertain',author='Initially unanchored',date='5 minutes ago')
        first=[unanchored]+prior
        result,audited,_=self.run_frontier_capture(first,evidence(first),mode='recent',published_at=now)
        self.assertEqual(result['status'],'PARTIAL_NO_READY_ROWS')
        self.assertEqual(result['held_reasons'],{'publication_baseline_unavailable':1})
        self.assertEqual(audited,[])
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id']),old)
        self.assertEqual(journal.publication_cutoff(self.store['id']),now)
        journal.close()
        new=card('legacy-next-fresh',author='New after reference',date='5 minutes ago')
        second=[new,unanchored]+prior
        result,audited,_=self.run_frontier_capture(second,evidence(second),mode='recent',published_at=now+3600)
        self.assertEqual(result['status'],'PARTIAL_APPEND_CONFIRMED')
        self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(result['daily_unresolved'],1)
        self.assertEqual(audited,[new['source_id']])

    def test_daily_does_not_record_unaudited_cards_beyond_overlap_as_existing(self):
        old=[card(f'tail-old-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        journal=self.frontier_journal(); before=journal.frontier(self.store['id']); journal.close()
        novel=card('tail-new',author='Recent reviewer')
        beyond=card('beyond-boundary',author='Outside the recent window')
        live=[novel]+old[:21]+old[25:]
        live += [dict(beyond, source_id=f'beyond-boundary-{i}') for i in range(3)]
        result,audited,_=self.run_frontier_capture(live,evidence(live),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(audited,[novel['source_id']])
        self.assertFalse(result['observed_frontier_saved'])
        self.assertEqual(result['frontier_hold_reason'],'UNCHECKED_AFTER_BOUNDARY')
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id']),before)
        journal.close()

    def test_unresolved_daily_candidate_cannot_be_forgotten_on_next_run(self):
        old=[card(f'pending-old-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        fresh=card('pending-unresolved',author='Unresolved new reviewer')
        live=[fresh]+old[:7]+old[8:]
        result,_,_=self.run_frontier_capture(live,evidence(old),mode='recent')
        self.assertEqual(result['daily_status'],'PARTIAL')
        self.assertEqual(result['daily_unresolved'],1)
        self.assertEqual(result['historical_backlog'],0)
        result,_,_=self.run_frontier_capture(old,evidence(old),mode='recent')
        self.assertEqual(result['daily_status'],'PARTIAL')
        self.assertEqual(result['daily_unresolved'],1)
        self.assertFalse(result['observed_frontier_saved'])
        result,_,_=self.run_frontier_capture(live,evidence(live),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['confirmed_new'],1)

    def test_daily_discovery_budget_allows_partial_insert_without_advancing(self):
        old=[card(f'budget-old-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        fresh=[card(f'budget-new-{i}',author=f'New {i}') for i in range(20)]
        live=fresh+old[:10]
        journal=self.frontier_journal(); before=journal.frontier(self.store['id']); journal.close()
        result,_,_=self.run_frontier_capture(live,evidence(live),mode='recent',partial=True,run_id=147)
        self.assertEqual(result['daily_status'],'PARTIAL')
        self.assertEqual(result['confirmed_new'],20)
        self.assertEqual(result['stop_reason'],'DAILY_DISCOVERY_BUDGET')
        self.assertFalse(result['observed_frontier_saved'])
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id']),before)
        self.assertEqual(journal.db.execute('select count(*) from daily_frontier_checkpoints').fetchone()[0],1)
        journal.close()

    def test_melbourne_lost_post_recovery_is_idempotent(self):
        old=[card(f'lost-old-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        fresh=card('lost-daily-post',author='New reviewer')
        live=[fresh]+old[:7]+old[8:]
        journal=self.frontier_journal(); before=journal.frontier(self.store['id']); journal.close()
        api=production.supabase_request
        def lose_response(method, table, **kwargs):
            answer=api(method,table,**kwargs)
            if method=='POST':
                raise OSError('synthetic lost response')
            return answer
        with patch.object(production,'supabase_request',side_effect=lose_response):
            with self.assertRaises(OSError):
                self.run_frontier_capture(live,evidence(live),mode='recent')
        journal=self.frontier_journal()
        self.assertEqual(journal.frontier(self.store['id']),before)
        self.assertEqual(len(journal.pending_requests(self.store['id'])),1)
        journal.close()
        saved=self.saved()
        def get_only(method, table, **kwargs):
            self.assertEqual(method,'GET')
            return api(method,table,**kwargs)
        with patch.object(production,'supabase_request',side_effect=get_only):
            result,audited,_=self.run_frontier_capture(live,evidence(live),mode='recent',verify_receipts=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['recovered_operations'],1)
        self.assertEqual(audited,[])
        self.assertEqual(self.saved(),saved)

    def test_initial_history_resumes_for_new_store_and_cannot_repeat(self):
        records=[card(f'initial-{i}',author=f'Opening reviewer {i}') for i in range(4)]
        first,_,_=self.run_frontier_capture(records[:2],evidence(records[:2]),mode='initial-history',
                                           stop='COLLECTION_TIME_BUDGET')
        self.assertEqual(first['confirmed_new'],2)
        before=self.saved()
        result,audited,_=self.run_frontier_capture(records,evidence(records),mode='initial-history')
        self.assertEqual(result['status'],'INITIAL_HISTORY_COMPLETE')
        self.assertEqual(result['confirmed_new'],2)
        dashboard_row=batch.status_for_run(dict(store_id=self.store['id'],name='Fixture',country='Fixture'),result)
        self.assertTrue(dashboard_row['ok'])
        self.assertEqual(dashboard_row['effective_mode'],'backfill')
        self.assertEqual(dashboard_row['daily_status'],'NOT_CHECKED')
        self.assertEqual(set(audited),{r['source_id'] for r in records[2:]})
        self.assertTrue(all(row in self.saved() for row in before))
        with self.assertRaisesRegex(ValueError,'INITIAL_HISTORY_ALREADY_COMPLETE'):
            self.run_frontier_capture(records,evidence(records),mode='initial-history')

    def test_initial_history_rejects_existing_store_without_local_frontier(self):
        old=card('legacy-existing',author='Historical reviewer')
        self.writer().append([old],evidence([old]))
        before=self.saved()
        with self.assertRaisesRegex(ValueError,'INITIAL_HISTORY_EXISTING_STORE'):
            self.run_frontier_capture([old],evidence([old]),mode='initial-history')
        self.assertEqual(self.saved(),before)

    def test_actual_daily_reordered_head_preserves_backlog_rows_and_other_frontiers(self):
        records=[card('moved-head'+str(i),author='Old '+str(i)) for i in range(30)]
        proof=evidence(records);proof.pop(hashlib.sha256(records[0]['source_id'].encode()).hexdigest())
        self.run_frontier_capture(records,proof)
        before=self.saved()
        journal=self.frontier_journal();other=str(uuid4());head=[f'{i:064x}' for i in range(30)]
        journal.record_progress(other,head,set(head),{},frontier_generation=0,unknown_history=True)
        other_before=journal.frontier(other);backlog=journal.backlog(self.store['id']);journal.close()
        moved=[records[7]]+records[:7]+records[8:]
        result,_,_=self.run_frontier_capture(moved,proof,mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['daily_frontier_overlap']['status'],'VERIFIED_RECENT_OVERLAP')
        self.assertEqual(result['daily_unresolved'],0)
        self.assertFalse(result['database_writes']);self.assertFalse(result['boundary_advanced'])
        self.assertEqual(self.saved(),before)
        journal=self.frontier_journal()
        self.assertEqual(journal.backlog(self.store['id']),backlog)
        self.assertEqual(journal.frontier(other),other_before)
        journal.close()

    def test_actual_daily_interleaved_unresolved_id_blocks_frontier_then_replays_once(self):
        old=[card('interleave-old'+str(i),author='Old '+str(i)) for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        before=self.saved();journal=self.frontier_journal();frontier=journal.frontier(self.store['id']);journal.close()
        fresh=card('interleaved-new',author='New reviewer')
        moved=[old[7]]+old[:7]+[fresh]+old[8:]
        proof=evidence(moved);proof.pop(hashlib.sha256(fresh['source_id'].encode()).hexdigest())
        result,_,_=self.run_frontier_capture(moved,proof,mode='recent')
        self.assertEqual(result['daily_unresolved'],1)
        self.assertEqual(result['daily_frontier_overlap']['new_prefix'],1)
        self.assertEqual(result['status'],'PARTIAL_NO_READY_ROWS')
        self.assertFalse(result['observed_frontier_saved'])
        journal=self.frontier_journal();self.assertEqual(journal.frontier(self.store['id']),frontier);journal.close()
        self.assertEqual(self.saved(),before)
        result,_,_=self.run_frontier_capture(moved,evidence(moved),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertEqual(result['confirmed_new'],1)
        self.assertTrue(result['observed_frontier_saved']);self.assertFalse(result['boundary_advanced'])
        self.assertTrue(all(row in self.saved() for row in before));self.assertEqual(len(self.saved()),31)
        result,_,_=self.run_frontier_capture(moved,evidence(moved),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertEqual(result['confirmed_new'],0)
        self.assertFalse(result['database_writes'])

    def test_missing_prior_id_or_unverified_sort_preserves_existing_frontier(self):
        old=[card('missing-head'+str(i),author='Old '+str(i)) for i in range(30)]
        self.run_frontier_capture(old,evidence(old))
        journal=self.frontier_journal();before=journal.frontier(self.store['id']);journal.close()
        writer=pilot.SourceWriter(None,self.store,Path(self.tmp.name)/'SVReviewMaster/review-source-requests.sqlite3',commit=True)
        try:
            writer.observed=before['head'][:-1]
            self.assertFalse(writer.frontier_reached())
            self.assertFalse(writer.save_progress(newest_verified=True,finished=True)['observed_frontier_saved'])
            writer.observed=before['head'][7:8]+before['head'][:7]+before['head'][8:]
            self.assertTrue(writer.frontier_reached())
            self.assertFalse(writer.save_progress(newest_verified=False,finished=True)['observed_frontier_saved'])
            self.assertEqual(writer.journal.frontier(self.store['id']),before)
        finally:writer.journal.close()

    def test_small_full_feed_then_daily_is_idempotent_without_short_or_unverified_frontier(self):
        records=[card('small'+str(i),author='Small '+str(i)) for i in range(4)]
        result,_,_=self.run_frontier_capture(records,evidence(records),small=True)
        self.assertEqual(result['status'],'SMALL_FEED_DAILY_READY')
        self.assertEqual(result['confirmed_new'],4)
        self.assertFalse(result['full_coverage_verified'])
        self.assertTrue(result['historical_coverage_unknown'])
        journal=self.frontier_journal();self.assertIsNone(journal.frontier(self.store['id']));journal.close()
        before=self.saved()
        records.append(card('small-next',author='Small new'))
        result,_,_=self.run_frontier_capture(records,evidence(records),mode='recent',small=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['confirmed_new'],1)
        self.assertFalse(result['observed_frontier_saved'])
        self.assertFalse(result['boundary_advanced'])
        self.assertTrue(all(r in self.saved() for r in before))
        result,_,_=self.run_frontier_capture(records,evidence(records),mode='recent',small=True)
        self.assertEqual(result['confirmed_new'],0)
        self.assertFalse(result['database_writes'])
        self.assertEqual(len(self.saved()),5)
        journal=self.frontier_journal();self.assertIsNone(journal.frontier(self.store['id']));journal.close()

    def test_small_full_feed_held_reviews_do_not_claim_daily_completion(self):
        records=[card('held-small'+str(i),author='Held Small '+str(i)) for i in range(4)]
        proof=evidence(records);proof.pop(hashlib.sha256(records[0]['source_id'].encode()).hexdigest())
        self.run_frontier_capture(records[1:],evidence(records[1:]),small=True)
        result,_,_=self.run_frontier_capture(records,proof,mode='recent',small=True)
        self.assertNotEqual(result['daily_status'],'COMPLETED')
        self.assertEqual(result['daily_unresolved'],1)
        self.assertFalse(result['observed_frontier_saved'])
        self.assertEqual(result['historical_backlog'],0)

    def test_ayud_57_plus_verified_rating_only_finishes_58_without_replaying_or_mutating_rows(self):
        records=[card('ayud-fixture-'+str(i),author='Ayud fixture '+str(i)) for i in range(58)]
        records[4].update(body='',body_scope='NOT_DETECTED',body_absence_evidence='NO_KNOWN_TEXT_NODES',date_label='3 weeks ago')
        stored=records[:4]+records[5:]
        self.writer().append(stored,evidence(stored))
        # Match the production shape: 57 linked rows plus 37 older unlinked
        # historical rows. Visible-source count is not the total stored count.
        legacy=[card('older-unlinked-'+str(i),author='Older unrelated author '+str(i)) for i in range(37)]
        self.api('POST','reviews',body=[item['row'] for item in self.writer().plan(legacy,evidence(legacy))])
        before=self.saved();self.assertEqual(len(before),94)
        (Path(self.tmp.name)/'SVReviewMaster').mkdir(exist_ok=True)
        journal=self.frontier_journal();other=str(uuid4());other_small=str(uuid4())
        head=[f'{i:064x}' for i in range(30)]
        journal.record_progress(other,head,set(head),{},frontier_generation=0,unknown_history=True)
        journal.record_progress(other_small,head[:2],set(head[:2]),{},small_feed_generation=0)
        other_before=journal.frontier(other);small_before=journal.small_feed(other_small);journal.close()
        proof=evidence(records);source=hashlib.sha256(records[4]['source_id'].encode()).hexdigest()
        proof[source].update(more_verified=False,rating_only_verified=False)
        result,_,_=self.run_frontier_capture(records,proof,small=True)
        self.assertEqual(result['status'],'BOOTSTRAP_INCOMPLETE')
        self.assertFalse(result['small_observation_saved'])
        self.assertEqual(result['held_reasons'],{'more_resolution_unverified':1})
        self.assertEqual(self.saved(),before)
        result,_,_=self.run_frontier_capture(records,evidence(records),small=True)
        self.assertEqual(result['status'],'SMALL_FEED_DAILY_READY');self.assertEqual(result['confirmed_new'],1)
        self.assertEqual(result['historical_backlog'],0);self.assertTrue(result['small_observation_saved'])
        after=self.saved();self.assertEqual(len(after),95);self.assertTrue(all(row in after for row in before))
        self.assertEqual(len(self.api('GET','review_source_links',query={'store_id':'eq.'+self.store['id']})),58)
        self.assertEqual(sum(not row['has_text'] for row in after),1)
        journal=self.frontier_journal();self.assertEqual(len(journal.small_feed(self.store['id'])['ids']),58)
        self.assertEqual(journal.pending_requests(self.store['id']),[])
        self.assertEqual(journal.frontier(other),other_before);self.assertEqual(journal.small_feed(other_small),small_before);journal.close()
        result,_,_=self.run_frontier_capture(records,evidence(records),mode='recent',small=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertEqual(result['confirmed_new'],0)
        self.assertFalse(result['database_writes']);self.assertEqual(self.saved(),after)

    def test_verified_small_bootstrap_keeps_legacy_ambiguity_but_unblocks_daily_new_ids(self):
        legacy=[card('legacy-text',author='Historical A',body='Stored translated text'),
                card('legacy-empty',author='Historical B',body='',date='11 months ago')]
        legacy[1]['body_absence_evidence']='NO_KNOWN_TEXT_NODES'
        old=self.writer().plan(legacy,evidence(legacy))
        self.api('POST','reviews',body=[r['row'] for r in old])
        before=self.saved()
        live=[card('live-original',author='Historical A',body='Different verified original body'),
              card('live-empty',author='Historical B',body='',date='a year ago')]
        live[1]['body_absence_evidence']='NO_KNOWN_TEXT_NODES'
        result,_,_=self.run_frontier_capture(live,evidence(live),small=True)
        self.assertEqual(result['status'],'SMALL_FEED_DAILY_READY')
        self.assertEqual(result['historical_identity_pending'],2)
        self.assertTrue(result['small_observation_saved'])
        self.assertEqual(self.saved(),before)
        journal=self.frontier_journal();saved=journal.small_feed(self.store['id']);self.assertEqual(len(saved['ids']),2);journal.close()
        result,_,_=self.run_frontier_capture(live,evidence(live),mode='recent',small=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['daily_unresolved'],0)
        self.assertEqual(result['historical_backlog'],2)
        self.assertFalse(result['database_writes'])
        live.append(card('genuine-new',author='New distinct reviewer',date='5 minutes ago'))
        result,_,_=self.run_frontier_capture(live,evidence(live),mode='recent',small=True,published_at=1_800_003_600)
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertEqual(result['confirmed_new'],1)
        self.assertTrue(all(r in self.saved() for r in before))
        journal=self.frontier_journal();head=journal.small_feed(self.store['id']);journal.close()
        live.append(card('new-unverified',author='New unverified reviewer',date='5 minutes ago'))
        proof=evidence(live);proof.pop(hashlib.sha256(b'new-unverified').hexdigest())
        result,_,_=self.run_frontier_capture(live,proof,mode='recent',small=True,published_at=1_800_007_200)
        self.assertEqual(result['daily_unresolved'],1);self.assertNotEqual(result['daily_status'],'COMPLETED')
        journal=self.frontier_journal();self.assertEqual(journal.small_feed(self.store['id']),head);self.assertIsNone(journal.frontier(self.store['id']));journal.close()

    def test_small_feed_lost_post_reconciles_before_advancing_observation(self):
        live=[card('small-safe-'+str(i),author='Safe '+str(i)) for i in range(2)]
        self.run_frontier_capture(live,evidence(live),small=True)
        journal=self.frontier_journal();before=journal.small_feed(self.store['id']);journal.close()
        live.append(card('small-lost',author='New lost-response review'))
        api=self.api
        def lost(method,table,**kwargs):
            result=api(method,table,**kwargs)
            if table=='rpc/append_review_sources':raise OSError('lost response')
            return result
        with patch.object(production,'supabase_request',side_effect=lost):
            with self.assertRaises(OSError):self.run_frontier_capture(live,evidence(live),mode='recent',small=True)
        journal=self.frontier_journal();self.assertEqual(journal.small_feed(self.store['id']),before);journal.close()
        rows=self.saved()
        def get_only(method,table,**kwargs):
            self.assertEqual(method,'GET');return api(method,table,**kwargs)
        with patch.object(production,'supabase_request',side_effect=get_only):
            result,_,_=self.run_frontier_capture(live,evidence(live),mode='recent',small=True,verify_receipts=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertEqual(result['recovered_operations'],1)
        self.assertEqual(self.saved(),rows)

    def test_bounded_125_full_feed_never_seeds_ordered_frontier_even_with_ui_sort_state(self):
        records=[card('bounded-full'+str(i),author='Full '+str(i)) for i in range(125)]
        result,_,_=self.run_frontier_capture(records,evidence(records),small=True,small_ui=True)
        self.assertEqual(result['status'],'SMALL_FEED_DAILY_READY')
        self.assertEqual(result['confirmed_new'],125)
        self.assertFalse(result['observed_frontier_saved']);self.assertFalse(result['boundary_advanced'])
        journal=self.frontier_journal()
        self.assertEqual(len(journal.small_feed(self.store['id'])['ids']),125)
        self.assertIsNone(journal.frontier(self.store['id']));journal.close()
        rows=self.saved()
        result,_,_=self.run_frontier_capture(records,evidence(records),mode='recent',small=True,small_ui=True)
        self.assertEqual(result['status'],'DAILY_COMPLETE');self.assertFalse(result['database_writes'])
        self.assertEqual(self.saved(),rows)

    def test_explicit_bootstrap_then_daily_preserves_unknown_history_and_backlog(self):
        (Path(self.tmp.name)/'SVReviewMaster').mkdir()
        journal=self.frontier_journal()
        journal.record_progress(self.store['id'],['f'*64],set(),{'f'*64:'legacy_identity_ambiguous'})
        journal.close()
        old=[card('head'+str(i),author='Head '+str(i)) for i in range(35)]
        proof=evidence(old);proof.pop(hashlib.sha256(old[0]['source_id'].encode()).hexdigest())
        result,audited,_=self.run_frontier_capture(old,proof)
        self.assertEqual(result['status'],'FRONTIER_BOOTSTRAPPED')
        self.assertEqual(len(set(audited)),30)
        self.assertEqual(result['observed'],30)
        self.assertEqual(result['historical_backlog'],2)
        self.assertTrue(result['historical_coverage_unknown'])
        self.assertTrue(result['coverage_incomplete'])
        self.assertFalse(result['boundary_advanced'])
        self.assertFalse(result['full_coverage_verified'])
        before=self.saved()
        self.assertEqual(len(before),29)
        journal=self.frontier_journal();head=journal.frontier(self.store['id'])
        self.assertEqual(len(head['head']),30);self.assertTrue(head['unknown_history']);journal.close()
        # A separate SourceWriter process/session consumes the saved local head.
        new=[card('next'+str(i),author='Next '+str(i)) for i in range(5)]
        records=new+old[:30];proof=evidence(records)
        proof.pop(hashlib.sha256(old[0]['source_id'].encode()).hexdigest())
        result,_,_=self.run_frontier_capture(records,proof,mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['daily_unresolved'],0)
        self.assertEqual(result['confirmed_new'],5)
        self.assertEqual(result['historical_backlog'],2)
        self.assertTrue(result['historical_coverage_unknown'])
        self.assertFalse(result['boundary_advanced'])
        self.assertEqual(len(self.saved()),34)
        self.assertTrue(all(row in self.saved() for row in before))
        self.assertEqual(self.api('GET','review_source_baselines',query={'store_id':'eq.'+self.store['id']}),[])

    def test_bootstrap_unverified_or_short_head_cannot_establish_frontier(self):
        records=[card('short'+str(i),author='Short '+str(i)) for i in range(29)]
        result,audited,_=self.run_frontier_capture(records,evidence(records),verified=False)
        self.assertEqual(result['status'],'NEWEST_SORT_ACTION_OBSERVED_ONLY')
        self.assertEqual(audited,[])
        self.assertEqual(self.saved(),[])
        journal=self.frontier_journal();self.assertIsNone(journal.frontier(self.store['id']));journal.close()
        result,_,_=self.run_frontier_capture(records,evidence(records))
        self.assertEqual(result['status'],'BOOTSTRAP_INCOMPLETE')
        self.assertFalse(result['observed_frontier_saved'])
        self.assertTrue(result['historical_coverage_unknown'])
        self.assertTrue(result['coverage_incomplete'])
        journal=self.frontier_journal();self.assertIsNone(journal.frontier(self.store['id']));journal.close()

    def test_bootstrap_timeout_retry_is_idempotent_and_existing_head_skips_browser(self):
        records=[card('bounded-head'+str(i),author='Bounded '+str(i)) for i in range(30)]
        result,_,_=self.run_frontier_capture(records,evidence(records),stop='COLLECTION_TIME_BUDGET')
        self.assertFalse(result['observed_frontier_saved'])
        self.assertEqual(result['status'],'COLLECTION_TIME_BUDGET')
        before=self.saved()
        journal=self.frontier_journal();self.assertIsNone(journal.frontier(self.store['id']));journal.close()
        result,_,_=self.run_frontier_capture(records,evidence(records))
        self.assertEqual(result['status'],'FRONTIER_BOOTSTRAPPED')
        self.assertEqual(self.saved(),before)
        journal=self.frontier_journal();frontier=journal.frontier(self.store['id']);journal.close()
        result,audited,calls=self.run_frontier_capture(records,evidence(records))
        self.assertEqual(result['status'],'BOOTSTRAP_ALREADY_ESTABLISHED')
        self.assertEqual(calls,0);self.assertEqual(audited,[])
        journal=self.frontier_journal();self.assertEqual(journal.frontier(self.store['id']),frontier);journal.close()

    def test_bootstrap_lost_post_blocks_frontier_until_receipt_reconciled(self):
        records=[card('lost-head'+str(i),author='Lost '+str(i)) for i in range(30)]
        api=self.api
        def lost(method,table,**kwargs):
            result=api(method,table,**kwargs)
            if table=='rpc/append_review_sources':raise OSError('lost response')
            return result
        with patch.object(production,'supabase_request',side_effect=lost):
            with self.assertRaises(OSError):self.run_frontier_capture(records,evidence(records))
        before=self.saved()
        journal=self.frontier_journal()
        self.assertIsNone(journal.frontier(self.store['id']))
        self.assertEqual(len(journal.pending_requests(self.store['id'])),1);journal.close()
        def get_only(method,table,**kwargs):
            self.assertEqual(method,'GET')
            return api(method,table,**kwargs)
        with patch.object(production,'supabase_request',side_effect=get_only):
            result,_,_=self.run_frontier_capture(records,evidence(records),verify_receipts=True)
        self.assertEqual(result['status'],'FRONTIER_BOOTSTRAPPED')
        self.assertEqual(result['recovered_operations'],1)
        self.assertEqual(self.saved(),before)


    def test_daily_unverified_newest_does_not_fall_back_or_write(self):
        records=[card(f'unverified-old-{i}',author=f'Prior {i}') for i in range(30)]
        self.run_frontier_capture(records,evidence(records))
        before=self.saved()
        for _ in range(2):
            result,audited,_=self.run_frontier_capture(records,evidence(records),mode='recent',verified=False)
            self.assertEqual(result['status'],'NEWEST_SORT_ACTION_OBSERVED_ONLY')
            self.assertFalse(result['database_writes'])
            self.assertFalse(result['observed_frontier_saved'])
            self.assertEqual(audited,[])
        self.assertEqual(self.saved(),before)

    def test_actual_daily_overlap_accepts_more_than_100_new_reviews(self):
        old=[card(f'old-daily-{i}',author=f'Old {i}') for i in range(30)]
        fresh=[card(f'new-daily-{i}',author=f'New {i}') for i in range(105)]
        self.run_frontier_capture(old,evidence(old))
        records=fresh+old[:7]+old[8:]
        result,audited,_=self.run_frontier_capture(records,evidence(records),mode='recent')
        self.assertEqual(result['status'],'DAILY_COMPLETE')
        self.assertEqual(result['confirmed_new'],105)
        self.assertEqual(set(audited),{r['source_id'] for r in fresh})
        self.assertEqual(len(self.saved()),135)

    def test_real_batch_callback_uses_the_source_writer(self):
        raw=card('batch')
        page=Mock()
        context=Mock(pages=[])
        def capture(*args,stream,**kwargs):
            self.assertFalse(kwargs['stream_recent'])
            state=stream(page,Mock())
            self.assertEqual(state['observed'],1)
            return dict(status='STREAM_CAPTURE_FINISHED',stop_reason='ROUND_LIMIT',expected_total_user_observed=500)
        page.locator.return_value.evaluate_all.return_value=['batch']
        def audit(*args,evidence_sink,**kwargs):
            evidence_sink.update(evidence([raw]))
            return dict(context_lost=False,identity_mismatch=0)
        task=dict(key='synthetic',store_id=self.store['id'],name=self.store['store_name'],country='Synthetic',pair='fixture',url='https://www.google.com/maps/place/fixture')
        with patch.dict(os.environ,LOCALAPPDATA=self.tmp.name),patch.object(pilot.probe,'verified_db_store',return_value=self.store), \
             patch.object(pilot.probe,'run_once',side_effect=capture), \
             patch.object(pilot.probe,'audit_loaded_fields',return_value=({},[raw])), \
             patch.object(pilot.probe,'audit_body_sample',side_effect=audit):
            Path(self.tmp.name,'SVReviewMaster').mkdir()
            result=batch.run_store(context,None,task,True,None,mode='initial-history')
        self.assertEqual(result['confirmed_new'],1)
        self.assertTrue(result['coverage_incomplete'])
        self.assertFalse(result['boundary_advanced'])
        self.assertEqual(len(self.saved()),1)


if __name__=='__main__':
    unittest.main(verbosity=2)
