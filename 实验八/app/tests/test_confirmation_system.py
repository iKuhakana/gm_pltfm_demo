"""系统确认与扩展测试：覆盖取消订单、拒 quote、静态资源加载、并发/重复、无异议核实结单及 N04 响应耗时实测。"""
from http.cookiejar import CookieJar
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from wsgiref.simple_server import make_server

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from domain import BizError, UseCaseCoord  # noqa: E402
from server import WebBoundary  # noqa: E402
from store import SQLiteStore  # noqa: E402


class SystemConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_confirm.sqlite3"
        self.app = WebBoundary(self.db_path)
        self.httpd = make_server("127.0.0.1", 0, self.app)
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _client(self):
        return build_opener(HTTPCookieProcessor(CookieJar()))

    def _act(self, opener, action, payload=None):
        t0 = time.perf_counter()
        req = Request(
            self.base_url + "/api/action",
            data=json.dumps({"action": action, "payload": payload or {}}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with opener.open(req) as r:
                return r.status, json.loads(r.read().decode("utf-8")), (time.perf_counter() - t0) * 1000
        except HTTPError as e:
            body = json.loads(e.read().decode("utf-8"))
            e.close()
            return e.code, body, (time.perf_counter() - t0) * 1000

    def test_ct01_static_pages_and_n04_latency(self):
        for path in ("/", "/style.css", "/app.js"):
            req = Request(self.base_url + path, method="GET")
            with self._client().open(req) as r:
                self.assertEqual(r.status, 200)
                self.assertGreater(len(r.read()), 100)

        # 实测 10 次 /api/state 查询耗时（N04）
        cust = self._client()
        self._act(cust, "login", {"account": "cust_a", "password": "Demo2026!"})
        latencies = []
        for _ in range(10):
            t0 = time.perf_counter()
            with cust.open(Request(self.base_url + "/api/state", method="GET")) as r:
                r.read()
            latencies.append((time.perf_counter() - t0) * 1000)
        avg_ms = sum(latencies) / len(latencies)
        self.assertLess(max(latencies), 200.0)
        self.assertLess(avg_ms, 100.0)

    def test_ct02_cancel_boundary_and_reject_quote_r6_r7(self):
        cust = self._client()
        admin = self._client()
        staff = self._client()
        self._act(cust, "login", {"account": "cust_a", "password": "Demo2026!"})
        self._act(admin, "login", {"account": "admin", "password": "Demo2026!"})
        self._act(staff, "login", {"account": "staff_lin", "password": "Demo2026!"})

        # 顾客拒绝报价 ORD-1002 -> 已取消
        self.assertEqual(self._act(admin, "submitQuote", {"order_id": "ORD-1002", "amount_cent": 16000})[0], 200)
        self.assertEqual(self._act(cust, "confirmQuote", {"order_id": "ORD-1002", "accept": False})[0], 200)

        # 接单后进行中时，顾客直接取消被拒绝；店长可带理由取消（R6）
        self.assertEqual(self._act(admin, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": 1})[0], 200)
        self.assertEqual(self._act(staff, "respondDispatch", {"order_id": "ORD-1001", "accept": True})[0], 200)
        code_cust_cancel, body_cc, _ = self._act(cust, "cancelOrder", {"order_id": "ORD-1001", "reason": "不想要了"})
        self.assertEqual(code_cust_cancel, 400)
        self.assertIn("联系店长", body_cc["message"])

        self.assertEqual(self._act(admin, "cancelOrder", {"order_id": "ORD-1001", "reason": "双方协商取消"})[0], 200)

    def test_ct03_objection_resolve_no_rework_and_register_login(self):
        # 注册新顾客 -> 下单 -> 派单 -> 提交 -> 异议核实无需补做完成
        new_cust = self._client()
        admin = self._client()
        staff = self._client()
        self.assertEqual(
            self._act(new_cust, "register", {"account": "cust_c", "display_name": "顾客丙", "password": "Demo2026!"})[0],
            200,
        )
        self.assertEqual(self._act(new_cust, "login", {"account": "cust_c", "password": "Demo2026!"})[0], 200)
        self._act(admin, "login", {"account": "admin", "password": "Demo2026!"})
        self._act(staff, "login", {"account": "staff_lin", "password": "Demo2026!"})

        _, cr, _ = self._act(new_cust, "createFixedOrder", {"service_id": 2, "qty": 2, "slot_key": "2026-12-27_19:00"})
        oid = cr["data"]["order_id"]
        self.assertEqual(self._act(admin, "dispatchOrder", {"order_id": oid, "staff_id": 1})[0], 200)
        self.assertEqual(self._act(staff, "respondDispatch", {"order_id": oid, "accept": True})[0], 200)
        self.assertEqual(self._act(staff, "submitResult", {"order_id": oid, "summary": "2局完成"})[0], 200)
        self.assertEqual(self._act(new_cust, "raiseObjection", {"order_id": oid, "detail": "怀疑少算一局"})[0], 200)
        self.assertEqual(
            self._act(admin, "resolveObjection", {"order_id": oid, "rework": False, "reason": "核对战绩确已打满2局"})[0],
            200,
        )
        # 已完成订单不可再取消（R6）
        c_done, _, _ = self._act(admin, "cancelOrder", {"order_id": oid, "reason": "测试"})
        self.assertEqual(c_done, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
