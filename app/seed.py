"""初始化参数与演示数据（仅在空库时写入）。"""
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from .db import get_db
from .services import set_setting, setting

DEFAULT_SETTINGS = {
    "library_name": "星海大学图书馆",
    "fine_per_day": "0.50",
    "max_unpaid_fines": "20",
    "max_renew": "2",
    "renew_days": "15",
    "limit_student": "5",
    "days_student": "30",
    "limit_teacher": "10",
    "days_teacher": "60",
    "limit_librarian": "15",
    "days_librarian": "60",
    "limit_admin": "20",
    "days_admin": "90",
}

BOOKS = [
    ("9787115428028", "Python编程：从入门到实践", "埃里克·马瑟斯", "人民邮电出版社", "2016-07-01", "计算机", "A区-3排-01", 5),
    ("9787111407010", "算法导论", "托马斯·科尔曼", "机械工业出版社", "2013-01-01", "计算机", "A区-3排-02", 3),
    ("9787040406641", "数据库系统概论", "王珊", "高等教育出版社", "2014-09-01", "计算机", "A区-3排-05", 4),
    ("9787115546081", "深入理解计算机系统", "兰德尔·布莱恩特", "机械工业出版社", "2016-11-01", "计算机", "A区-4排-01", 2),
    ("9787020002207", "红楼梦", "曹雪芹", "人民文学出版社", "1996-12-01", "文学", "B区-1排-03", 6),
    ("9787532756711", "百年孤独", "加西亚·马尔克斯", "南海出版公司", "2011-06-01", "文学", "B区-1排-08", 3),
    ("9787508647357", "人类简史", "尤瓦尔·赫拉利", "中信出版社", "2014-11-01", "历史", "C区-2排-04", 4),
    ("9787115373991", "人工智能：一种现代方法", "斯图尔特·罗素", "人民邮电出版社", "2015-01-01", "计算机", "A区-4排-06", 2),
    ("9787544270878", "解忧杂货店", "东野圭吾", "南海出版公司", "2014-05-01", "文学", "B区-2排-02", 5),
    ("9787030220567", "高等数学（上册）", "同济大学数学系", "科学出版社", "2007-01-01", "数学", "D区-1排-01", 8),
    ("9787302533221", "管理学原理", "周三多", "清华大学出版社", "2019-08-01", "管理", "C区-3排-01", 3),
    ("9787111558422", "设计模式：可复用面向对象软件的基础", "埃里希·伽玛", "机械工业出版社", "2017-01-01", "计算机", "A区-4排-09", 2),
]

USERS = [
    ("admin", "admin123", "系统管理员", "admin"),
    ("lib01", "lib123456", "李馆员", "librarian"),
    ("teacher01", "t123456", "王老师", "teacher"),
    ("student01", "s123456", "张三", "student"),
    ("student02", "s123456", "李四", "student"),
]


def seed_data():
    db = get_db()
    has_users = db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] > 0
    if has_users:
        for key, value in DEFAULT_SETTINGS.items():
            if setting(db, key) is None:
                set_setting(db, key, value)
        db.commit()
        return

    for key, value in DEFAULT_SETTINGS.items():
        set_setting(db, key, value)
    for username, password, name, role in USERS:
        db.execute(
            "INSERT INTO users (username, password_hash, name, role, status, created_at) "
            "VALUES (?, ?, ?, ?, 'active', datetime('now', 'localtime'))",
            (username, generate_password_hash(password), name, role),
        )
    for isbn, title, author, publisher, pub_date, category, location, total in BOOKS:
        db.execute(
            "INSERT INTO books (isbn, title, author, publisher, pub_date, category, location, "
            "total, available, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'on_shelf', datetime('now', 'localtime'))",
            (isbn, title, author, publisher, pub_date, category, location, total, total),
        )
    db.commit()

    ids = {row["username"]: row["id"] for row in db.execute("SELECT id, username FROM users")}
    book_ids = {row["isbn"]: row["id"] for row in db.execute("SELECT id, isbn FROM books")}
    today = date.today()

    def add_record(isbn, username, borrow_offset, due_offset, return_offset=None):
        record_id = db.execute(
            "INSERT INTO borrow_records (book_id, user_id, borrow_date, due_date, return_date, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))",
            (book_ids[isbn], ids[username],
             (today + timedelta(days=borrow_offset)).isoformat(),
             (today + timedelta(days=due_offset)).isoformat(),
             (today + timedelta(days=return_offset)).isoformat() if return_offset is not None else None,
             "returned" if return_offset is not None else "borrowed"),
        ).lastrowid
        return record_id

    # 正常在借
    add_record("9787115428028", "student01", -5, 25)
    # 逾期未还（用于演示逾期提醒）
    add_record("9787111407010", "student02", -40, -10)
    # 已归还但逾期，产生待缴罚款 5 天 × 0.5 = 2.50
    overdue_id = add_record("9787040406641", "student02", -50, -20, -15)
    db.execute(
        "INSERT INTO fines (record_id, user_id, days, amount, status, created_at) "
        "VALUES (?, ?, 5, 2.50, 'unpaid', datetime('now', 'localtime'))",
        (overdue_id, ids["student02"]),
    )
    # 已归还且已缴纳罚款
    paid_id = add_record("9787544270878", "student01", -60, -30, -28)
    db.execute(
        "INSERT INTO fines (record_id, user_id, days, amount, status, created_at, handled_at) "
        "VALUES (?, ?, 2, 1.00, 'paid', datetime('now', 'localtime'), datetime('now', 'localtime'))",
        (paid_id, ids["student01"]),
    )

    db.execute(
        "UPDATE books SET available = total - (SELECT COUNT(*) FROM borrow_records r "
        "WHERE r.book_id = books.id AND r.status = 'borrowed')"
    )
    # 演示预约：李四预约《算法导论》（该书已全部借出）
    db.execute(
        "INSERT INTO reservations (book_id, user_id, status, created_at) "
        "VALUES (?, ?, 'waiting', datetime('now', 'localtime'))",
        (book_ids["9787111407010"], ids["teacher01"]),
    )
    db.commit()
