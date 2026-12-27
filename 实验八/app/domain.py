"""领域业务层（M01—M05）与应用用例协调器（UseCaseCoord）。"""
import sqlite3
from typing import Any

from store import SQLiteStore, now_iso, verify_password, hash_password


class BizError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def require(cond: bool, code: str, msg: str) -> None:
    if not cond:
        raise BizError(code, msg)


def clean_str(val: Any, field_name: str, allow_empty: bool = False) -> str:
    require(isinstance(val, str), "VALIDATION_ERROR", f"{field_name}格式不正确。")
    text = val.strip()
    if not allow_empty:
        require(bool(text), "VALIDATION_ERROR", f"{field_name}不能为空。")
    return text


def pos_int(val: Any, field_name: str) -> int:
    require(isinstance(val, int) and not isinstance(val, bool) and val > 0, "VALIDATION_ERROR", f"{field_name}必须为正整数。")
    return val


def non_neg_int(val: Any, field_name: str) -> int:
    require(isinstance(val, int) and not isinstance(val, bool) and val >= 0, "VALIDATION_ERROR", f"{field_name}必须为非负整数。")
    return val


class AccountService:
    """M01 账户与人员模块。"""

    @staticmethod
    def authenticate(conn: sqlite3.Connection, account: str, password: str) -> dict:
        acc = clean_str(account, "登录账号")
        require(isinstance(password, str) and len(password) > 0, "VALIDATION_ERROR", "登录密码不能为空。")
        row = conn.execute(
            "SELECT user_id, account, display_name, password_hash, role FROM users WHERE account = ?",
            (acc,),
        ).fetchone()
        require(row is not None and verify_password(password, row["password_hash"]), "UNAUTHORIZED", "账号或密码错误。")
        return AccountService.load_user_context(conn, row["user_id"])

    @staticmethod
    def load_user_context(conn: sqlite3.Connection, user_id: int) -> dict | None:
        row = conn.execute(
            "SELECT user_id, account, display_name, role FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return None
        user = dict(row)
        if user["role"] == "STAFF":
            prof = conn.execute(
                "SELECT profile_id, bio, active_status FROM staff_profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            user["profile_id"] = prof["profile_id"] if prof else None
        else:
            user["profile_id"] = None
        return user

    @staticmethod
    def require_role(user: dict | None, roles: tuple[str, ...]) -> dict:
        require(user is not None, "UNAUTHORIZED", "请先登录后再执行该操作。")
        require(user["role"] in roles, "FORBIDDEN", "当前身份无权执行该操作。")
        return user

    @staticmethod
    def check_staff_scope_and_slot(
        conn: sqlite3.Connection, staff_id: int, game_name: str, service_type: str, slot_key: str
    ) -> None:
        prof = conn.execute(
            "SELECT profile_id, active_status FROM staff_profiles WHERE profile_id = ?",
            (staff_id,),
        ).fetchone()
        require(prof is not None, "VALIDATION_ERROR", "指定的接单人员不存在。")
        require(prof["active_status"] == "可接单", "CONFLICT", "该接单人员当前处于暂停接单状态。")

        scope = conn.execute(
            """SELECT scope_id, available_slots FROM accept_scopes
               WHERE staff_id = ? AND game_name = ? AND service_type = ?""",
            (staff_id, game_name, service_type),
        ).fetchone()
        require(scope is not None, "CONFLICT", f"该接单人员可接范围不包含「{game_name} - {service_type}」。")

        if slot_key:
            slots = [s.strip() for s in scope["available_slots"].split(",") if s.strip()]
            require(slot_key in slots, "CONFLICT", f"接单人员在时段 {slot_key} 未开放接单。")
            busy = conn.execute(
                """SELECT assignment_id, order_id FROM assignments
                   WHERE staff_id = ? AND slot_key = ? AND status IN ('待答复', '已接受')""",
                (staff_id, slot_key),
            ).fetchone()
            if busy is not None:
                raise BizError("CONFLICT", f"档期冲突：该人员在时段 {slot_key} 已有未结束订单（{busy['order_id']}）。")


class CatalogService:
    """M02 服务目录与报价模块。"""

    @staticmethod
    def get_on_sale_service(conn: sqlite3.Connection, service_id: int) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM services WHERE service_id = ?",
            (service_id,),
        ).fetchone()
        require(row is not None, "VALIDATION_ERROR", "所选服务项目不存在。")
        require(row["is_on_sale"] == 1, "CONFLICT", "该服务项目已下架，暂不可下单。")
        return row

    @staticmethod
    def save_service_item(conn: sqlite3.Connection, payload: dict) -> dict:
        service_id = payload.get("service_id")
        game_name = clean_str(payload.get("game_name"), "游戏名称")
        service_name = clean_str(payload.get("service_name"), "服务名称")
        service_type = clean_str(payload.get("service_type"), "服务类型")
        require(service_type in ("按时陪玩", "按局陪玩", "目标代练"), "VALIDATION_ERROR", "服务类型无效。")
        billing_unit = clean_str(payload.get("billing_unit"), "计费单位")
        require(billing_unit in ("小时", "局", "整单"), "VALIDATION_ERROR", "计费单位无效。")
        unit_price_cent = non_neg_int(payload.get("unit_price_cent"), "单价(分)")
        is_on_sale = 1 if payload.get("is_on_sale", 1) in (1, True, "1") else 0

        if service_type != "目标代练":
            require(unit_price_cent > 0, "VALIDATION_ERROR", "固定陪玩单价必须大于 0 分。")

        if service_id:
            sid = pos_int(service_id, "服务编号")
            existing = conn.execute("SELECT service_id FROM services WHERE service_id = ?", (sid,)).fetchone()
            require(existing is not None, "VALIDATION_ERROR", "待修改服务项目不存在。")
            conn.execute(
                """UPDATE services SET game_name=?, service_name=?, service_type=?,
                   billing_unit=?, unit_price_cent=?, is_on_sale=? WHERE service_id=?""",
                (game_name, service_name, service_type, billing_unit, unit_price_cent, is_on_sale, sid),
            )
            return dict(conn.execute("SELECT * FROM services WHERE service_id = ?", (sid,)).fetchone())
        cur = conn.execute(
            """INSERT INTO services(game_name, service_name, service_type, billing_unit, unit_price_cent, is_on_sale)
               VALUES(?,?,?,?,?,?)""",
            (game_name, service_name, service_type, billing_unit, unit_price_cent, is_on_sale),
        )
        return dict(conn.execute("SELECT * FROM services WHERE service_id = ?", (cur.lastrowid,)).fetchone())


class OrderService:
    """M03 下单与派单模块。"""

    @staticmethod
    def generate_order_no(conn: sqlite3.Connection) -> str:
        rows = conn.execute("SELECT order_id FROM orders WHERE order_id LIKE 'ORD-%'").fetchall()
        max_num = 1000
        for r in rows:
            try:
                num = int(r["order_id"].split("-", 1)[1])
                if num > max_num:
                    max_num = num
            except (IndexError, ValueError):
                continue
        return f"ORD-{max_num + 1}"

    @staticmethod
    def get_order(conn: sqlite3.Connection, order_id: str) -> sqlite3.Row:
        oid = clean_str(order_id, "订单编号")
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        require(row is not None, "NOT_FOUND", f"订单 {oid} 不存在。")
        return row

    @staticmethod
    def get_active_assignment(conn: sqlite3.Connection, order_id: str, status: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM assignments WHERE order_id = ? AND status = ? ORDER BY round_no DESC LIMIT 1",
            (order_id, status),
        ).fetchone()

    @staticmethod
    def create_fixed_order(conn: sqlite3.Connection, user: dict, payload: dict) -> str:
        service_id = pos_int(payload.get("service_id"), "服务编号")
        qty = pos_int(payload.get("qty"), "约定数量")
        slot_key = clean_str(payload.get("slot_key"), "预约时段")
        note = clean_str(payload.get("note", ""), "订单备注", allow_empty=True)

        svc = CatalogService.get_on_sale_service(conn, service_id)
        require(svc["service_type"] in ("按时陪玩", "按局陪玩"), "VALIDATION_ERROR", "定制代练请走询价下单入口。")

        amount_cent = svc["unit_price_cent"] * qty
        oid = OrderService.generate_order_no(conn)
        conn.execute(
            """INSERT INTO orders(
                order_id, customer_id, service_id, order_type, status,
                service_name_snap, unit_price_cent_snap, confirmed_amount_cent,
                agreed_qty, completed_qty, slot_key, target_desc, deadline_at, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                oid, user["user_id"], svc["service_id"], "PLAY", "待派单",
                svc["service_name"], svc["unit_price_cent"], amount_cent,
                qty, 0, slot_key, note, "", now_iso(),
            ),
        )
        return oid

    @staticmethod
    def submit_custom_req(conn: sqlite3.Connection, user: dict, payload: dict) -> str:
        service_id = pos_int(payload.get("service_id"), "服务编号")
        target_desc = clean_str(payload.get("target_desc"), "代练目标")
        deadline_at = clean_str(payload.get("deadline_at"), "期望截止时间")
        tasks = payload.get("tasks") or []

        svc = CatalogService.get_on_sale_service(conn, service_id)
        require(svc["service_type"] == "目标代练", "VALIDATION_ERROR", "固定陪玩服务无需提交定制报价申请。")

        oid = OrderService.generate_order_no(conn)
        conn.execute(
            """INSERT INTO orders(
                order_id, customer_id, service_id, order_type, status,
                service_name_snap, unit_price_cent_snap, confirmed_amount_cent,
                agreed_qty, completed_qty, slot_key, target_desc, deadline_at, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                oid, user["user_id"], svc["service_id"], "BOOST", "待报价",
                svc["service_name"], 0, 0, 1, 0, "", target_desc, deadline_at, now_iso(),
            ),
        )
        if not tasks:
            tasks = [f"完成目标：{target_desc}"]
        for t in tasks:
            title = clean_str(str(t), "任务项名称")
            conn.execute("INSERT INTO task_items(order_id, title, is_done, done_at) VALUES(?,?,0,'')", (oid, title))
        return oid

    @staticmethod
    def submit_quote(conn: sqlite3.Connection, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        amount_cent = pos_int(payload.get("amount_cent"), "整单报价(分)")
        order = OrderService.get_order(conn, oid)
        require(order["order_type"] == "BOOST", "INVALID_STATE", "仅定制代练订单支持整单报价。")
        require(order["status"] == "待报价", "INVALID_STATE", f"当前订单状态为「{order['status']}」，不可报价。")
        conn.execute(
            "UPDATE orders SET status='待顾客确认', unit_price_cent_snap=?, confirmed_amount_cent=? WHERE order_id=?",
            (amount_cent, amount_cent, oid),
        )

    @staticmethod
    def confirm_quote(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        accept = bool(payload.get("accept", True))
        order = OrderService.get_order(conn, oid)
        require(order["customer_id"] == user["user_id"], "FORBIDDEN", "无权操作他人订单。")
        require(order["status"] == "待顾客确认", "INVALID_STATE", f"当前状态为「{order['status']}」，不可确认报价。")
        new_status = "待派单" if accept else "已取消"
        reason = "" if accept else "顾客拒绝整单报价"
        conn.execute("UPDATE orders SET status=?, cancel_reason=? WHERE order_id=?", (new_status, reason, oid))

    @staticmethod
    def dispatch_order(conn: sqlite3.Connection, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        staff_id = pos_int(payload.get("staff_id"), "接单人员编号")
        slot_key = clean_str(payload.get("slot_key", ""), "派单时段", allow_empty=True)

        order = OrderService.get_order(conn, oid)
        require(order["status"] == "待派单", "INVALID_STATE", f"当前状态为「{order['status']}」，仅待派单订单可指派。")
        svc = conn.execute("SELECT game_name, service_type FROM services WHERE service_id=?", (order["service_id"],)).fetchone()
        effective_slot = order["slot_key"] or slot_key

        AccountService.check_staff_scope_and_slot(conn, staff_id, svc["game_name"], svc["service_type"], effective_slot)
        active = OrderService.get_active_assignment(conn, oid, "已接受")
        require(active is None, "CONFLICT", "该订单已存在接受中的接单人员，不可重复派单。")
        pending = OrderService.get_active_assignment(conn, oid, "待答复")
        require(pending is None, "CONFLICT", "该订单已有待答复指派轮次。")

        row = conn.execute("SELECT COALESCE(MAX(round_no), 0) AS m FROM assignments WHERE order_id=?", (oid,)).fetchone()
        next_round = row["m"] + 1
        conn.execute(
            """INSERT INTO assignments(order_id, staff_id, round_no, status, slot_key, reply_note, replied_at)
               VALUES(?,?,?,?,?,?,?)""",
            (oid, staff_id, next_round, "待答复", effective_slot, "", ""),
        )
        conn.execute("UPDATE orders SET status='待接单', slot_key=? WHERE order_id=?", (effective_slot, oid))

    @staticmethod
    def respond_dispatch(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        accept = bool(payload.get("accept"))
        reason = clean_str(payload.get("reason", ""), "答复说明", allow_empty=accept)

        order = OrderService.get_order(conn, oid)
        require(order["status"] == "待接单", "INVALID_STATE", f"当前订单状态为「{order['status']}」，不可接拒单。")
        pending = OrderService.get_active_assignment(conn, oid, "待答复")
        require(pending is not None and pending["staff_id"] == user["profile_id"], "FORBIDDEN", "当前订单未指派给您。")

        if accept:
            conn.execute(
                "UPDATE assignments SET status='已接受', replied_at=? WHERE assignment_id=?",
                (now_iso(), pending["assignment_id"]),
            )
            conn.execute("UPDATE orders SET status='进行中' WHERE order_id=?", (oid,))
        else:
            conn.execute(
                "UPDATE assignments SET status='已拒绝', slot_key='', reply_note=?, replied_at=? WHERE assignment_id=?",
                (reason, now_iso(), pending["assignment_id"]),
            )
            conn.execute("UPDATE orders SET status='待派单' WHERE order_id=?", (oid,))

    @staticmethod
    def cancel_order(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        reason = clean_str(payload.get("reason", "主动取消"), "取消原因")
        order = OrderService.get_order(conn, oid)
        require(order["status"] != "已完成", "INVALID_STATE", "已完成订单不可取消。")
        require(order["status"] != "已取消", "INVALID_STATE", "订单已取消，无需重复操作。")

        if user["role"] == "CUSTOMER":
            require(order["customer_id"] == user["user_id"], "FORBIDDEN", "无权取消他人订单。")
            require(
                order["status"] in ("待报价", "待顾客确认", "待派单", "待接单"),
                "INVALID_STATE",
                "服务已开始或进入确认环节，顾客不能直接取消，请联系店长处理。",
            )
        elif user["role"] == "ADMIN":
            require(
                order["status"] in ("待报价", "待顾客确认", "待派单", "待接单", "进行中"),
                "INVALID_STATE",
                f"当前状态「{order['status']}」不允许直接取消。",
            )
        else:
            raise BizError("FORBIDDEN", "接单人员无权取消订单。")

        conn.execute(
            "UPDATE assignments SET status='已撤回', slot_key='', reply_note=?, replied_at=? WHERE order_id=? AND status IN ('待答复','已接受')",
            (reason, now_iso(), oid),
        )
        conn.execute("UPDATE orders SET status='已取消', cancel_reason=? WHERE order_id=?", (reason, oid))


class FulfillmentService:
    """M04 服务进度与变更模块。"""

    @staticmethod
    def _require_assigned_in_progress(conn: sqlite3.Connection, order_id: str, user: dict) -> sqlite3.Row:
        order = OrderService.get_order(conn, order_id)
        require(order["status"] == "进行中", "INVALID_STATE", f"当前订单状态为「{order['status']}」，仅进行中订单可操作。")
        active = OrderService.get_active_assignment(conn, order_id, "已接受")
        require(active is not None and active["staff_id"] == user["profile_id"], "FORBIDDEN", "仅当前已接受该订单的接单人员可执行此操作。")
        return order

    @staticmethod
    def record_play_progress(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        delta = pos_int(payload.get("delta_qty"), "本次有效完成数量")
        order = FulfillmentService._require_assigned_in_progress(conn, oid, user)
        require(order["order_type"] == "PLAY", "INVALID_STATE", "仅陪玩订单可按局/小时登记有效数量。")
        new_completed = order["completed_qty"] + delta
        require(new_completed <= order["agreed_qty"], "VALIDATION_ERROR", "有效完成数量不能超过当前约定总量。")
        conn.execute("UPDATE orders SET completed_qty=? WHERE order_id=?", (new_completed, oid))

    @staticmethod
    def toggle_task_item(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        task_id = pos_int(payload.get("task_id"), "任务项编号")
        done = 1 if payload.get("is_done", True) in (1, True, "1") else 0
        order = FulfillmentService._require_assigned_in_progress(conn, oid, user)
        require(order["order_type"] == "BOOST", "INVALID_STATE", "仅代练订单支持任务项进度更新。")
        task = conn.execute("SELECT task_id FROM task_items WHERE task_id=? AND order_id=?", (task_id, oid)).fetchone()
        require(task is not None, "NOT_FOUND", "指定代练任务项不存在。")
        conn.execute(
            "UPDATE task_items SET is_done=?, done_at=? WHERE task_id=?",
            (done, now_iso() if done else "", task_id),
        )

    @staticmethod
    def apply_fee_change(conn: sqlite3.Connection, user: dict, payload: dict) -> int:
        oid = clean_str(payload.get("order_id"), "订单编号")
        add_qty = pos_int(payload.get("add_qty"), "追加数量")
        order = OrderService.get_order(conn, oid)
        require(order["customer_id"] == user["user_id"], "FORBIDDEN", "仅下单顾客本人可申请陪玩追加。")
        require(order["order_type"] == "PLAY", "INVALID_STATE", "代练订单按整单报价，不支持按量追加。")
        require(order["status"] == "进行中", "INVALID_STATE", "仅进行中的陪玩订单支持申请追加。")

        add_amount = add_qty * order["unit_price_cent_snap"]
        cur = conn.execute(
            """INSERT INTO fee_changes(order_id, add_qty, add_amount_cent, staff_confirmed_at, customer_confirmed_at, is_effective)
               VALUES(?,?,?,NULL,?,0)""",
            (oid, add_qty, add_amount, now_iso()),
        )
        return cur.lastrowid

    @staticmethod
    def confirm_fee_change(conn: sqlite3.Connection, user: dict, payload: dict) -> bool:
        change_id = pos_int(payload.get("change_id"), "追加记录编号")
        fc = conn.execute("SELECT * FROM fee_changes WHERE change_id=?", (change_id,)).fetchone()
        require(fc is not None, "NOT_FOUND", "追加变更记录不存在。")
        require(fc["is_effective"] == 0, "INVALID_STATE", "该追加记录已生效，无需重复确认。")

        order = OrderService.get_order(conn, fc["order_id"])
        require(order["status"] == "进行中", "INVALID_STATE", "订单当前非进行中，不可确认追加。")

        if user["role"] == "STAFF":
            active = OrderService.get_active_assignment(conn, order["order_id"], "已接受")
            require(active is not None and active["staff_id"] == user["profile_id"], "FORBIDDEN", "非当前接单人员不可确认追加。")
            # 校验人员可接状态与追加继续接单资格
            prof = conn.execute("SELECT active_status FROM staff_profiles WHERE profile_id=?", (user["profile_id"],)).fetchone()
            require(prof is not None and prof["active_status"] == "可接单", "CONFLICT", "人员当前已暂停接单，档期不允许追加。")
            conn.execute("UPDATE fee_changes SET staff_confirmed_at=? WHERE change_id=?", (now_iso(), change_id))
        elif user["role"] == "CUSTOMER":
            require(order["customer_id"] == user["user_id"], "FORBIDDEN", "无权确认他人订单的追加变更。")
            conn.execute("UPDATE fee_changes SET customer_confirmed_at=? WHERE change_id=?", (now_iso(), change_id))
        else:
            raise BizError("FORBIDDEN", "店方管理员不能代替顾客或接单人员确认追加。")

        refreshed = conn.execute("SELECT * FROM fee_changes WHERE change_id=?", (change_id,)).fetchone()
        if refreshed["staff_confirmed_at"] and refreshed["customer_confirmed_at"]:
            conn.execute("UPDATE fee_changes SET is_effective=1 WHERE change_id=?", (change_id,))
            conn.execute(
                "UPDATE orders SET agreed_qty = agreed_qty + ?, confirmed_amount_cent = confirmed_amount_cent + ? WHERE order_id=?",
                (refreshed["add_qty"], refreshed["add_amount_cent"], order["order_id"]),
            )
            return True
        return False

    @staticmethod
    def handover_boost(conn: sqlite3.Connection, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        note = clean_str(payload.get("note"), "交接说明")
        to_staff_id = payload.get("to_staff_id")
        order = OrderService.get_order(conn, oid)
        require(order["order_type"] == "BOOST", "INVALID_STATE", "仅代练订单支持中途换人交接。")
        require(order["status"] == "进行中", "INVALID_STATE", "仅进行中订单可执行换人交接。")

        active = OrderService.get_active_assignment(conn, oid, "已接受")
        require(active is not None, "INVALID_STATE", "未找到当前正在执行的指派记录。")

        new_pid = None
        if to_staff_id is not None and to_staff_id != "":
            new_pid = pos_int(int(to_staff_id), "接替人员编号")
            require(new_pid != active["staff_id"], "VALIDATION_ERROR", "接替人员不能与原接单人员相同。")
            svc = conn.execute("SELECT game_name, service_type FROM services WHERE service_id=?", (order["service_id"],)).fetchone()
            AccountService.check_staff_scope_and_slot(conn, new_pid, svc["game_name"], svc["service_type"], order["slot_key"])

        conn.execute(
            "UPDATE assignments SET status='已交接', slot_key='', reply_note=?, replied_at=? WHERE assignment_id=?",
            (note, now_iso(), active["assignment_id"]),
        )
        conn.execute(
            "INSERT INTO handovers(order_id, from_staff_id, to_staff_id, note, created_at) VALUES(?,?,?,?,?)",
            (oid, active["staff_id"], new_pid, note, now_iso()),
        )
        if new_pid is not None:
            row = conn.execute("SELECT COALESCE(MAX(round_no), 0) AS m FROM assignments WHERE order_id=?", (oid,)).fetchone()
            conn.execute(
                """INSERT INTO assignments(order_id, staff_id, round_no, status, slot_key, reply_note, replied_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (oid, new_pid, row["m"] + 1, "待答复", order["slot_key"], "", ""),
            )
            conn.execute("UPDATE orders SET status='待接单' WHERE order_id=?", (oid,))
        else:
            conn.execute("UPDATE orders SET status='待派单' WHERE order_id=?", (oid,))

    @staticmethod
    def submit_result(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        summary = clean_str(payload.get("summary", "服务已完成，请顾客核对确认。"), "结果说明")
        FulfillmentService._require_assigned_in_progress(conn, oid, user)
        conn.execute("UPDATE orders SET status='待确认', result_summary=? WHERE order_id=?", (summary, oid))


class AftersaleService:
    """M05 结单与售后模块。"""

    @staticmethod
    def confirm_complete(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        order = OrderService.get_order(conn, oid)
        require(order["customer_id"] == user["user_id"], "FORBIDDEN", "仅下单顾客本人可确认完成。")
        require(order["status"] == "待确认", "INVALID_STATE", f"当前状态为「{order['status']}」，不可直接确认完成。")

        conn.execute(
            "UPDATE assignments SET status='已结束', slot_key='' WHERE order_id=? AND status='已接受'",
            (oid,),
        )
        conn.execute("UPDATE orders SET status='已完成' WHERE order_id=?", (oid,))

    @staticmethod
    def raise_objection(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        detail = clean_str(payload.get("detail"), "异议差异说明")
        order = OrderService.get_order(conn, oid)
        require(order["customer_id"] == user["user_id"], "FORBIDDEN", "仅下单顾客本人可提出异议。")
        require(order["status"] == "待确认", "INVALID_STATE", "仅待确认状态的订单可提出结果异议。")

        conn.execute(
            "INSERT INTO objections(order_id, status, detail, reason, admin_id, created_at) VALUES(?,?,?,?,NULL,?)",
            (oid, "待核实", detail, "", now_iso()),
        )
        conn.execute("UPDATE orders SET status='异议处理中' WHERE order_id=?", (oid,))

    @staticmethod
    def resolve_objection(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        rework = bool(payload.get("rework"))
        reason = clean_str(payload.get("reason"), "处理理由")
        order = OrderService.get_order(conn, oid)
        require(order["status"] == "异议处理中", "INVALID_STATE", "订单当前未处于异议处理中。")

        obj = conn.execute(
            "SELECT * FROM objections WHERE order_id=? AND status IN ('待核实','核实中') ORDER BY objection_id DESC LIMIT 1",
            (oid,),
        ).fetchone()
        require(obj is not None, "NOT_FOUND", "未找到待处理的异议记录。")

        if rework:
            conn.execute(
                "UPDATE objections SET status='待补做', reason=?, admin_id=? WHERE objection_id=?",
                (reason, user["user_id"], obj["objection_id"]),
            )
            conn.execute("UPDATE orders SET status='进行中' WHERE order_id=?", (oid,))
        else:
            conn.execute(
                "UPDATE objections SET status='已解决', reason=?, admin_id=? WHERE objection_id=?",
                (reason, user["user_id"], obj["objection_id"]),
            )
            conn.execute(
                "UPDATE assignments SET status='已结束', slot_key='' WHERE order_id=? AND status='已接受'",
                (oid,),
            )
            conn.execute("UPDATE orders SET status='已完成' WHERE order_id=?", (oid,))

    @staticmethod
    def submit_review(conn: sqlite3.Connection, user: dict, payload: dict) -> None:
        oid = clean_str(payload.get("order_id"), "订单编号")
        score = pos_int(payload.get("score"), "评分")
        require(1 <= score <= 5, "VALIDATION_ERROR", "评分必须为 1 至 5 分。")
        content = clean_str(payload.get("content"), "评价内容")

        order = OrderService.get_order(conn, oid)
        require(order["customer_id"] == user["user_id"], "FORBIDDEN", "仅下单顾客本人可提交评价。")
        require(order["status"] == "已完成", "INVALID_STATE", "仅已完成状态的订单允许评价。")
        exists = conn.execute("SELECT review_id FROM reviews WHERE order_id=?", (oid,)).fetchone()
        require(exists is None, "CONFLICT", "该订单已评价过，每笔订单仅允许评价一次。")

        conn.execute(
            "INSERT INTO reviews(order_id, customer_id, score, content, created_at) VALUES(?,?,?,?,?)",
            (oid, user["user_id"], score, content, now_iso()),
        )


class UseCaseCoord:
    """应用用例协调器：唯一事务边界与跨模块编排入口。"""

    def __init__(self, store: SQLiteStore):
        self.store = store

    def get_state(self, user_id: int | None) -> dict:
        with self.store.transaction(write=False) as conn:
            user = AccountService.load_user_context(conn, user_id) if user_id else None
            services = [dict(r) for r in conn.execute("SELECT * FROM services ORDER BY service_id").fetchall()]
            if not user or user["role"] != "ADMIN":
                visible_services = [s for s in services if s["is_on_sale"] == 1]
            else:
                visible_services = services

            staff_list = []
            if user and user["role"] == "ADMIN":
                srows = conn.execute(
                    """SELECT sp.profile_id, sp.bio, sp.active_status, u.display_name, u.account
                       FROM staff_profiles sp JOIN users u ON sp.user_id = u.user_id
                       ORDER BY sp.profile_id"""
                ).fetchall()
                for sr in srows:
                    item = dict(sr)
                    scopes = conn.execute(
                        "SELECT game_name, service_type, available_slots FROM accept_scopes WHERE staff_id=?",
                        (sr["profile_id"],),
                    ).fetchall()
                    item["scopes"] = [dict(sc) for sc in scopes]
                    staff_list.append(item)

            orders = self._query_visible_orders(conn, user)
            return {
                "currentUser": user,
                "services": visible_services,
                "staffList": staff_list,
                "orders": orders,
            }

    def _query_visible_orders(self, conn: sqlite3.Connection, user: dict | None) -> list[dict]:
        if not user:
            return []
        if user["role"] == "CUSTOMER":
            rows = conn.execute(
                """SELECT o.*, s.game_name, s.service_type, s.billing_unit, u.display_name AS customer_name
                   FROM orders o
                   JOIN services s ON o.service_id = s.service_id
                   JOIN users u ON o.customer_id = u.user_id
                   WHERE o.customer_id = ?
                   ORDER BY o.created_at DESC, o.order_id DESC""",
                (user["user_id"],),
            ).fetchall()
        elif user["role"] == "STAFF":
            rows = conn.execute(
                """SELECT DISTINCT o.*, s.game_name, s.service_type, s.billing_unit, u.display_name AS customer_name
                   FROM orders o
                   JOIN services s ON o.service_id = s.service_id
                   JOIN users u ON o.customer_id = u.user_id
                   JOIN assignments a ON o.order_id = a.order_id
                   WHERE a.staff_id = ? AND a.status IN ('待答复', '已接受')
                   ORDER BY o.created_at DESC, o.order_id DESC""",
                (user["profile_id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT o.*, s.game_name, s.service_type, s.billing_unit, u.display_name AS customer_name
                   FROM orders o
                   JOIN services s ON o.service_id = s.service_id
                   JOIN users u ON o.customer_id = u.user_id
                   ORDER BY o.created_at DESC, o.order_id DESC"""
            ).fetchall()

        result = []
        for r in rows:
            d = dict(r)
            oid = d["order_id"]
            d["assignments"] = [
                dict(a)
                for a in conn.execute(
                    """SELECT a.*, u.display_name AS staff_name
                       FROM assignments a
                       JOIN staff_profiles sp ON a.staff_id = sp.profile_id
                       JOIN users u ON sp.user_id = u.user_id
                       WHERE a.order_id = ? ORDER BY a.round_no ASC""",
                    (oid,),
                ).fetchall()
            ]
            d["fee_changes"] = [
                dict(fc) for fc in conn.execute("SELECT * FROM fee_changes WHERE order_id=? ORDER BY change_id", (oid,)).fetchall()
            ]
            d["task_items"] = [
                dict(t) for t in conn.execute("SELECT * FROM task_items WHERE order_id=? ORDER BY task_id", (oid,)).fetchall()
            ]
            d["handovers"] = [
                dict(h)
                for h in conn.execute(
                    """SELECT h.*, uf.display_name AS from_name, ut.display_name AS to_name
                       FROM handovers h
                       JOIN staff_profiles sf ON h.from_staff_id = sf.profile_id
                       JOIN users uf ON sf.user_id = uf.user_id
                       LEFT JOIN staff_profiles st ON h.to_staff_id = st.profile_id
                       LEFT JOIN users ut ON st.user_id = ut.user_id
                       WHERE h.order_id=? ORDER BY h.handover_id""",
                    (oid,),
                ).fetchall()
            ]
            d["objections"] = [
                dict(ob) for ob in conn.execute("SELECT * FROM objections WHERE order_id=? ORDER BY objection_id", (oid,)).fetchall()
            ]
            rev = conn.execute("SELECT * FROM reviews WHERE order_id=?", (oid,)).fetchone()
            d["review"] = dict(rev) if rev else None
            result.append(d)
        return result

    def execute_action(self, user_id: int | None, action: str, payload: dict) -> tuple[str, dict | None]:
        if action == "register":
            with self.store.transaction(write=True) as conn:
                acc = clean_str(payload.get("account"), "注册账号")
                name = clean_str(payload.get("display_name"), "显示名称")
                pwd = payload.get("password")
                require(isinstance(pwd, str) and len(pwd) >= 6, "VALIDATION_ERROR", "密码至少 6 位。")
                exists = conn.execute("SELECT 1 FROM users WHERE account=?", (acc,)).fetchone()
                require(exists is None, "CONFLICT", "账号已存在。")
                conn.execute(
                    "INSERT INTO users(account, display_name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                    (acc, name, hash_password(pwd), "CUSTOMER", now_iso()),
                )
                return "注册成功，请登录。", None

        if action == "login":
            with self.store.transaction(write=False) as conn:
                user = AccountService.authenticate(conn, payload.get("account"), payload.get("password"))
                return f"欢迎登录，{user['display_name']}。", {"loginUserId": user["user_id"]}

        with self.store.transaction(write=True) as conn:
            user = AccountService.load_user_context(conn, user_id) if user_id else None
            if action == "saveService":
                AccountService.require_role(user, ("ADMIN",))
                CatalogService.save_service_item(conn, payload)
                return "服务项目已保存。", None
            if action == "createFixedOrder":
                AccountService.require_role(user, ("CUSTOMER",))
                oid = OrderService.create_fixed_order(conn, user, payload)
                return f"陪玩订单 {oid} 已创建（待派单）。", {"order_id": oid}
            if action == "submitCustomReq":
                AccountService.require_role(user, ("CUSTOMER",))
                oid = OrderService.submit_custom_req(conn, user, payload)
                return f"定制代练申请 {oid} 已提交（待报价）。", {"order_id": oid}
            if action == "submitQuote":
                AccountService.require_role(user, ("ADMIN",))
                OrderService.submit_quote(conn, payload)
                return "整单报价已提交，等待顾客确认。", None
            if action == "confirmQuote":
                AccountService.require_role(user, ("CUSTOMER",))
                OrderService.confirm_quote(conn, user, payload)
                return "报价答复已记录。", None
            if action == "dispatchOrder":
                AccountService.require_role(user, ("ADMIN",))
                OrderService.dispatch_order(conn, payload)
                return "派单成功，等待接单人员答复。", None
            if action == "respondDispatch":
                AccountService.require_role(user, ("STAFF",))
                OrderService.respond_dispatch(conn, user, payload)
                return "指派答复已保存。", None
            if action == "cancelOrder":
                AccountService.require_role(user, ("CUSTOMER", "ADMIN"))
                OrderService.cancel_order(conn, user, payload)
                return "订单已取消。", None
            if action == "recordProgress":
                AccountService.require_role(user, ("STAFF",))
                FulfillmentService.record_play_progress(conn, user, payload)
                return "有效服务数量已登记。", None
            if action == "toggleTask":
                AccountService.require_role(user, ("STAFF",))
                FulfillmentService.toggle_task_item(conn, user, payload)
                return "代练任务项进度已更新。", None
            if action == "applyFeeChange":
                AccountService.require_role(user, ("CUSTOMER",))
                cid = FulfillmentService.apply_fee_change(conn, user, payload)
                return "追加申请已登记（需双方确认且档期允许后才生效）。", {"change_id": cid}
            if action == "confirmFeeChange":
                AccountService.require_role(user, ("CUSTOMER", "STAFF"))
                eff = FulfillmentService.confirm_fee_change(conn, user, payload)
                msg = "双方已确认且档期允许，追加费用与约定数量已生效。" if eff else "已记录您的确认，等待另一方确认。"
                return msg, {"is_effective": eff}
            if action == "handoverBoost":
                AccountService.require_role(user, ("ADMIN",))
                FulfillmentService.handover_boost(conn, payload)
                return "代练交接已记录，已完成任务项已保留。", None
            if action == "submitResult":
                AccountService.require_role(user, ("STAFF",))
                FulfillmentService.submit_result(conn, user, payload)
                return "服务结果已提交，订单进入「待确认」。", None
            if action == "confirmComplete":
                AccountService.require_role(user, ("CUSTOMER",))
                AftersaleService.confirm_complete(conn, user, payload)
                return "已确认完成，订单正式结单。", None
            if action == "raiseObjection":
                AccountService.require_role(user, ("CUSTOMER",))
                AftersaleService.raise_objection(conn, user, payload)
                return "异议已提交，等待店长核实处理。", None
            if action == "resolveObjection":
                AccountService.require_role(user, ("ADMIN",))
                AftersaleService.resolve_objection(conn, user, payload)
                return "异议处理结果已保存。", None
            if action == "submitReview":
                AccountService.require_role(user, ("CUSTOMER",))
                AftersaleService.submit_review(conn, user, payload)
                return "评价提交成功，感谢反馈。", None
            raise BizError("VALIDATION_ERROR", f"未知操作：{action}")
