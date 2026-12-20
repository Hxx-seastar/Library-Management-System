"""核心业务规则测试：借阅、归还、续借、预约、罚款。"""
from datetime import date, timedelta

import pytest

from app.services import (ServiceError, borrow_book, cancel_reservation,
                          overdue_days, pay_fine, renew_book, reserve_book,
                          return_book, setting, unsettled_amount, waive_fine)
from tests.conftest import book_id_by_isbn, make_user, user_id_by_name


def _available_book_ids(db, count):
    rows = db.execute(
        "SELECT id FROM books WHERE status = 'on_shelf' AND available > 0 ORDER BY id LIMIT ?",
        (count,),
    ).fetchall()
    return [r["id"] for r in rows]


def test_borrow_decreases_stock_and_sets_due_date(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787020002207")  # 红楼梦
    before = db.execute("SELECT available FROM books WHERE id = ?", (book_id,)).fetchone()["available"]

    record_id = borrow_book(db, book_id, user_id)
    record = db.execute("SELECT * FROM borrow_records WHERE id = ?", (record_id,)).fetchone()
    after = db.execute("SELECT available FROM books WHERE id = ?", (book_id,)).fetchone()["available"]

    assert after == before - 1
    assert record["status"] == "borrowed"
    assert overdue_days(record) == 0
    # 学生默认借期 30 天
    assert record["due_date"] == (date.today() + timedelta(days=30)).isoformat()


def test_borrow_rejected_when_no_copy(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787111558422")
    db.execute("UPDATE books SET available = 0 WHERE id = ?", (book_id,))
    db.commit()
    with pytest.raises(ServiceError, match="无可借复本"):
        borrow_book(db, book_id, user_id)


def test_borrow_rejected_when_off_shelf(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787020002207")
    db.execute("UPDATE books SET status = 'off_shelf' WHERE id = ?", (book_id,))
    db.commit()
    with pytest.raises(ServiceError, match="已下架"):
        borrow_book(db, book_id, user_id)


def test_borrow_limit_for_student(db):
    user_id = make_user(db)
    limit = int(setting(db, "limit_student"))
    ids = _available_book_ids(db, limit + 1)
    assert len(ids) >= limit + 1
    for book_id in ids[:limit]:
        borrow_book(db, book_id, user_id)
    with pytest.raises(ServiceError, match="借阅上限"):
        borrow_book(db, ids[limit], user_id)


def test_lost_reader_cannot_borrow(db):
    user_id = make_user(db, status="lost")
    with pytest.raises(ServiceError, match="已挂失"):
        borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)


def test_duplicate_borrow_rejected(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787020002207")
    borrow_book(db, book_id, user_id)
    with pytest.raises(ServiceError, match="尚未归还"):
        borrow_book(db, book_id, user_id)


def test_overdue_book_blocks_new_borrow(db):
    user_id = make_user(db)
    first = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=3)).isoformat(), first))
    db.commit()
    with pytest.raises(ServiceError, match="逾期"):
        borrow_book(db, book_id_by_isbn(db, "9787508647357"), user_id)


def test_return_creates_fine_for_overdue(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787020002207")
    record_id = borrow_book(db, book_id, user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=5)).isoformat(), record_id))
    db.commit()

    days, amount = return_book(db, record_id)
    assert days == 5
    assert amount == pytest.approx(2.5)
    fine = db.execute("SELECT * FROM fines WHERE record_id = ?", (record_id,)).fetchone()
    assert fine["status"] == "unpaid"
    assert fine["amount"] == pytest.approx(2.5)
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    assert book["available"] == book["total"]


def test_return_on_time_has_no_fine(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    days, amount = return_book(db, record_id)
    assert (days, amount) == (0, 0.0)
    assert db.execute("SELECT COUNT(*) AS c FROM fines WHERE record_id = ?", (record_id,)).fetchone()["c"] == 0


def test_double_return_rejected(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    return_book(db, record_id)
    with pytest.raises(ServiceError, match="已归还"):
        return_book(db, record_id)


def test_renew_extends_due_date_and_has_limit(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    original = db.execute("SELECT due_date FROM borrow_records WHERE id = ?", (record_id,)).fetchone()["due_date"]

    new_due = renew_book(db, record_id, user_id=user_id)
    assert new_due.isoformat() > original
    renew_book(db, record_id, user_id=user_id)  # 第二次仍允许
    with pytest.raises(ServiceError, match="续借次数"):
        renew_book(db, record_id, user_id=user_id)


def test_renew_rejected_when_overdue(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=1)).isoformat(), record_id))
    db.commit()
    with pytest.raises(ServiceError, match="逾期"):
        renew_book(db, record_id, user_id=user_id)


def test_renew_rejected_when_reserved_by_other(db):
    user_id = make_user(db)
    other = make_user(db, username="other_reader")
    book_id = book_id_by_isbn(db, "9787111558422")
    db.execute("UPDATE books SET available = 0 WHERE id = ?", (book_id,))
    db.commit()
    # 构造：先有复本借出，再让另一位读者预约

    record_id = db.execute(
        "INSERT INTO borrow_records (book_id, user_id, borrow_date, due_date, status, created_at) "
        "VALUES (?, ?, ?, ?, 'borrowed', datetime('now', 'localtime'))",
        (book_id, user_id, date.today().isoformat(),
         (date.today() + timedelta(days=10)).isoformat()),
    ).lastrowid
    db.commit()
    reserve_book(db, book_id, other)
    with pytest.raises(ServiceError, match="预约"):
        renew_book(db, record_id, user_id=user_id)


def test_reservation_flow(db):
    user_id = make_user(db)
    book_id = book_id_by_isbn(db, "9787111558422")
    db.execute("UPDATE books SET available = 0 WHERE id = ?", (book_id,))
    db.commit()

    reserve_book(db, book_id, user_id)
    res = db.execute("SELECT * FROM reservations WHERE user_id = ?", (user_id,)).fetchone()
    assert res["status"] == "waiting"

    with pytest.raises(ServiceError, match="重复预约"):
        reserve_book(db, book_id, user_id)

    cancel_reservation(db, res["id"], user_id=user_id)
    assert db.execute("SELECT status FROM reservations WHERE id = ?", (res["id"],)).fetchone()["status"] == "cancelled"


def test_reserve_rejected_when_available(db):
    user_id = make_user(db)
    with pytest.raises(ServiceError, match="可借复本"):
        reserve_book(db, book_id_by_isbn(db, "9787020002207"), user_id)


def test_pay_and_waive_fine(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=2)).isoformat(), record_id))
    db.commit()
    return_book(db, record_id)
    fine = db.execute("SELECT * FROM fines WHERE record_id = ?", (record_id,)).fetchone()
    assert unsettled_amount(db, user_id) == pytest.approx(fine["amount"])

    pay_fine(db, fine["id"])
    assert db.execute("SELECT status FROM fines WHERE id = ?", (fine["id"],)).fetchone()["status"] == "paid"
    assert unsettled_amount(db, user_id) == 0

    with pytest.raises(ServiceError, match="已处理"):
        pay_fine(db, fine["id"])


def test_waive_requires_reason(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=1)).isoformat(), record_id))
    db.commit()
    return_book(db, record_id)
    fine = db.execute("SELECT * FROM fines WHERE record_id = ?", (record_id,)).fetchone()
    with pytest.raises(ServiceError, match="理由"):
        waive_fine(db, fine["id"], "")
    waive_fine(db, fine["id"], "系统故障导致延误")
    row = db.execute("SELECT * FROM fines WHERE id = ?", (fine["id"],)).fetchone()
    assert row["status"] == "waived"
    assert row["remark"] == "系统故障导致延误"


def test_unpaid_fine_blocks_borrow(db):
    user_id = make_user(db)
    record_id = borrow_book(db, book_id_by_isbn(db, "9787020002207"), user_id)
    db.execute("UPDATE borrow_records SET due_date = ? WHERE id = ?",
               ((date.today() - timedelta(days=60)).isoformat(), record_id))
    db.commit()
    return_book(db, record_id)  # 罚款 30 元 > 限额 20 元
    with pytest.raises(ServiceError, match="未缴罚款"):
        borrow_book(db, book_id_by_isbn(db, "9787508647357"), user_id)


def test_seed_data_ready(db):
    assert db.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] >= 5
    assert db.execute("SELECT COUNT(*) AS c FROM books").fetchone()["c"] >= 12
    assert user_id_by_name(db, "admin") is not None
