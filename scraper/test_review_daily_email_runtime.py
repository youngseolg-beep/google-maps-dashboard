import unittest
from unittest.mock import patch, MagicMock
from datetime import datetime
from review_daily_email_runtime import collect, send_report, ReadOnlyDB, KST

class FakeDB:
    def rows(self,table,params):
        if table=="stores": return [{"id":"a"}]
        return [{"id":154,"last_crawled_at":"2026-12-07 10:56:48",
                 "stores":[{"store_id":"a","daily_status":"COMPLETED","collection_reason":"DAILY_COMPLETE","write_outcome_uncertain":False}]}]
    def get(self,table,params,count=False):
        assert table=="reviews" and count
        return 4 if "and" in params else 117

class RuntimeTest(unittest.TestCase):
    def test_collect(self):
        r=collect(FakeDB(),datetime(2026,12,7,13,30,tzinfo=KST))
        self.assertEqual(r["status"],"성공")
        self.assertIn("117건",r["body"])
        self.assertIn("4건",r["body"])
    def test_empty_run_is_unfinished(self):
        db=FakeDB()
        db.rows=lambda table,params: [{"id":"a"}] if table=="stores" else [{"id":154,"last_crawled_at":"2026-12-07 09:00:00","stores":[]}]
        self.assertEqual(collect(db,datetime(2026,12,7,13,30,tzinfo=KST))["status"],"실패")
    def test_no_config(self):
        with self.assertRaises(ValueError): send_report({}, {})
    def test_get_only(self):
        db=ReadOnlyDB("https://example.supabase.co","fake")
        with patch("review_daily_email_runtime.urlopen") as call:
            with self.assertRaises(ValueError): db.get("other",{})
            call.assert_not_called()
    def test_smtp_tls(self):
        env={"REPORT_SMTP_HOST":"smtp.example.invalid","REPORT_SMTP_PORT":"587","REPORT_SMTP_USER":"test","REPORT_SMTP_PASSWORD":"fake","REPORT_EMAIL_FROM":"sender@example.invalid","REPORT_EMAIL_TO":"receiver@example.invalid"}
        with patch("review_daily_email_runtime.smtplib.SMTP") as smtp:
            c=smtp.return_value.__enter__.return_value
            c.send_message.return_value={}
            send_report({"subject":"test","body":"test"},env)
            c.starttls.assert_called_once()
            c.login.assert_called_once_with("test","fake")
            c.send_message.assert_called_once()

if __name__=="__main__": unittest.main()
