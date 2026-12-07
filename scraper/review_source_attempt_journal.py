"""Local source append attempt journal prototype. No remote writes or credentials."""
import json
import os
import re
import sqlite3
from pathlib import Path

from review_source_recovery import classify_recovery
from review_incremental_boundary import RECOVERY_WINDOW, valid_sequence

HEX = re.compile(r"[0-9a-f]{64}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def valid(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def frontier_checkpoint_blob(data, *, decrypt=False):
    """Current-user DPAPI on Windows. Non-Windows is used by isolated tests."""
    if os.name != 'nt':
        return data
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.addressof(buffer))
    result = DataBlob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
    transform.restype = wintypes.BOOL
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    release = ctypes.WinDLL('kernel32').LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        release(result.data)


class AttemptJournal:
    """One unresolved attempt per store; never authorizes a write or retry.

    Caller must use a private local directory with appropriate OS permissions.
    The legacy attempts table stores hashes only. Live source_requests also
    stores original review payloads for recovery; credentials and raw IDs
    are never part of those requests.
    """
    def __init__(self, path):
        self.path = Path(path).resolve()
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        self.db = sqlite3.connect(str(path), timeout=5)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA busy_timeout=5000")
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS attempts (
              attempt_id TEXT PRIMARY KEY, store_id TEXT NOT NULL,
              items TEXT NOT NULL, state TEXT NOT NULL
              CHECK(state IN ('PENDING','COMMITTED_CONFIRMED')) )""")
            self.db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_pending_store
              ON attempts(store_id) WHERE state='PENDING'""")
            self.db.execute('CREATE TABLE IF NOT EXISTS historical_backlog (store_id TEXT NOT NULL, source_hash TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(store_id,source_hash))')
            self.db.execute('CREATE TABLE IF NOT EXISTS backfill_progress (store_id TEXT PRIMARY KEY,generation INTEGER NOT NULL,max_observed INTEGER NOT NULL,reconcile_next INTEGER NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS daily_frontiers (store_id TEXT PRIMARY KEY, generation INTEGER NOT NULL, head TEXT NOT NULL, unknown_history INTEGER NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS small_feed_observations (store_id TEXT PRIMARY KEY,generation INTEGER NOT NULL,ids TEXT NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS daily_frontier_observations (store_id TEXT PRIMARY KEY,generation INTEGER NOT NULL,observation BLOB NOT NULL)')
            self.db.execute('CREATE TABLE IF NOT EXISTS daily_frontier_checkpoints (store_id TEXT NOT NULL,run_id INTEGER NOT NULL,evidence BLOB NOT NULL,PRIMARY KEY(store_id,run_id))')
            self.db.execute('CREATE TABLE IF NOT EXISTS daily_review_candidates (store_id TEXT NOT NULL,source_hash TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(store_id,source_hash))')
            self.db.execute('CREATE TABLE IF NOT EXISTS initial_review_collection (store_id TEXT PRIMARY KEY,completed INTEGER NOT NULL CHECK(completed IN (0,1)))')
            self.db.execute('CREATE TABLE IF NOT EXISTS daily_publication_cutoffs (store_id TEXT PRIMARY KEY,observed_at REAL NOT NULL)')

            self.db.execute('CREATE TABLE IF NOT EXISTS daily_candidate_observation_starts ('
                            'store_id TEXT NOT NULL,source_hash TEXT NOT NULL,started_at REAL NOT NULL,'
                            'PRIMARY KEY(store_id,source_hash))')

    def close(self):
        self.db.close()

    def frontier(self, store_id):
        row=self.db.execute('SELECT generation,head,unknown_history FROM daily_frontiers WHERE store_id=?',(store_id,)).fetchone()
        return dict(generation=row[0],head=json.loads(row[1]),unknown_history=bool(row[2])) if row else None

    def backlog(self, store_id):
        return dict(self.db.execute('SELECT source_hash,reason FROM historical_backlog WHERE store_id=?',(store_id,)))

    def frontier_observation(self, store_id, generation):
        row = self.db.execute('SELECT observation FROM daily_frontier_observations WHERE store_id=? AND generation=?',
                              (store_id, generation)).fetchone()
        return json.loads(frontier_checkpoint_blob(row[0], decrypt=True)) if row else None

    def save_frontier_checkpoint(self, store_id, run_id, evidence):
        payload = frontier_checkpoint_blob(json.dumps(evidence, separators=(',', ':')).encode())
        with self.db:
            self.db.execute('INSERT INTO daily_frontier_checkpoints VALUES (?,?,?) '
                            'ON CONFLICT(store_id,run_id) DO UPDATE SET evidence=excluded.evidence',
                            (store_id, run_id, payload))

    def confirmed_source_links(self, store_id):
        confirmed = set()
        for (result,) in self.db.execute('SELECT result FROM source_requests WHERE store_id=? AND result IS NOT NULL',
                                         (store_id,)):
            for item in json.loads(result)['outcomes']:
                if item['status'] in {'inserted', 'existing_source', 'linked_legacy'}:
                    confirmed.add((item['source_hash'], item['review_id']))
        return confirmed

    def daily_candidates(self, store_id):
        return dict(self.db.execute('SELECT source_hash,reason FROM daily_review_candidates WHERE store_id=?',
                                    (store_id,)))

    def daily_candidate_observation_starts(self, store_id):
        return dict(self.db.execute('SELECT source_hash,started_at FROM daily_candidate_observation_starts '
                                    'WHERE store_id=?',(store_id,)))

    def record_daily_candidates(self, store_id, candidates, known, held, *, observation_started_at=None):
        with self.db:
            previous = self.daily_candidates(store_id)
            for source in previous.keys() & known:
                self.db.execute('DELETE FROM daily_candidate_observation_starts WHERE store_id=? AND source_hash=?',
                                (store_id,source))
                self.db.execute('DELETE FROM daily_review_candidates WHERE store_id=? AND source_hash=?',
                                (store_id,source))
            for source in set(candidates)-known:
                # A revisit cannot timestamp an existing legacy hold.
                if observation_started_at is not None and source not in previous:
                    self.db.execute('INSERT INTO daily_candidate_observation_starts VALUES (?,?,?) '
                                    'ON CONFLICT DO NOTHING',(store_id,source,observation_started_at))
                self.db.execute('INSERT INTO daily_review_candidates VALUES (?,?,?) '
                                'ON CONFLICT(store_id,source_hash) DO UPDATE SET reason=excluded.reason WHERE ? IS NOT NULL',
                                (store_id,source,held.get(source,'capture_unresolved'),held.get(source)))

    def publication_cutoff(self, store_id):
        row = self.db.execute('SELECT observed_at FROM daily_publication_cutoffs WHERE store_id=?',
                              (store_id,)).fetchone()
        return row[0] if row else None

    def record_historical_candidate(self, store_id, source):
        with self.db:
            self.db.execute('INSERT INTO historical_backlog VALUES (?,?,?) ON CONFLICT DO NOTHING',
                            (store_id,source,'publication_predates_daily_window'))

    def initial_history_state(self, store_id):
        row = self.db.execute('SELECT completed FROM initial_review_collection WHERE store_id=?',(store_id,)).fetchone()
        return bool(row[0]) if row else None

    def start_initial_history(self, store_id):
        with self.db:
            self.db.execute('INSERT INTO initial_review_collection VALUES (?,0)',(store_id,))

    def finish_initial_history(self, store_id):
        with self.db:
            self.db.execute('UPDATE initial_review_collection SET completed=1 WHERE store_id=?',(store_id,))

    def small_feed(self,store_id):
        row=self.db.execute('SELECT generation,ids FROM small_feed_observations WHERE store_id=?',(store_id,)).fetchone()
        if row is None:return None
        try:ids=json.loads(row[1])
        except (ValueError,TypeError):raise ValueError('SMALL_FEED_OBSERVATION_INVALID') from None
        if (type(row[0]) is not int or row[0]<1 or not isinstance(ids,list) or not 0<len(ids)<=250
                or any(not valid(h,HEX) for h in ids) or len(set(ids))!=len(ids)):
            raise ValueError('SMALL_FEED_OBSERVATION_INVALID')
        return dict(generation=row[0],ids=ids)

    def record_progress(self, store_id, observed, known, held, *, frontier_generation=None,
                        unknown_history=None, small_feed_generation=None, frontier_observation=None, track_history=True,
                        publication_observed_at=None):
        """Save observed progress and outstanding IDs atomically, without advancing a DB baseline."""
        if (not valid(store_id,UUID) or len(set(observed))!=len(observed)
                or any(not valid(h,HEX) for h in observed)):
            raise ValueError('LOCAL_PROGRESS_INVALID')
        with self.db:
            if small_feed_generation is not None:
                if type(small_feed_generation) is not int or small_feed_generation<0 or not 0<len(observed)<=250:
                    raise ValueError('SMALL_FEED_SCOPE_INVALID')
                # Lock before CAS; this is an observation set, never a short
                # ordered frontier, committed DB baseline or identity link.
                self.db.execute('UPDATE small_feed_observations SET generation=generation WHERE store_id=?',(store_id,))
                prior=self.small_feed(store_id)
                if (prior['generation'] if prior else 0)!=small_feed_generation:
                    raise ValueError('SMALL_FEED_GENERATION_CONFLICT')
                pending=self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='source_requests'").fetchone()
                if pending and self.db.execute('SELECT 1 FROM source_requests WHERE store_id=? AND result IS NULL LIMIT 1',(store_id,)).fetchone():
                    raise ValueError('SMALL_FEED_PENDING_REQUEST')
                self.db.execute('INSERT INTO small_feed_observations VALUES (?,?,?) ON CONFLICT(store_id) DO UPDATE SET generation=excluded.generation,ids=excluded.ids',
                                (store_id,small_feed_generation+1,json.dumps(observed)))
            if track_history:
                for source in set(self.backlog(store_id)).intersection(known):
                    self.db.execute('DELETE FROM historical_backlog WHERE store_id=? AND source_hash=?',(store_id,source))
                for source in observed:
                    if source not in known:
                        reason = held.get(source)
                        self.db.execute('INSERT INTO historical_backlog VALUES (?,?,?) '
                                        'ON CONFLICT(store_id,source_hash) DO UPDATE SET reason=excluded.reason WHERE ? IS NOT NULL',
                                        (store_id,source,reason or 'capture_unresolved',reason))
            if frontier_generation is not None:
                if len(observed)<30:
                    raise ValueError('LOCAL_FRONTIER_TOO_SHORT')
                self.db.execute('UPDATE daily_frontiers SET generation=generation WHERE store_id=?',(store_id,))
                pending = self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='source_requests'").fetchone()
                if pending and self.db.execute('SELECT 1 FROM source_requests WHERE store_id=? AND result IS NULL LIMIT 1',
                                               (store_id,)).fetchone():
                    raise ValueError('LOCAL_FRONTIER_PENDING_REQUEST')
                previous=self.frontier(store_id)
                if (previous['generation'] if previous else 0)!=frontier_generation:
                    raise ValueError('LOCAL_FRONTIER_GENERATION_CONFLICT')
                self.db.execute('INSERT INTO daily_frontiers VALUES (?,?,?,?) ON CONFLICT(store_id) DO UPDATE SET generation=excluded.generation,head=excluded.head,unknown_history=excluded.unknown_history',
                    (store_id,frontier_generation+1,json.dumps(observed[:30]),int(unknown_history is not False)))
                if frontier_observation is not None:
                    if (not valid_sequence(frontier_observation) or len(frontier_observation) != RECOVERY_WINDOW
                            or frontier_observation != observed[:RECOVERY_WINDOW]
                            or not set(frontier_observation).issubset(known)):
                        raise ValueError('LOCAL_FRONTIER_OBSERVATION_INVALID')
                    payload = frontier_checkpoint_blob(json.dumps(frontier_observation).encode())
                    self.db.execute('INSERT INTO daily_frontier_observations VALUES (?,?,?) '
                                    'ON CONFLICT(store_id) DO UPDATE SET generation=excluded.generation,observation=excluded.observation',
                                    (store_id, frontier_generation+1, payload))
            elif unknown_history is not None:
                self.db.execute('UPDATE daily_frontiers SET unknown_history=? WHERE store_id=?',(int(unknown_history),store_id))
            if publication_observed_at is not None:
                self.db.execute('INSERT INTO daily_publication_cutoffs VALUES (?,?) '
                                'ON CONFLICT(store_id) DO UPDATE SET observed_at=max(observed_at,excluded.observed_at)',
                                (store_id,publication_observed_at))

    def backfill_progress(self, store_id):
        row=self.db.execute('SELECT generation,max_observed,reconcile_next FROM backfill_progress WHERE store_id=?',(store_id,)).fetchone()
        return dict(generation=row[0],max_observed=row[1],reconcile_next=bool(row[2])) if row else dict(generation=0,max_observed=0,reconcile_next=False)

    def record_backfill_progress(self,store_id,previous,observed,*,reconcile_next):
        if not valid(store_id,UUID) or type(observed) is not int or observed<0:
            raise ValueError('BACKFILL_PROGRESS_INVALID')
        with self.db:
            # Acquire the SQLite write lock before comparing a concurrent generation.
            self.db.execute('INSERT INTO backfill_progress VALUES (?,0,0,0) ON CONFLICT DO NOTHING',(store_id,))
            current=self.backfill_progress(store_id)
            if current['generation']!=previous['generation']:
                raise ValueError('BACKFILL_PROGRESS_GENERATION_CONFLICT')
            self.db.execute('UPDATE backfill_progress SET generation=?,max_observed=?,reconcile_next=? WHERE store_id=?',
                (current['generation']+1,max(current['max_observed'],observed),int(reconcile_next),store_id))

    def bind_backend(self, identity):
        """A staging journal must never replay requests into another project."""
        if not isinstance(identity,str) or not identity:
            raise ValueError('JOURNAL_BACKEND_INVALID')
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS source_backend (singleton INTEGER PRIMARY KEY CHECK(singleton=1), identity TEXT NOT NULL)')
            self.db.execute('INSERT INTO source_backend VALUES (1,?) ON CONFLICT DO NOTHING',(identity,))
            if self.db.execute('SELECT identity FROM source_backend WHERE singleton=1').fetchone()[0] != identity:
                raise ValueError('JOURNAL_BACKEND_MISMATCH')

    def prepare_request(self, request):
        """Durable live-writer envelope. Contains review bodies; keep outside Git."""
        if self.path.is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError('LIVE_JOURNAL_MUST_BE_OUTSIDE_REPOSITORY')
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS source_requests (
                operation_id TEXT PRIMARY KEY, store_id TEXT NOT NULL,
                payload TEXT NOT NULL, result TEXT)""")
            operation = request['p_operation_id']
            payload = json.dumps(request, sort_keys=True, separators=(',', ':'), allow_nan=False)
            self.db.execute('INSERT INTO source_requests VALUES (?,?,?,NULL) ON CONFLICT DO NOTHING',
                            (operation, request['p_store_id'], payload))
            if self.db.execute('SELECT payload FROM source_requests WHERE operation_id=?', (operation,)).fetchone()[0] != payload:
                raise ValueError('JOURNAL_REQUEST_CONFLICT')
        return operation

    def store_requests(self,store_id):
        self.pending_requests(store_id)  # Initialize the legacy lazy table if absent.
        return [(json.loads(payload),json.loads(result) if result else None)
                for payload,result in self.db.execute(
                    'SELECT payload,result FROM source_requests WHERE store_id=? ORDER BY rowid',(store_id,))]

    def pending_requests(self, store_id):
        # Initialize the table even on a fresh process with no prepared request.
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS source_requests (operation_id TEXT PRIMARY KEY, store_id TEXT NOT NULL, payload TEXT NOT NULL, result TEXT)')
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT payload FROM source_requests WHERE store_id=? AND result IS NULL ORDER BY rowid', (store_id,))]

    def confirm_request(self, request, result):
        if (not isinstance(result, dict) or result.get('operation_id') != request['p_operation_id']
                or not isinstance(result.get('outcomes'), list)
                or type(result.get('boundary_advanced')) is not bool):
            raise ValueError('SOURCE_RECEIPT_INVALID')
        expected = [item['source_hash'] for item in request['p_items']]
        outcomes = result['outcomes']
        if ([item.get('source_hash') for item in outcomes] != expected or any(
                item.get('status') not in {'inserted','existing_source','linked_legacy','unresolved'} for item in outcomes)):
            raise ValueError('SOURCE_RECEIPT_INCOMPLETE')
        if any(item['status'] != 'unresolved' and not valid(item.get('review_id'), UUID) for item in outcomes):
            raise ValueError('SOURCE_RECEIPT_IDENTITY_INVALID')
        with self.db:
            self.db.execute('UPDATE source_requests SET result=? WHERE operation_id=? AND result IS NULL',
                            (json.dumps(result, sort_keys=True), request['p_operation_id']))

    def prepare(self, attempt_id, store_id, items):
        if not valid(attempt_id, UUID) or not valid(store_id, UUID) or not isinstance(items, list) or not 1 <= len(items) <= 500:
            raise ValueError("JOURNAL_INPUT_INVALID")
        seen = [set(), set(), set()]
        for item in items:
            if not isinstance(item, dict) or set(item) != {"store_id","source_hash","review_id","review_key"} or item["store_id"] != store_id:
                raise ValueError("JOURNAL_ITEM_INVALID")
            for i, (key, pattern) in enumerate((("source_hash",HEX),("review_id",UUID),("review_key",HEX))):
                value = item[key]
                if not valid(value,pattern) or value in seen[i]:
                    raise ValueError("JOURNAL_ITEM_INVALID")
                seen[i].add(value)
        with self.db:
            self.db.execute("INSERT INTO attempts VALUES (?,?,?,'PENDING')",
                            (attempt_id,store_id,json.dumps(items,sort_keys=True,separators=(',',':'))))
        return {"status":"JOURNAL_PENDING","write_approved":False}

    def pending_count(self):
        return self.db.execute("SELECT count(*) FROM attempts WHERE state='PENDING'").fetchone()[0]

    def recover(self, attempt_id, rows, links, *, snapshot_verified=False):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT store_id,items,state FROM attempts WHERE attempt_id=?",(attempt_id,)).fetchone()
            if not row or row[2] != "PENDING":
                result = {"status":"JOURNAL_NO_PENDING_ATTEMPT","write_approved":False,"retry_authorized":False}
            else:
                result = classify_recovery(row[0],json.loads(row[1]),rows,links,snapshot_verified=snapshot_verified)
                # Only the complete exact-identity result can close an attempt.
                # Absent, mixed, or conflicting snapshots remain blocking.
                if result["status"] == "RECOVERY_COMMIT_CONFIRMED":
                    self.db.execute("UPDATE attempts SET state='COMMITTED_CONFIRMED' WHERE attempt_id=?",(attempt_id,))
            self.db.commit()
            return result
        except BaseException:
            self.db.rollback()
            raise


def self_test():
    from tempfile import TemporaryDirectory
    store = "10000000-0000-0000-0000-000000000001"
    aid = "20000000-0000-0000-0000-000000000001"
    other = "20000000-0000-0000-0000-000000000002"
    rid = "30000000-0000-0000-0000-000000000001"
    item = dict(store_id=store,source_hash="a"*64,review_id=rid,review_key="b"*64)
    row = dict(store_id=store,id=rid,review_key=item["review_key"])
    link = dict(store_id=store,source_hash=item["source_hash"],review_id=rid)
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"fixture.sqlite3"
        j = AttemptJournal(path)
        assert j.prepare(aid,store,[item])["write_approved"] is False
        assert j.pending_count() == 1
        j.close()
        j = AttemptJournal(path)
        assert j.pending_count() == 1
        try:
            j.prepare(other,store,[item])
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("second pending attempt accepted")
        assert j.recover(aid,[row],[link])["status"] == "RECOVERY_SNAPSHOT_UNVERIFIED"
        assert j.recover(aid,[],[],snapshot_verified=True)["status"] == "RECOVERY_FRESH_PLAN_REQUIRED"
        assert j.recover(aid,[row],[],snapshot_verified=True)["status"] == "RECOVERY_CONFLICT_HELD"
        assert j.pending_count() == 1
        assert j.recover(aid,[row],[link],snapshot_verified=True)["status"] == "RECOVERY_COMMIT_CONFIRMED"
        assert j.pending_count() == 0
        assert j.recover(aid,[row],[link],snapshot_verified=True)["status"] == "JOURNAL_NO_PENDING_ATTEMPT"
        try:
            j.prepare(other,store,[dict(item,body="must not store")])
        except ValueError:
            pass
        else:
            raise AssertionError("payload accepted")
        assert j.pending_count() == 0
        assert j.prepare(other,store,[item])["status"] == "JOURNAL_PENDING"
        j.close()
    print("SOURCE_ATTEMPT_JOURNAL_SELF_TEST_PASS")


if __name__ == "__main__":
    self_test()
