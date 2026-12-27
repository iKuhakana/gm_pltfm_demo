"""单元测试：覆盖 M01—M05 核心领域规则、状态守卫与边界约束。"""
from pathlib import Path
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from domain import BizError, UseCaseCoord  # noqa: E402
from store import SQLiteStore  # noqa: E402


class UnitDomainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_unit.sqlite3"
        self.store = SQLiteStore(self.db_path)
        self.coord = UseCaseCoord(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def _uid(self, account: str) -> int:
        with self.store.transaction(write=False) as conn:
            return conn.execute("SELECT user_id FROM users WHERE account=?", (account,)).fetchone()["user_id"]

    def _pid(self, account: str) -> int:
        with self.store.transaction(write=False) as conn:
            return conn.execute(
                "SELECT sp.profile_id FROM staff_profiles sp JOIN users u ON sp.user_id=u.user_id WHERE u.account=?",
                (account,),
            ).fetchone()["profile_id"]

    def test_u01_auth_and_role_isolation(self):
        # M01 / N02: 正确登录与错误口令拦截
        _, extra = self.coord.execute_action(None, "login", {"account": "cust_a", "password": "Demo2026!"})
        self.assertIsNotNone(extra["loginUserId"])
        with self.assertRaises(BizError) as ctx:
            self.coord.execute_action(None, "login", {"account": "cust_a", "password": "wrong"})
        self.assertEqual(ctx.exception.code, "UNAUTHORIZED")

        # 顾客调用店长派单接口被拦截
        cust_a = self._uid("cust_a")
        with self.assertRaises(BizError) as ctx2:
            self.coord.execute_action(cust_a, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": 1})
        self.assertEqual(ctx2.exception.code, "FORBIDDEN")

    def test_u02_catalog_snapshot_isolation_r2(self):
        # M02 / R2: 服务调价不影响已下单订单的快照单价与确认总额
        admin = self._uid("admin")
        cust_a = self._uid("cust_a")
        before_state = self.coord.get_state(cust_a)
        ord1 = [o for o in before_state["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord1["confirmed_amount_cent"], 7800)

        self.coord.execute_action(
            admin,
            "saveService",
            {
                "service_id": 1,
                "game_name": "三角洲行动",
                "service_name": "烽火地带双排护航按时陪玩",
                "service_type": "按时陪玩",
                "billing_unit": "小时",
                "unit_price_cent": 5000,
                "is_on_sale": 1,
            },
        )
        after_state = self.coord.get_state(cust_a)
        ord1_after = [o for o in after_state["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord1_after["unit_price_cent_snap"], 3900)
        self.assertEqual(ord1_after["confirmed_amount_cent"], 7800)

    def test_u03_custom_quote_and_no_slot_r1(self):
        # M02 / R1: 待报价或待顾客确认订单不可派单
        admin = self._uid("admin")
        lin_pid = self._pid("staff_lin")
        zhou_pid = self._pid("staff_zhou")
        with self.assertRaises(BizError) as ctx:
            self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1002", "staff_id": zhou_pid})
        self.assertEqual(ctx.exception.code, "INVALID_STATE")

        # 报价后待顾客确认时依然不可派单
        self.coord.execute_action(admin, "submitQuote", {"order_id": "ORD-1002", "amount_cent": 20000})
        with self.assertRaises(BizError) as ctx2:
            self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1002", "staff_id": lin_pid})
        self.assertEqual(ctx2.exception.code, "INVALID_STATE")

    def test_u04_scope_and_slot_conflict_r3(self):
        # M03 / R3: 范围外人员不可派单 + 同档期冲突拦截 + 拒单释放时段
        admin = self._uid("admin")
        cust_a = self._uid("cust_a")
        lin_pid = self._pid("staff_lin")
        zhou_pid = self._pid("staff_zhou")

        # 顾客确认 ORD-1002（三角洲行动目标代练），小林不含目标代练范围
        self.coord.execute_action(admin, "submitQuote", {"order_id": "ORD-1002", "amount_cent": 18800})
        self.coord.execute_action(cust_a, "confirmQuote", {"order_id": "ORD-1002", "accept": True})
        with self.assertRaises(BizError) as ctx:
            self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1002", "staff_id": lin_pid})
        self.assertEqual(ctx.exception.code, "CONFLICT")

        # 派 ORD-1001（2026-12-27_20:00）给小林后，再新建同时段单派给小林应冲突
        self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": lin_pid})
        _, res = self.coord.execute_action(
            cust_a, "createFixedOrder", {"service_id": 1, "qty": 1, "slot_key": "2026-12-27_20:00", "note": ""}
        )
        new_oid = res["order_id"]
        with self.assertRaises(BizError) as ctx2:
            self.coord.execute_action(admin, "dispatchOrder", {"order_id": new_oid, "staff_id": lin_pid})
        self.assertEqual(ctx2.exception.code, "CONFLICT")

        # 小林拒单 ORD-1001 后释放时段，新单可成功指派给小林，且 ORD-1001 可同号改派小周
        lin_uid = self._uid("staff_lin")
        self.coord.execute_action(lin_uid, "respondDispatch", {"order_id": "ORD-1001", "accept": False, "reason": "临时有事"})
        self.coord.execute_action(admin, "dispatchOrder", {"order_id": new_oid, "staff_id": lin_pid})
        self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": zhou_pid})

    def test_u05_fee_change_requires_both_confirm_r4(self):
        # M04 / R4: 仅顾客申请追加未获人员确认前，不改变 agreed_qty、confirmed_amount_cent 与 completed_qty
        admin = self._uid("admin")
        cust_a = self._uid("cust_a")
        lin_uid = self._uid("staff_lin")
        lin_pid = self._pid("staff_lin")

        self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": lin_pid})
        self.coord.execute_action(lin_uid, "respondDispatch", {"order_id": "ORD-1001", "accept": True})
        self.coord.execute_action(lin_uid, "recordProgress", {"order_id": "ORD-1001", "delta_qty": 1})

        _, fc_res = self.coord.execute_action(cust_a, "applyFeeChange", {"order_id": "ORD-1001", "add_qty": 1})
        ord_mid = [o for o in self.coord.get_state(cust_a)["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord_mid["agreed_qty"], 2)
        self.assertEqual(ord_mid["confirmed_amount_cent"], 7800)
        self.assertEqual(ord_mid["completed_qty"], 1)

        # 接单人员确认后三条件齐备生效，completed_qty 仍为 1
        self.coord.execute_action(lin_uid, "confirmFeeChange", {"change_id": fc_res["change_id"]})
        ord_done = [o for o in self.coord.get_state(cust_a)["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord_done["agreed_qty"], 3)
        self.assertEqual(ord_done["confirmed_amount_cent"], 11700)
        self.assertEqual(ord_done["completed_qty"], 1)

    def test_u06_submit_not_complete_and_single_review_m05(self):
        # M05: 接单人提交仅进入“待确认”，完成后仅允许单次评价
        admin = self._uid("admin")
        cust_a = self._uid("cust_a")
        lin_uid = self._uid("staff_lin")
        lin_pid = self._pid("staff_lin")

        self.coord.execute_action(admin, "dispatchOrder", {"order_id": "ORD-1001", "staff_id": lin_pid})
        self.coord.execute_action(lin_uid, "respondDispatch", {"order_id": "ORD-1001", "accept": True})
        self.coord.execute_action(lin_uid, "submitResult", {"order_id": "ORD-1001", "summary": "已完成两小时"})

        ord_pending = [o for o in self.coord.get_state(cust_a)["orders"] if o["order_id"] == "ORD-1001"][0]
        self.assertEqual(ord_pending["status"], "待确认")

        # 待确认状态不能评价
        with self.assertRaises(BizError):
            self.coord.execute_action(cust_a, "submitReview", {"order_id": "ORD-1001", "score": 5, "content": "好"})

        self.coord.execute_action(cust_a, "confirmComplete", {"order_id": "ORD-1001"})
        self.coord.execute_action(cust_a, "submitReview", {"order_id": "ORD-1001", "score": 5, "content": "配合默契"})

        # 重复评价被拒绝
        with self.assertRaises(BizError) as ctx:
            self.coord.execute_action(cust_a, "submitReview", {"order_id": "ORD-1001", "score": 4, "content": "再次评价"})
        self.assertEqual(ctx.exception.code, "CONFLICT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
