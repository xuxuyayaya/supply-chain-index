"""Functional tests for persistence, permissions, receipts and spreadsheet safety."""
import importlib.util
import io
import json
import secrets
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz
from openpyxl import load_workbook

spec = importlib.util.spec_from_file_location("initiative_app", Path(__file__).with_name("app.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.password = secrets.token_urlsafe(24)
        self.config = dict(TESTING=True, SECRET_KEY=secrets.token_urlsafe(40),
                           ADMIN_PASSWORD=self.password, DATA_DIR=self.temp.name,
                           DATABASE_URL="",
                           SESSION_COOKIE_SECURE=False)
        self.app = module.create_app(self.config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def submit(self, company="测试企业有限公司", response_id="test-response-001", client=None):
        return (client or self.client).post("/api/responses", json=dict(
            company=company, response_id=response_id, confirmed="已阅读并确认响应",
            confirmedAt="1990-01-01", version="untrusted-version"))

    def login(self, client=None):
        r = (client or self.client).post("/api/admin/login", json={"password":self.password})
        self.assertEqual(r.status_code, 200)
        return r.json["csrf"]

    def test_durable_idempotent_server_timestamp(self):
        r = self.submit(); self.assertEqual(r.status_code, 201)
        record = r.json["record"]
        self.assertNotIn("1990", record["confirmedAt"])
        self.assertTrue(record["confirmedAt"].endswith("+08:00"))
        self.assertEqual(record["version"], "2026-12-18")
        self.assertEqual(self.submit().json["record"],record)
        second_app = module.create_app(self.config)
        second = second_app.test_client()
        duplicate = self.submit(response_id="another-response-002",client=second)
        self.assertEqual(duplicate.json["record"], record)
        self.login(second)
        self.assertEqual(second.get("/api/admin/responses").json["total"], 1)
        self.assertEqual(self.submit(company="另一企业有限公司").status_code,409)
        self.assertTrue(list(Path(self.temp.name,"backups").glob("*.sqlite3")))

    def test_private_records_and_authenticated_export(self):
        self.submit()
        for path in ["/api/admin/responses","/api/admin/export.xlsx","/api/admin/backup.sqlite3"]:
            self.assertEqual(self.client.get(path).status_code,401)
        csrf=self.login()
        self.assertEqual(self.client.get("/api/admin/responses").json["total"],1)
        self.assertEqual(self.client.post("/api/admin/logout",json={}).status_code,403)
        self.assertEqual(self.client.post("/api/admin/logout",json={},headers={"X-CSRF-Token":csrf}).status_code,200)
        self.assertEqual(self.client.get("/api/admin/responses").status_code,401)

    def test_company_filter_excel_formula_and_backup(self):
        self.submit(company="=HYPERLINK(\"https://example.com\")",response_id="formula-response-001")
        self.submit(company="另一企业有限公司",response_id="normal-response-002")
        self.login()
        data=self.client.get("/api/admin/responses?q=另一").json
        self.assertEqual(data["total"],1)
        workbook=load_workbook(io.BytesIO(self.client.get("/api/admin/export.xlsx").data))
        self.assertEqual(workbook.active.max_row,3)
        self.assertEqual(workbook.active["B2"].data_type,"s")
        self.assertEqual(workbook.active["B2"].value,'=HYPERLINK("https://example.com")')
        backup_response=self.client.get("/api/admin/backup.sqlite3")
        backup=backup_response.data
        backup_response.close()
        target=Path(self.temp.name,"download.sqlite3");target.write_bytes(backup)
        with sqlite3.connect(target) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM responses").fetchone()[0],2)
        self.assertEqual(self.client.get("/api/admin/responses?start=bad").status_code,400)

    def test_pdf_snapshot_and_unguessable_receipt(self):
        data=self.submit().json["record"]
        r=self.client.get(data["pdfUrl"]);self.assertEqual(r.status_code,200)
        d=fitz.open(stream=r.data,filetype="pdf");self.assertEqual(len(d),1)
        text=''.join(p.get_text() for p in d)
        self.assertIn("测试企业有限公司",text)
        self.assertIn("以下简称“区域平台”",text)
        # Change the saved version to prove PDF generation uses the record's snapshot.
        with sqlite3.connect(Path(self.temp.name,"responses.sqlite3")) as con:
            saved=json.loads(con.execute("SELECT content_json FROM responses").fetchone()[0])
            saved[1]="已归档倡议正文。"
            con.execute("UPDATE responses SET content_json=?",(json.dumps(saved,ensure_ascii=False),))
        pdf=self.client.get(data["pdfUrl"])
        doc=fitz.open(stream=pdf.data,filetype="pdf")
        self.assertIn("已归档倡议正文",''.join(p.get_text() for p in doc))
        self.assertEqual(self.client.get("/api/receipts/"+'x'*43+".pdf").status_code,404)
        self.assertEqual(self.client.head(data["pdfUrl"]).status_code,200)

    def test_validation_origin_lockout_and_password_rotation(self):
        self.assertEqual(self.client.post("/api/responses",json={}).status_code,400)
        self.assertEqual(self.submit(company="企业\n公司").status_code,400)
        self.assertEqual(self.client.post("/api/admin/login",json={"password":self.password},
            headers={"Origin":"https://attacker.example"}).status_code,403)
        for _ in range(10):
            self.assertEqual(self.client.post("/api/admin/login",json={"password":"wrong"}).status_code,401)
        self.assertEqual(self.client.post("/api/admin/login",json={"password":"wrong"}).status_code,429)
        with sqlite3.connect(Path(self.temp.name,"responses.sqlite3")) as con:
            con.execute("DELETE FROM login_attempts")
        self.login()
        cookie=self.client.get_cookie("initiative_admin").value
        new_config={**self.config,"ADMIN_PASSWORD":secrets.token_urlsafe(24)}
        rotated=module.create_app(new_config).test_client()
        rotated.set_cookie("initiative_admin",cookie)
        self.assertEqual(rotated.get("/api/admin/responses").status_code,401)

    def test_parallel_retries_create_only_one_record(self):
        def retry(_):
            return self.submit(client=self.app.test_client()).status_code
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses=list(pool.map(retry,range(12)))
        self.assertEqual(statuses.count(201),1)
        self.assertEqual(statuses.count(200),11)
        self.login()
        self.assertEqual(self.client.get("/api/admin/responses").json["total"],1)


if __name__=="__main__":
    unittest.main()
