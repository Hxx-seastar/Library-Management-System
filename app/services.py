"""核心业务规则：参数读取、借阅、归还、续借、预约、罚款、日志。

所有规则集中在此模块，页面路由只负责取参数和渲染，
便于单元测试直接调用。
"""
from datetime import date, datetime, timedelta

ROLE_TEXT = {"student": "学生", "teacher": "教师", "librarian": "馆员", "admin": "管理员"}
STATUS_TEXT = {"active": "正常", "lost": "已挂失", "inactive": "已注销"}
FINE_STATUS_TEXT = {"unpaid": "待缴纳", "paid": "已缴纳", "waived": "已减免"}
RECORD_STATUS_TEXT = {"borrowed": "借阅中", "returned": "已归还"}


class ServiceError(Exception):
    """业务规则不满足时抛出，消息可直接展示给用户。"""


def today():
    return date.today()


def parse_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 参数
def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def setting_int(db, key, default=0):
    try:
        return int(setting(db, key, default))
    except (TypeError, ValueError):
        return default


def setting_float(db, key, default=0.0):
    try:
        return float(setting(db, key, default))
    except (TypeError, ValueError):
        return default


def set_setting(db, key, value):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def role_limit(db, role):
    """返回该角色的 (借阅上限, 借阅天数)。"""
    return (
        setting_int(db, "limit_%s" % role, 5),
        setting_int(db, "days_%s" % role, 30),
    )


def log_action(db, user, action, detail="", ip=""):
    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            user["id"] if user else None,
            user["username"] if user else "未登录",
            action,
            detail,
            ip,
            now_text(),
        ),
    )
    db.commit()


# ---------------------------------------------------------------- 逾期
def overdue_days(record, ref=None):
    """计算逾期天数，未逾期返回 0。"""
    due = parse_date(record["due_date"])
    end = ref or parse_date(record["return_date"]) or today()
    return max(0, (end - due).days)


# ---------------------------------------------------------------- 借阅
def borrow_book(db, book_id, user_id, operator=None):
    """借书。返回新借阅记录 id。"""
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        raise ServiceError("图书不存在")
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise ServiceError("读者不存在")
    if user["status"] != "active":
        raise ServiceError("读者当前状态为“%s”，无法借书" % STATUS_TEXT.get(user["status"], user["status"]))
    if book["status"] != "on_shelf":
        raise ServiceError("《%s》已下架，无法借出" % book["title"])
    if book["available"] <= 0:
        raise ServiceError("《%s》暂无可借复本，可先预约" % book["title"])

    limit, days = role_limit(db, user["role"])
    borrowing = db.execute(
        "SELECT COUNT(*) AS c FROM borrow_records WHERE user_id = ? AND status = 'borrowed'",
        (user_id,),
    ).fetchone()["c"]
    if borrowing >= limit:
        raise ServiceError("已达借阅上限（%d 册），请先归还" % limit)

    dup = db.execute(
        "SELECT 1 FROM borrow_records WHERE user_id = ? AND book_id = ? AND status = 'borrowed'",
        (user_id, book_id),
    ).fetchone()
    if dup:
        raise ServiceError("该读者已借阅此书且尚未归还")

    overdue = db.execute(
        "SELECT COUNT(*) AS c FROM borrow_records WHERE user_id = ? AND status = 'borrowed' AND due_date < ?",
        (user_id, today().isoformat()),
    ).fetchone()["c"]
    if overdue:
        raise ServiceError("存在逾期未还图书，请先归还后再借")

    unpaid = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM fines WHERE user_id = ? AND status = 'unpaid'",
        (user_id,),
    ).fetchone()["s"]
    max_unpaid = setting_float(db, "max_unpaid_fines", 20.0)
    if unpaid > max_unpaid:
        raise ServiceError("未缴罚款 %.2f 元已超过限额 %.2f 元，请先缴纳" % (unpaid, max_unpaid))

    borrow_date = today()
    due_date = borrow_date + timedelta(days=days)
    cur = db.execute(
        "INSERT INTO borrow_records (book_id, user_id, borrow_date, due_date, status, operator_id, created_at) "
        "VALUES (?, ?, ?, ?, 'borrowed', ?, ?)",
        (book_id, user_id, borrow_date.isoformat(), due_date.isoformat(),
         operator["id"] if operator else None, now_text()),
    )
    db.execute("UPDATE books SET available = available - 1 WHERE id = ?", (book_id,))

    reserved = db.execute(
        "SELECT * FROM reservations WHERE book_id = ? AND user_id = ? "
        "AND status IN ('waiting', 'ready') ORDER BY id LIMIT 1",
        (book_id, user_id),
    ).fetchone()
    if reserved:
        db.execute("UPDATE reservations SET status = 'fulfilled' WHERE id = ?", (reserved["id"],))

    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (operator["id"] if operator else user_id,
         operator["username"] if operator else user["username"],
         "借出图书", "《%s》借给 %s，应还 %s" % (book["title"], user["name"], due_date.isoformat()), "", now_text()),
    )
    db.commit()
    return cur.lastrowid


def return_book(db, record_id, operator=None):
    """还书。返回 (逾期天数, 罚款金额)。"""
    record = db.execute("SELECT * FROM borrow_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise ServiceError("借阅记录不存在")
    if record["status"] != "borrowed":
        raise ServiceError("该记录已归还")

    ret_date = today()
    days = overdue_days(record, ret_date)
    book = db.execute("SELECT * FROM books WHERE id = ?", (record["book_id"],)).fetchone()

    db.execute(
        "UPDATE borrow_records SET status = 'returned', return_date = ? WHERE id = ?",
        (ret_date.isoformat(), record_id),
    )
    db.execute("UPDATE books SET available = MIN(total, available + 1) WHERE id = ?", (record["book_id"],))

    amount = 0.0
    if days > 0:
        rate = setting_float(db, "fine_per_day", 0.5)
        amount = round(days * rate, 2)
        db.execute(
            "INSERT INTO fines (record_id, user_id, days, amount, status, created_at) "
            "VALUES (?, ?, ?, ?, 'unpaid', ?)",
            (record_id, record["user_id"], days, amount, now_text()),
        )

    nxt = db.execute(
        "SELECT * FROM reservations WHERE book_id = ? AND status = 'waiting' ORDER BY id LIMIT 1",
        (record["book_id"],),
    ).fetchone()
    if nxt:
        db.execute(
            "UPDATE reservations SET status = 'ready', ready_at = ? WHERE id = ?",
            (now_text(), nxt["id"]),
        )

    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (operator["id"] if operator else record["user_id"],
         operator["username"] if operator else "读者自助",
         "归还图书",
         "《%s》归还%s" % (book["title"] if book else "", "，逾期 %d 天罚款 %.2f 元" % (days, amount) if days else ""),
         "", now_text()),
    )
    db.commit()
    return days, amount


def renew_book(db, record_id, user_id=None, operator=None):
    """续借。返回新的应还日期。"""
    record = db.execute("SELECT * FROM borrow_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise ServiceError("借阅记录不存在")
    if record["status"] != "borrowed":
        raise ServiceError("该记录已归还，无需续借")
    if user_id is not None and record["user_id"] != user_id:
        raise ServiceError("只能续借本人的借阅记录")
    if overdue_days(record) > 0:
        raise ServiceError("图书已逾期，不能续借，请先归还")
    max_renew = setting_int(db, "max_renew", 2)
    if record["renew_count"] >= max_renew:
        raise ServiceError("续借次数已达上限（%d 次）" % max_renew)

    waiting = db.execute(
        "SELECT COUNT(*) AS c FROM reservations WHERE book_id = ? AND status IN ('waiting', 'ready')",
        (record["book_id"],),
    ).fetchone()["c"]
    if waiting:
        raise ServiceError("该书已有读者预约，不能续借")

    new_due = parse_date(record["due_date"]) + timedelta(days=setting_int(db, "renew_days", 15))
    db.execute(
        "UPDATE borrow_records SET due_date = ?, renew_count = renew_count + 1 WHERE id = ?",
        (new_due.isoformat(), record_id),
    )
    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (operator["id"] if operator else record["user_id"],
         operator["username"] if operator else "读者自助",
         "续借图书", "借阅记录 #%d 应还日期延至 %s" % (record_id, new_due.isoformat()), "", now_text()),
    )
    db.commit()
    return new_due


def reserve_book(db, book_id, user_id):
    """预约（仅在无可借复本时允许）。"""
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        raise ServiceError("图书不存在")
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user["status"] != "active":
        raise ServiceError("当前读者状态无法预约")
    if book["available"] > 0:
        raise ServiceError("该书尚有可借复本，可直接借阅")
    exists = db.execute(
        "SELECT 1 FROM reservations WHERE book_id = ? AND user_id = ? "
        "AND status IN ('waiting', 'ready')",
        (book_id, user_id),
    ).fetchone()
    if exists:
        raise ServiceError("您已预约过该书，请勿重复预约")
    db.execute(
        "INSERT INTO reservations (book_id, user_id, status, created_at) VALUES (?, ?, 'waiting', ?)",
        (book_id, user_id, now_text()),
    )
    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (user["id"], user["username"], "预约图书", "《%s》" % book["title"], "", now_text()),
    )
    db.commit()


def cancel_reservation(db, reservation_id, user_id=None):
    res = db.execute("SELECT * FROM reservations WHERE id = ?", (reservation_id,)).fetchone()
    if res is None:
        raise ServiceError("预约记录不存在")
    if res["status"] not in ("waiting", "ready"):
        raise ServiceError("该预约已结束")
    if user_id is not None and res["user_id"] != user_id:
        raise ServiceError("只能取消本人的预约")
    db.execute("UPDATE reservations SET status = 'cancelled' WHERE id = ?", (reservation_id,))
    db.commit()


# ---------------------------------------------------------------- 罚款
def unsettled_amount(db, user_id):
    return db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM fines WHERE user_id = ? AND status = 'unpaid'",
        (user_id,),
    ).fetchone()["s"]


def pay_fine(db, fine_id, operator=None):
    fine = db.execute("SELECT * FROM fines WHERE id = ?", (fine_id,)).fetchone()
    if fine is None:
        raise ServiceError("罚款记录不存在")
    if fine["status"] != "unpaid":
        raise ServiceError("该罚款已处理，无需重复操作")
    db.execute(
        "UPDATE fines SET status = 'paid', handled_at = ?, handled_by = ? WHERE id = ?",
        (now_text(), operator["id"] if operator else None, fine_id),
    )
    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (operator["id"] if operator else fine["user_id"],
         operator["username"] if operator else "读者自助",
         "缴纳罚款", "罚款 #%d 金额 %.2f 元" % (fine_id, fine["amount"]), "", now_text()),
    )
    db.commit()


def waive_fine(db, fine_id, remark, operator=None):
    fine = db.execute("SELECT * FROM fines WHERE id = ?", (fine_id,)).fetchone()
    if fine is None:
        raise ServiceError("罚款记录不存在")
    if fine["status"] != "unpaid":
        raise ServiceError("该罚款已处理，无需减免")
    if not remark:
        raise ServiceError("请填写减免理由")
    db.execute(
        "UPDATE fines SET status = 'waived', remark = ?, handled_at = ?, handled_by = ? WHERE id = ?",
        (remark, now_text(), operator["id"] if operator else None, fine_id),
    )
    db.execute(
        "INSERT INTO logs (user_id, username, action, detail, ip, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (operator["id"] if operator else None,
         operator["username"] if operator else "系统",
         "减免罚款", "罚款 #%d 金额 %.2f 元，理由：%s" % (fine_id, fine["amount"], remark), "", now_text()),
    )
    db.commit()
