import unittest
from review_daily_email_report import daily_report

def store(key, status="COMPLETED", reason="DAILY_COMPLETE", uncertain=False):
    return dict(store_id=key,daily_status=status,collection_reason=reason,write_outcome_uncertain=uncertain)

def run(stores, end="2026-12-07 09:48:26"):
    return dict(stores=stores,finished_kst=end)

class DailyReportTests(unittest.TestCase):
    def report(self,runs,new=0,low=0,deadline=True):
        return daily_report(date_kst="2026-12-07",active_ids=["a","b"],runs=runs,new_count=new,low_count=low,deadline_reached=deadline)
    def test_success_zero_is_valid(self):
        self.assertEqual(self.report([run([store("a"),store("b")])])["status"],"성공")
    def test_success_counts(self):
        out=self.report([run([store("a"),store("b")])],117,4)
        self.assertIn("117건",out["body"])
        self.assertIn("4건",out["body"])
    def test_no_run_failure(self):
        self.assertEqual(self.report([])["status"],"실패")
    def test_no_run_before_deadline(self):
        self.assertEqual(self.report([],deadline=False)["status"],"진행 확인 필요")
    def test_partial(self):
        out=self.report([run([store("a"),store("b","PARTIAL","PARTIAL_NO_READY_ROWS")])])
        self.assertEqual(out["status"],"부분 완료")
        self.assertIn("수집 범위 또는 신규 후보 검증 미완료",out["body"])
    def test_retry_preserves_unattempted(self):
        out=self.report([run([store("a"),store("b","PARTIAL","PARTIAL_NO_READY_ROWS")]),
                         run([store("a","NOT_CHECKED","NOT_ATTEMPTED"),store("b")],"2026-12-07 10:56:48")],117,4)
        self.assertEqual(out["status"],"성공")
        self.assertIn("10:56:48",out["body"])
    def test_uncertain_not_success(self):
        self.assertEqual(self.report([run([store("a"),store("b",uncertain=True)])])["status"],"부분 완료")
    def test_invalid_counts(self):
        with self.assertRaises(ValueError): self.report([],1,2)

if __name__=="__main__": unittest.main()

class DailyScopeTests(unittest.TestCase):
    def check(self, runs, deadline=False, active=("a","b")):
        return daily_report(date_kst="2026-12-08",active_ids=active,runs=runs,new_count=0,
                            low_count=0,deadline_reached=deadline,store_names={"a":"매장 A"})

    def test_full_58_zero_new_with_historical_holds(self):
        ids=[str(i) for i in range(58)]
        report=self.check([run([dict(store(i),historical_identity_pending=44) for i in ids])],active=ids)
        self.assertEqual(report["subject"],"[SV REVIEW MASTER] 크롤링 성공 | 2026-12-08")
        self.assertEqual(len(report["body"].splitlines()),3)

    def test_open_run_is_never_completion(self):
        incomplete=run([store("a"),store("b")],None)
        self.assertEqual(self.check([incomplete])["status"],"진행 확인 필요")
        self.assertEqual(self.check([incomplete],True)["status"],"실패")

    def test_scoped_success_without_full_run_waits_until_deadline(self):
        scope=run([store("a"),store("b","NOT_CHECKED")])
        self.assertEqual(self.check([scope])["status"],"진행 확인 필요")
        self.assertEqual(self.check([scope],True)["status"],"부분 완료")

    def test_scoped_failure_preserves_prior_success(self):
        scope=run([store("a","FAILED","PROBE_ERROR")])
        self.assertEqual(self.check([run([store("a"),store("b")]),scope])["status"],"성공")

    def test_failure_reasons_reference_actual_store(self):
        report=self.check([run([store("a","FAILED","ACCESS_RESTRICTED_STOPPED"),store("b","FAILED","PROBE_ERROR")])])
        self.assertEqual(report["status"],"실패")
        self.assertIn("매장 A: Google Maps 접근 제한",report["body"])
