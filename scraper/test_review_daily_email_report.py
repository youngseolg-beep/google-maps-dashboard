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
        self.assertIn("저장 가능한 신규 후보 미확인",out["body"])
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
