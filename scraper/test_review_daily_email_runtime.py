import unittest
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from urllib.error import HTTPError
from review_daily_email_runtime import collect, send_report, ReadOnlyDB, KST, claim_delivery, main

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

class DeliveryTests(unittest.TestCase):
    env={"GITHUB_REPOSITORY":"youngseolg-beep/google-maps-dashboard","GITHUB_SHA":"a"*40,"GITHUB_TOKEN":"fake"}

    def test_duplicate_claim_checks_exact_remote_ref(self):
        error=HTTPError("https://api.github.com",422,"ref exists",{},None)
        with patch("review_daily_email_runtime.urlopen",side_effect=error), patch("review_daily_email_runtime.delivery_exists",return_value=True):
            self.assertFalse(claim_delivery("daily/2026-12-08",self.env))
        with patch("review_daily_email_runtime.urlopen",side_effect=error), patch("review_daily_email_runtime.delivery_exists",return_value=False):
            with self.assertRaises(RuntimeError):
                claim_delivery("daily/2026-12-08",self.env)

    def test_existing_claim_never_starts_smtp_or_reads_database(self):
        with patch("review_daily_email_runtime.delivery_exists",return_value=True), patch("review_daily_email_runtime.dashboard_db") as db, patch("review_daily_email_runtime.send_report") as smtp:
            self.assertEqual(main(["--daily"],datetime(2026,12,8,11,tzinfo=KST)),0)
            db.assert_not_called()
            smtp.assert_not_called()

    def test_db_failure_defers_then_reports_unknown(self):
        with patch("review_daily_email_runtime.delivery_exists",return_value=False), patch("review_daily_email_runtime.dashboard_db",side_effect=OSError), patch("review_daily_email_runtime.send_report",return_value=True) as smtp:
            self.assertEqual(main(["--daily"],datetime(2026,12,8,10,30,tzinfo=KST)),0)
            smtp.assert_not_called()
            self.assertEqual(main(["--daily"],datetime(2026,12,8,13,30,tzinfo=KST)),0)
            self.assertIn("신규 리뷰 저장 수: 미확인",smtp.call_args.args[0]["body"])

    def test_uncertain_smtp_result_retains_claim(self):
        env={"REPORT_SMTP_HOST":"smtp.example.invalid","REPORT_SMTP_PORT":"587","REPORT_SMTP_USER":"test",
             "REPORT_SMTP_PASSWORD":"fake","REPORT_EMAIL_FROM":"sender@example.invalid","REPORT_EMAIL_TO":"receiver@example.invalid"}
        with patch("review_daily_email_runtime.smtplib.SMTP") as smtp:
            client=smtp.return_value.__enter__.return_value
            client.send_message.side_effect=ConnectionError
            claim=MagicMock(return_value=True)
            with self.assertRaises(ConnectionError):
                send_report({"subject":"test","body":"test"},env,claim=claim)
            claim.assert_called_once()
            client.send_message.assert_called_once()

    def test_time_zone_aware_completion(self):
        db=FakeDB()
        rows=db.rows
        db.rows=lambda table,params: rows(table,params) if table=="stores" else [
            {"id":154,"last_crawled_at":"2026-12-08T01:56:48+00:00","stores":[{"store_id":"a","daily_status":"COMPLETED"}]}]
        r=collect(db,datetime(2026,12,8,2,0,tzinfo=timezone.utc))
        self.assertTrue(r["subject"].endswith("2026-12-08"))
        self.assertIn("2026-12-08 10:56:48 (KST)",r["body"])
