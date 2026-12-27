"""基础设施适配层：SQLiteStore 连接、事务边界与种子数据初始化。"""
from contextlib import contextmanager
from hashlib import pbkdf2_hmac
from pathlib import Path
import secrets
import sqlite3
from datetime import datetime

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120_000)
    return f"{salt}:{digest.hex()}"


def verify_password(password: str, saved: str) -> bool:
    if ":" not in saved:
        return False
    salt, _ = saved.split(":", 1)
    return secrets.compare_digest(saved, hash_password(password, salt))


class SQLiteStore:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                self._seed_demo_data(conn)
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _seed_demo_data(self, conn: sqlite3.Connection) -> None:
        ts = "2026-12-27T10:00:00"
        users = [
            ("cust_a", "顾客甲", hash_password("Demo2026!"), "CUSTOMER", ts),
            ("cust_b", "顾客乙", hash_password("Demo2026!"), "CUSTOMER", ts),
            ("staff_lin", "小林", hash_password("Demo2026!"), "STAFF", ts),
            ("staff_zhou", "小周", hash_password("Demo2026!"), "STAFF", ts),
            ("admin", "店长", hash_password("Demo2026!"), "ADMIN", ts),
        ]
        conn.executemany(
            "INSERT INTO users(account, display_name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
            users,
        )
        lin_uid = conn.execute("SELECT user_id FROM users WHERE account='staff_lin'").fetchone()["user_id"]
        zhou_uid = conn.execute("SELECT user_id FROM users WHERE account='staff_zhou'").fetchone()["user_id"]
        conn.execute(
            "INSERT INTO staff_profiles(user_id, bio, active_status) VALUES(?,?,?)",
            (lin_uid, "三角洲行动摸金护航/突击手，擅长组队陪玩", "可接单"),
        )
        lin_pid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO staff_profiles(user_id, bio, active_status) VALUES(?,?,?)",
            (zhou_uid, "三角洲行动&无畏契约全能，支持烽火护航陪玩与赛季目标代练", "可接单"),
        )
        zhou_pid = conn.execute("last_insert_rowid()" if False else "SELECT last_insert_rowid()").fetchone()[0]

        slots = "2026-12-27_19:00,2026-12-27_20:00,2026-12-27_21:00,2026-12-28_20:00"
        scopes = [
            (lin_pid, "三角洲行动", "按时陪玩", slots),
            (lin_pid, "三角洲行动", "按局陪玩", slots),
            (zhou_pid, "三角洲行动", "按时陪玩", slots),
            (zhou_pid, "三角洲行动", "按局陪玩", slots),
            (zhou_pid, "三角洲行动", "目标代练", slots),
            (zhou_pid, "无畏契约", "按局陪玩", slots),
            (zhou_pid, "无畏契约", "目标代练", slots),
        ]
        conn.executemany(
            "INSERT INTO accept_scopes(staff_id, game_name, service_type, available_slots) VALUES(?,?,?,?)",
            scopes,
        )

        services = [
            ("三角洲行动", "烽火地带双排护航按时陪玩", "按时陪玩", "小时", 3900, 1),
            ("三角洲行动", "机密撤离按局陪玩", "按局陪玩", "局", 2500, 1),
            ("三角洲行动", "赛季段位与哈夫币目标代练（定制报价）", "目标代练", "整单", 0, 1),
            ("无畏契约", "定级赛双排按局陪玩", "按局陪玩", "局", 4500, 1),
        ]
        conn.executemany(
            "INSERT INTO services(game_name, service_name, service_type, billing_unit, unit_price_cent, is_on_sale) VALUES(?,?,?,?,?,?)",
            services,
        )

        cust_a = conn.execute("SELECT user_id FROM users WHERE account='cust_a'").fetchone()["user_id"]
        svc_play = conn.execute("SELECT service_id FROM services WHERE service_name='烽火地带双排护航按时陪玩'").fetchone()["service_id"]
        svc_boost = conn.execute("SELECT service_id FROM services WHERE service_name='赛季段位与哈夫币目标代练（定制报价）'").fetchone()["service_id"]

        conn.execute(
            """INSERT INTO orders(
                order_id, customer_id, service_id, order_type, status,
                service_name_snap, unit_price_cent_snap, confirmed_amount_cent,
                agreed_qty, completed_qty, slot_key, target_desc, deadline_at, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("ORD-1001", cust_a, svc_play, "PLAY", "待派单", "烽火地带双排护航按时陪玩", 3900, 7800, 2, 0, "2026-12-27_20:00", "零号大坝机密双排撤离陪玩", "", ts),
        )
        conn.execute(
            """INSERT INTO orders(
                order_id, customer_id, service_id, order_type, status,
                service_name_snap, unit_price_cent_snap, confirmed_amount_cent,
                agreed_qty, completed_qty, slot_key, target_desc, deadline_at, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("ORD-1002", cust_a, svc_boost, "BOOST", "待报价", "赛季段位与哈夫币目标代练（定制报价）", 0, 0, 1, 0, "", "黑鹰段位冲刺三角洲巅峰（附带3x3保险箱任务）", "2026-12-30T22:00", ts),
        )

    @contextmanager
    def transaction(self, write: bool = True):
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
