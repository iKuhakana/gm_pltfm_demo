PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('CUSTOMER', 'STAFF', 'ADMIN')),
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS staff_profiles (
    profile_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(user_id),
    bio TEXT NOT NULL DEFAULT '',
    active_status TEXT NOT NULL CHECK (active_status IN ('可接单', '暂停接单'))
) STRICT;

CREATE TABLE IF NOT EXISTS accept_scopes (
    scope_id INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_id INTEGER NOT NULL REFERENCES staff_profiles(profile_id),
    game_name TEXT NOT NULL,
    service_type TEXT NOT NULL CHECK (service_type IN ('按时陪玩', '按局陪玩', '目标代练')),
    available_slots TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS services (
    service_id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_name TEXT NOT NULL,
    service_name TEXT NOT NULL,
    service_type TEXT NOT NULL CHECK (service_type IN ('按时陪玩', '按局陪玩', '目标代练')),
    billing_unit TEXT NOT NULL CHECK (billing_unit IN ('小时', '局', '整单')),
    unit_price_cent INTEGER NOT NULL CHECK (unit_price_cent >= 0),
    is_on_sale INTEGER NOT NULL CHECK (is_on_sale IN (0, 1))
) STRICT;

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(user_id),
    service_id INTEGER NOT NULL REFERENCES services(service_id),
    order_type TEXT NOT NULL CHECK (order_type IN ('PLAY', 'BOOST')),
    status TEXT NOT NULL CHECK (status IN (
        '待报价', '待顾客确认', '待派单', '待接单',
        '进行中', '待确认', '异议处理中', '已完成', '已取消'
    )),
    service_name_snap TEXT NOT NULL,
    unit_price_cent_snap INTEGER NOT NULL CHECK (unit_price_cent_snap >= 0),
    confirmed_amount_cent INTEGER NOT NULL CHECK (confirmed_amount_cent >= 0),
    agreed_qty INTEGER NOT NULL CHECK (agreed_qty >= 0),
    completed_qty INTEGER NOT NULL DEFAULT 0 CHECK (completed_qty >= 0),
    slot_key TEXT NOT NULL DEFAULT '',
    target_desc TEXT NOT NULL DEFAULT '',
    deadline_at TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    staff_id INTEGER NOT NULL REFERENCES staff_profiles(profile_id),
    round_no INTEGER NOT NULL CHECK (round_no >= 1),
    status TEXT NOT NULL CHECK (status IN ('待答复', '已接受', '已拒绝', '已撤回', '已交接', '已结束')),
    slot_key TEXT NOT NULL DEFAULT '',
    reply_note TEXT NOT NULL DEFAULT '',
    replied_at TEXT NOT NULL DEFAULT '',
    UNIQUE (order_id, round_no)
) STRICT;

CREATE TABLE IF NOT EXISTS fee_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    add_qty INTEGER NOT NULL CHECK (add_qty > 0),
    add_amount_cent INTEGER NOT NULL CHECK (add_amount_cent > 0),
    staff_confirmed_at TEXT,
    customer_confirmed_at TEXT,
    is_effective INTEGER NOT NULL DEFAULT 0 CHECK (is_effective IN (0, 1))
) STRICT;

CREATE TABLE IF NOT EXISTS task_items (
    task_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    title TEXT NOT NULL,
    is_done INTEGER NOT NULL DEFAULT 0 CHECK (is_done IN (0, 1)),
    done_at TEXT NOT NULL DEFAULT ''
) STRICT;

CREATE TABLE IF NOT EXISTS handovers (
    handover_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    from_staff_id INTEGER NOT NULL REFERENCES staff_profiles(profile_id),
    to_staff_id INTEGER REFERENCES staff_profiles(profile_id),
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS objections (
    objection_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    status TEXT NOT NULL CHECK (status IN ('待核实', '核实中', '待补做', '已解决', '已驳回', '已撤回')),
    detail TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    admin_id INTEGER REFERENCES users(user_id),
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS reviews (
    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
    customer_id INTEGER NOT NULL REFERENCES users(user_id),
    score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_orders_customer_status ON orders(customer_id, status);
CREATE INDEX IF NOT EXISTS idx_assignments_staff_status ON assignments(staff_id, status, slot_key);
CREATE INDEX IF NOT EXISTS idx_fee_changes_order ON fee_changes(order_id, is_effective);
CREATE UNIQUE INDEX IF NOT EXISTS uq_assignments_active_order ON assignments(order_id) WHERE status = '已接受';
CREATE UNIQUE INDEX IF NOT EXISTS uq_assignments_pending_order ON assignments(order_id) WHERE status = '待答复';
CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_active_slot ON assignments(staff_id, slot_key)
    WHERE slot_key <> '' AND status IN ('待答复', '已接受');
