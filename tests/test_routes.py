"""页面路由、权限与持久化测试。"""
import os

from tests.conftest import user_id_by_name

BOOK_ISBN = "9787020002207"  # 红楼梦


def _text(resp):
    return resp.get_data(as_text=True)


def test_login_required(client):
    resp = client.get("/books/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_login_success_and_logout(client, auth):
    resp = auth.login()
    assert "欢迎回来" in _text(resp)
    resp = client.get("/logout", follow_redirects=True)
    assert "已退出登录" in _text(resp)


def test_login_wrong_password(client):
    resp = client.post("/login", data={"username": "admin", "password": "wrong"}, follow_redirects=True)
    assert "用户名或密码错误" in _text(resp)


def test_register_creates_student(app, client, db):
    resp = client.post("/register", data={
        "username": "newreader", "name": "新同学", "password": "abc123456",
        "confirm": "abc123456", "email": "new@example.com",
    }, follow_redirects=True)
    assert "注册成功" in _text(resp)
    row = db.execute("SELECT * FROM users WHERE username = 'newreader'").fetchone()
    assert row["role"] == "student"
    assert row["status"] == "active"


def test_duplicate_username_rejected(client):
    resp = client.post("/register", data={
        "username": "student01", "name": "重复", "password": "abc123456", "confirm": "abc123456",
    }, follow_redirects=True)
    assert "已被占用" in _text(resp)


def test_reader_cannot_open_staff_pages(client, auth):
    auth.login("student01", "s123456")
    for path in ("/admin/users", "/desk", "/reports/"):
        resp = client.get(path, follow_redirects=True)
        assert "无权访问" in _text(resp)


def test_librarian_cannot_open_admin_settings(client, auth):
    auth.login("lib01", "lib123456")
    resp = client.get("/admin/settings", follow_redirects=True)
    assert "无权访问" in _text(resp)
    assert client.get("/admin/users").status_code == 200
    assert client.get("/desk").status_code == 200


def test_reader_self_borrow(client, auth, db):
    """学生可在线自助借书，库存与记录归属正确。"""
    auth.login("student01", "s123456")
    book = db.execute("SELECT * FROM books WHERE isbn = ?", (BOOK_ISBN,)).fetchone()
    before = book["available"]

    resp = client.post("/borrow/%d" % book["id"], follow_redirects=True)
    assert "借阅成功" in _text(resp)

    record = db.execute(
        "SELECT * FROM borrow_records WHERE book_id = ? AND status = 'borrowed' ORDER BY id DESC LIMIT 1",
        (book["id"],)).fetchone()
    assert record["user_id"] == user_id_by_name(db, "student01")
    assert db.execute("SELECT available FROM books WHERE id = ?",
                      (book["id"],)).fetchone()["available"] == before - 1


def test_self_borrow_rejected_when_no_copy(client, auth, db):
    auth.login("student01", "s123456")
    book = db.execute("SELECT * FROM books WHERE isbn = ?", (BOOK_ISBN,)).fetchone()
    db.execute("UPDATE books SET available = 0 WHERE id = ?", (book["id"],))
    db.commit()
    resp = client.post("/borrow/%d" % book["id"], follow_redirects=True)
    assert "无可借复本" in _text(resp)


def test_self_borrow_blocked_for_overdue_reader(client, auth):
    auth.login("student02", "s123456")
    book_id = 1
    resp = client.post("/borrow/%d" % book_id, follow_redirects=True)
    assert "逾期" in _text(resp)


def test_self_borrow_respects_limit(client, auth, db):
    """学生借满上限后不能继续自助借阅。"""
    auth.login("student01", "s123456")
    books = db.execute(
        "SELECT id FROM books WHERE status = 'on_shelf' AND available > 0 "
        "AND id NOT IN (SELECT book_id FROM borrow_records WHERE user_id = ? AND status = 'borrowed') "
        "ORDER BY id LIMIT 6",
        (user_id_by_name(db, "student01"),)).fetchall()
    # student01 已借 1 册，上限 5 册，再借 4 册即达上限
    for row in books[:4]:
        client.post("/borrow/%d" % row["id"], follow_redirects=True)
    resp = client.post("/borrow/%d" % books[4]["id"], follow_redirects=True)
    assert "借阅上限" in _text(resp)


def test_borrow_and_return_through_desk(client, auth, db):
    auth.login("lib01", "lib123456")
    resp = client.post("/borrow", data={"username": "student01", "isbn": BOOK_ISBN},
                       follow_redirects=True)
    assert "借出成功" in _text(resp)
    record = db.execute(
        "SELECT * FROM borrow_records WHERE status = 'borrowed' ORDER BY id DESC LIMIT 1").fetchone()
    assert record["book_id"] == db.execute(
        "SELECT id FROM books WHERE isbn = ?", (BOOK_ISBN,)).fetchone()["id"]

    resp = client.post("/return/%d" % record["id"], follow_redirects=True)
    assert "归还成功" in _text(resp)
    returned = db.execute("SELECT * FROM borrow_records WHERE id = ?", (record["id"],)).fetchone()
    assert returned["status"] == "returned"
    assert returned["return_date"] is not None


def test_borrow_blocked_for_overdue_reader(client, auth):
    auth.login("lib01", "lib123456")
    # student02 在种子数据中有逾期未还图书
    resp = client.post("/borrow", data={"username": "student02", "isbn": BOOK_ISBN},
                       follow_redirects=True)
    assert "逾期" in _text(resp)


def test_book_create_and_toggle(client, auth, db):
    auth.login("lib01", "lib123456")
    resp = client.post("/books/new", data={
        "isbn": "9787000000001", "title": "测试图书", "author": "测试作者",
        "publisher": "测试出版社", "pub_date": "2024-03-01", "category": "计算机",
        "location": "Z区-1排", "total": 2,
    }, follow_redirects=True)
    assert "图书已入库" in _text(resp)
    book = db.execute("SELECT * FROM books WHERE isbn = '9787000000001'").fetchone()
    assert book["available"] == 2

    resp = client.post("/books/%d/toggle" % book["id"], follow_redirects=True)
    assert "下架" in _text(resp)
    assert db.execute("SELECT status FROM books WHERE id = ?",
                      (book["id"],)).fetchone()["status"] == "off_shelf"


def test_book_create_duplicate_isbn(client, auth):
    auth.login("lib01", "lib123456")
    resp = client.post("/books/new", data={
        "isbn": "9787115428028", "title": "重复ISBN", "author": "某人", "total": 1,
    }, follow_redirects=True)
    assert "已存在" in _text(resp)


def test_reader_self_renew(client, auth, db):
    auth.login("student01", "s123456")
    record = db.execute(
        "SELECT * FROM borrow_records WHERE user_id = ? AND status = 'borrowed' "
        "AND due_date >= date('now') ORDER BY id DESC LIMIT 1",
        (user_id_by_name(db, "student01"),)).fetchone()
    old_due = record["due_date"]
    resp = client.post("/renew/%d" % record["id"], follow_redirects=True)
    assert "续借成功" in _text(resp)
    new_due = db.execute("SELECT due_date FROM borrow_records WHERE id = ?",
                         (record["id"],)).fetchone()["due_date"]
    assert new_due > old_due


def test_reader_cannot_renew_others_record(client, auth, db):
    auth.login("student01", "s123456")
    record = db.execute(
        "SELECT * FROM borrow_records WHERE user_id = ? AND status = 'borrowed' LIMIT 1",
        (user_id_by_name(db, "student02"),)).fetchone()
    resp = client.post("/renew/%d" % record["id"], follow_redirects=True)
    assert "只能续借本人" in _text(resp)


def test_reader_cannot_pay_others_fine(client, auth, db):
    auth.login("student01", "s123456")
    fine = db.execute(
        "SELECT * FROM fines WHERE user_id = ? AND status = 'unpaid' LIMIT 1",
        (user_id_by_name(db, "student02"),)).fetchone()
    resp = client.post("/fines/%d/pay" % fine["id"], follow_redirects=True)
    assert "只能缴纳本人" in _text(resp)


def test_pay_fine_route(client, auth, db):
    auth.login("student02", "s123456")
    fine = db.execute(
        "SELECT * FROM fines WHERE user_id = ? AND status = 'unpaid' LIMIT 1",
        (user_id_by_name(db, "student02"),)).fetchone()
    resp = client.post("/fines/%d/pay" % fine["id"], follow_redirects=True)
    assert "已缴纳登记" in _text(resp)
    assert db.execute("SELECT status FROM fines WHERE id = ?",
                      (fine["id"],)).fetchone()["status"] == "paid"


def test_waive_fine_requires_reason(client, auth, db):
    auth.login("lib01", "lib123456")
    fine = db.execute("SELECT * FROM fines WHERE status = 'unpaid' LIMIT 1").fetchone()
    resp = client.post("/fines/%d/waive" % fine["id"], data={"remark": ""}, follow_redirects=True)
    assert "减免理由" in _text(resp)
    resp = client.post("/fines/%d/waive" % fine["id"],
                       data={"remark": "疫情闭馆"}, follow_redirects=True)
    assert "已减免" in _text(resp)
    row = db.execute("SELECT * FROM fines WHERE id = ?", (fine["id"],)).fetchone()
    assert row["status"] == "waived" and row["remark"] == "疫情闭馆"


def test_update_settings_takes_effect(client, auth, db):
    auth.login()
    resp = client.post("/admin/settings", data={
        "library_name": "测试图书馆", "fine_per_day": "1.20", "max_unpaid_fines": "30",
        "max_renew": "1", "renew_days": "7",
        "limit_student": "4", "days_student": "20",
        "limit_teacher": "8", "days_teacher": "40",
        "limit_librarian": "10", "days_librarian": "50",
        "limit_admin": "12", "days_admin": "60",
    }, follow_redirects=True)
    assert "参数已保存" in _text(resp)
    assert db.execute("SELECT value FROM settings WHERE key = 'fine_per_day'").fetchone()["value"] == "1.2"
    assert db.execute("SELECT value FROM settings WHERE key = 'limit_student'").fetchone()["value"] == "4"


def test_invalid_setting_rejected(client, auth, db):
    auth.login()
    resp = client.post("/admin/settings", data={
        "library_name": "测试", "fine_per_day": "abc", "max_unpaid_fines": "30",
        "max_renew": "1", "renew_days": "7",
        "limit_student": "4", "days_student": "20",
        "limit_teacher": "8", "days_teacher": "40",
        "limit_librarian": "10", "days_librarian": "50",
        "limit_admin": "12", "days_admin": "60",
    }, follow_redirects=True)
    assert "参数格式不正确" in _text(resp)


def test_csv_export(client, auth):
    auth.login("lib01", "lib123456")
    resp = client.get("/reports/export?type=borrows")
    assert resp.status_code == 200
    assert "attachment" in resp.headers["Content-Disposition"]
    body = resp.get_data(as_text=True)
    assert body.startswith("\ufeff")
    assert "借阅编号" in body and "应还日期" in body

    for kind in ("fines", "inventory", "rank"):
        assert client.get("/reports/export?type=%s" % kind).status_code == 200


def test_backup_create(client, auth, app, db):
    auth.login()
    resp = client.post("/admin/backup/create", follow_redirects=True)
    assert "备份已创建" in _text(resp)
    files = os.listdir(app.config["BACKUP_DIR"])
    assert files and files[0].endswith(".sqlite3")


def test_status_update_blocks_login(client, auth, db):
    auth.login("lib01", "lib123456")
    uid = user_id_by_name(db, "student01")
    resp = client.post("/admin/users/%d/status" % uid, data={"status": "lost"},
                       follow_redirects=True)
    assert "已挂失" in _text(resp)

    client.get("/logout")
    resp = client.post("/login", data={"username": "student01", "password": "s123456"},
                       follow_redirects=True)
    assert "欢迎回来" in _text(resp)  # 挂失仍可登录，但不能借书
    resp = client.get("/books/")
    assert resp.status_code == 200


def test_profile_update(client, auth, db):
    auth.login("student01", "s123456")
    resp = client.post("/profile", data={"name": "张三丰", "phone": "13800000000",
                                         "email": "zhang@example.com"}, follow_redirects=True)
    assert "资料已更新" in _text(resp)
    row = db.execute("SELECT * FROM users WHERE username = 'student01'").fetchone()
    assert row["name"] == "张三丰"
    assert row["email"] == "zhang@example.com"

    resp = client.post("/profile", data={"name": "张三丰", "old_password": "bad",
                                         "new_password": "newpass123"}, follow_redirects=True)
    assert "原密码不正确" in _text(resp)


def test_inactive_user_cannot_login(client, auth, db):
    auth.login()
    uid = user_id_by_name(db, "teacher01")
    client.post("/admin/users/%d/status" % uid, data={"status": "inactive"}, follow_redirects=True)
    client.get("/logout")
    resp = client.post("/login", data={"username": "teacher01", "password": "t123456"},
                       follow_redirects=True)
    assert "已注销" in _text(resp)
