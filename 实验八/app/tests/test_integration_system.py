"""集成与确认测试：通过真实 HTTP/WSGI + SQLite 端口测试端到端业务闭环、越权隔离、持久化与响应耗时。"""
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

from server import WebBoundary  # noqa: E402


class HttpClient:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def get_state(self) -> tuple[int, dict, float]:
        t0 = time.perf_counter()
        req = Request(self.base_url + "/api/state", method="GET")
        with self.opener.open(req) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body, (time.perf_counter() - t0) * 1000

    def post_action(self, action: str, payload: dict | None = None) -> tuple[int, dict, float]:
        t0 = time.perf_counter()
        data = json.dumps({"action": action, "payload": payload or {}}, ensure_ascii=False).encode("utf-8")
        req = Request(
            self.base_url + "/api/action",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self.opener.open(req) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return resp.status, body, (time.perf_counter() - t0) * 1000
        except HTTPError as err:
            body = json.loads(err.read().decode("utf-8"))
            return err.code, body, (time.perf_counter() - t0) * 1000


class IntegrationAndSystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_integration.sqlite3"
        self._start_server()

    def tearDown(self):
        self._stop_server()
        self.tmp.cleanup()

    def _start_server(self):
        self.app = WebBoundary(self.db_path)
        self.httpd = make_server("127.0.0.1", 0, self.app)
        port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def _stop_server(self):
        if getattr(self, "httpd", None):
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(timeout=2)

    def test_it01_play_order_full_lifecycle_and_auth_isolation(self):
        cust_a = HttpClient(self.base_url)
        cust_b = HttpClient(self.base_url)
        staff_lin = HttpClient(self.base_url)
        staff_zhou = HttpClient(self.base_url)
        admin = HttpClient(self.base_url)

        # 游客不可查看订单且不可下单
        guest = HttpClient(self.base_url)
        code, st, _ = guest.get_state()
        self.assertEqual(code, 200)
        self.assertEqual(st["state"]["orders"], [])
        c, r, _ = guest.post_action("createFixedOrder", {"service_id": 1, "qty": 1, "slot_key": "2026-12-27_19:00"})
        self.assertEqual(c, 401)

        # 登录各角色
        for client, acc in [
            (cust_a, "cust_a"),
            (cust_b, "cust_b"),
            (staff_lin, "staff_lin"),
            (staff_zhou, "staff_zhou"),
            (admin, "admin"),
        ]:
            sc, resp, _ = client.post_action("login", {"account": acc, "password": "Demo2026!"})
            self.assertEqual(sc, 200, resp)

        # N02 越权隔离：顾客乙看不到顾客甲订单，且冒名确认返回 403
        _, sb, _ = cust_b.get_state()
        self.assertEqual(sb["state"]["orders"], [])
        sc_forbid, r_forbid, _ = cust_b.post_action("confirmComplete", {"order_id": "ORD-1001"})
        self.assertEqual(sc_forbid, 403)

        # 店长派小林 -> 小林拒单 -> 改派小周 -> 小周接单 -> 顾客追加 -> 小周确认 -> 提交结果 -> 异议退回 -> 补做再提交 -> 顾客确认与评价
        self.assertEqual(admin.post_action("dispatchOrder", {"order_id": "ORD-1001", "staff_id": 1})[0], 200)
        self.assertEqual(staff_lin.post_action("respondDispatch", {"order_id": "ORD-1001", "accept": False, "reason": "有事"})[0], 200)
        self.assertEqual(admin.post_action("dispatchOrder", {"order_id": "ORD-1001", "staff_id": 2})[0], 200)
        self.assertEqual(staff_zhou.post_action("respondDispatch", {"order_id": "ORD-1001", "accept": True})[0], 200)

        _, fc_resp, _ = cust_a.post_action("applyFeeChange", {"order_id": "ORD-1001", "add_qty": 1})
        cid = fc_resp["data"]["change_id"]
        self.assertEqual(staff_zhou.post_action("confirmFeeChange", {"change_id": cid})[0], 200)
        self.assertEqual(staff_zhou.post_action("submitResult", {"order_id": "ORD-1001", "summary": "3小时完成"})[0], 200)

        # 顾客提出异议 -> 店长退回补做 -> 小周再提交 -> 顾客确认并评价
        self.assertEqual(cust_a.post_action("raiseObjection", {"order_id": "ORD-1001", "detail": "最后一局未打完"})[0], 200)
        self.assertEqual(admin.post_action("resolveObjection", {"order_id": "ORD-1001", "rework": True, "reason": "安排补打一局"})[0], 200)
        self.assertEqual(staff_zhou.post_action("submitResult", {"order_id": "ORD-1001", "summary": "已补完一局"})[0], 200)
        self.assertEqual(cust_a.post_action("confirmComplete", {"order_id": "ORD-1001"})[0], 200)
        self.assertEqual(cust_a.post_action("submitReview", {"order_id": "ORD-1001", "score": 5, "content": "处理及时"})[0], 200)

        # 校验最终轮次、金额和状态
        _, sa, elapsed_ms = cust_a.get_state()
        ord1 = [o for o in sa["state"]["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord1["status"], "已完成")
        self.assertEqual(ord1["confirmed_amount_cent"], 11700)
        self.assertEqual(len(ord1["assignments"]), 2)
        self.assertEqual(ord1["assignments"][0]["status"], "已拒绝")
        self.assertEqual(ord1["assignments"][1]["status"], "已结束")
        self.assertLess(elapsed_ms, 500.0)

    def test_it02_boost_handover_and_restart_persistence_n03_r5(self):
        cust_a = HttpClient(self.base_url)
        staff_zhou = HttpClient(self.base_url)
        admin = HttpClient(self.base_url)
        for c, acc in [(cust_a, "cust_a"), (staff_zhou, "staff_zhou"), (admin, "admin")]:
            c.post_action("login", {"account": acc, "password": "Demo2026!"})

        # 定制代练提交 -> 报价 -> 接受 -> 派小周 -> 完成第1项 -> 店长换人交接退回待派单
        _, cr, _ = cust_a.post_action(
            "submitCustomReq",
            {
                "service_id": 3,
                "target_desc": "黑鹰冲三角洲巅峰",
                "deadline_at": "2026-12-31T22:00",
                "tasks": ["完成前置3x3保险箱任务", "黑鹰晋级三角洲巅峰"],
            },
        )
        oid = cr["data"]["order_id"]
        self.assertEqual(admin.post_action("submitQuote", {"order_id": oid, "amount_cent": 24000})[0], 200)
        self.assertEqual(cust_a.post_action("confirmQuote", {"order_id": oid, "accept": True})[0], 200)
        self.assertEqual(admin.post_action("dispatchOrder", {"order_id": oid, "staff_id": 2})[0], 200)
        self.assertEqual(staff_zhou.post_action("respondDispatch", {"order_id": oid, "accept": True})[0], 200)

        _, sz_state, _ = staff_zhou.get_state()
        target_ord = [o for o in sz_state["state"]["orders"] if o["order_id"] == oid][0]
        first_task_id = target_ord["task_items"][0]["task_id"]
        self.assertEqual(staff_zhou.post_action("toggleTask", {"order_id": oid, "task_id": first_task_id, "is_done": 1})[0], 200)
        self.assertEqual(admin.post_action("handoverBoost", {"order_id": oid, "to_staff_id": None, "note": "保留第1项进度交接"})[0], 200)

        # N03 重启恢复验证：关闭并重启 HTTP 服务后重新登录查询，已完成任务项与整单报价金额完整留存
        self._stop_server()
        self._start_server()
        cust_a_new = HttpClient(self.base_url)
        cust_a_new.post_action("login", {"account": "cust_a", "password": "Demo2026!"})
        _, st_after, _ = cust_a_new.get_state()
        persisted = [o for o in st_after["state"]["orders"] if o["order_id"] == oid][0]
        self.assertEqual(persisted["status"], "待派单")
        self.assertEqual(persisted["confirmed_amount_cent"], 24000)
        self.assertEqual(persisted["task_items"][0]["is_done"], 1)
        self.assertEqual(persisted["task_items"][1]["is_done"], 0)
        self.assertEqual(len(persisted["handovers"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
