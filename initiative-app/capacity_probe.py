"""One-off deployment probe in an isolated schema on the same free resources.

This is explicitly invoked for capacity verification, never for normal startup.
It exercises the real HTTP handlers with real PostgreSQL writes and removes only
its own randomly named test schema when finished.
"""
import concurrent.futures
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

import psycopg
from psycopg import sql


def percentile(values, quantile):
    return round(sorted(values)[max(0, math.ceil(len(values)*quantile)-1)], 3)


def main():
    schema = "capacity_" + uuid.uuid4().hex
    connection = os.environ["DATABASE_URL"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = "http://127.0.0.1:" + str(port)
    report = {"scope": "same-free-instance-loopback-http-and-isolated-postgres-schema",
              "clients": 80, "cases": []}
    child = None
    ready = False
    try:
        with psycopg.connect(connection, connect_timeout=12, autocommit=True) as con:
            con.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            has_public = con.execute("SELECT to_regclass('public.responses')").fetchone()[0] is not None
            before = con.execute("SELECT count(*) FROM public.responses").fetchone()[0] if has_public else None
        env = {**os.environ, "DATABASE_SCHEMA": schema}
        child = subprocess.Popen(
            [sys.executable, "-m", "gunicorn", "--bind", "127.0.0.1:"+str(port),
             "--workers", "1", "--threads", "8", "--timeout", "60",
             "--access-logfile", "/dev/null", "app:create_app()"],
            cwd=Path(__file__).parent, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        for _ in range(100):
            if child.poll() is not None:
                raise RuntimeError("capacity-worker-did-not-start")
            try:
                with urllib.request.urlopen(base+"/health", timeout=2) as r:
                    ready = r.status == 200
                if ready:
                    break
            except Exception:
                time.sleep(.3)
        if not ready:
            raise RuntimeError("capacity-worker-not-ready")

        first_receipt = []

        def run_case(label, spread, same_company=False):
            began = time.monotonic()
            def actor(i):
                wait = began + i*spread/80 - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                try:
                    start = time.monotonic()
                    with urllib.request.urlopen(base+"/", timeout=35) as response:
                        assert response.status == 200
                        assert "填写单位名称" in response.read().decode()
                    page_time = time.monotonic()-start
                    company = "并发测试统一单位" if same_company else "并发测试单位"+label+str(i)
                    data = json.dumps({"company": company,
                        "response_id": "capacity-"+label+"-"+str(i),
                        "confirmed": "已阅读并确认响应"}).encode()
                    start = time.monotonic()
                    req = urllib.request.Request(base+"/api/responses", data=data,
                        headers={"Content-Type":"application/json"}, method="POST")
                    with urllib.request.urlopen(req, timeout=35) as response:
                        body = json.load(response)
                        assert response.status in (200,201) and body["success"] is True
                        if not first_receipt:
                            first_receipt.append(body["record"]["pdfUrl"])
                        created = response.status == 201
                    return {"ok":True,"page":page_time,"submit":time.monotonic()-start,
                            "created":created}
                except Exception as error:
                    return {"ok":False,"error":type(error).__name__}
            with concurrent.futures.ThreadPoolExecutor(max_workers=80) as pool:
                results = list(pool.map(actor, range(80)))
            successful = [x for x in results if x["ok"]]
            summary = {"case":label,"spread_seconds":spread,"succeeded":len(successful),
                       "failed":80-len(successful),"created":sum(x["created"] for x in successful),
                       "wall_seconds":round(time.monotonic()-began,3)}
            if successful:
                summary.update(page_p95_seconds=percentile([x["page"] for x in successful],.95),
                    submit_p95_seconds=percentile([x["submit"] for x in successful],.95),
                    submit_max_seconds=round(max(x["submit"] for x in successful),3))
            report["cases"].append(summary)
            print("CAPACITY_PROGRESS "+json.dumps(summary),flush=True)
            assert summary["failed"] == 0, "capacity-case-has-failures"
            assert summary["created"] == (1 if same_company else 80), "incorrect-deduplication"

        run_case("80-in-30-seconds",30)
        run_case("80-at-once",0)
        run_case("80-same-company-at-once",0,True)
        with urllib.request.urlopen(base+first_receipt[0],timeout=35) as response:
            assert response.status == 200 and response.read(4) == b"%PDF"
        with psycopg.connect(connection,connect_timeout=12,autocommit=True) as con:
            records = con.execute(sql.SQL("SELECT count(*) FROM {}.responses").format(sql.Identifier(schema))).fetchone()[0]
            after = con.execute("SELECT count(*) FROM public.responses").fetchone()[0] if has_public else None
        report.update(test_records=records, expected_test_records=161,
                      production_records_before=before,production_records_after=after,
                      pdf_download_verified=True)
        assert records == 161
        report["passed"] = True
    except Exception as error:
        report.update(passed=False,error=type(error).__name__)
    finally:
        if child is not None:
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill();child.wait()
        try:
            with psycopg.connect(connection,connect_timeout=12,autocommit=True) as con:
                con.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
            report["test_schema_removed"] = True
        except Exception:
            report["test_schema_removed"] = False
        print("CAPACITY_RESULT "+json.dumps(report),flush=True)
        if os.environ.get("CAPACITY_REPORT_PATH"):
            Path(os.environ["CAPACITY_REPORT_PATH"]).write_text(json.dumps(report, indent=2))
    return 0 if report.get("passed") and report.get("test_schema_removed") else 1


if __name__ == "__main__":
    sys.exit(main())
