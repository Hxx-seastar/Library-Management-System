"""借阅归还：借还台、我的借阅、续借、预约。"""
from flask import (Blueprint, flash, g, redirect, render_template, request,
                   url_for)

from .auth import login_required, role_required
from .db import get_db
from .services import (ServiceError, borrow_book, cancel_reservation,
                       log_action, overdue_days, renew_book, reserve_book,
                       return_book, today)

bp = Blueprint("circulation", __name__)


@bp.route("/desk")
@role_required("librarian", "admin")
def desk():
    """馆员借还台：先查读者，再办理借还。"""
    db = get_db()
    q = request.args.get("q", "").strip()
    reader = None
    readers = []
    records = []
    if q:
        readers = db.execute(
            "SELECT * FROM users WHERE role IN ('student', 'teacher', 'librarian', 'admin') "
            "AND (username = ? OR name LIKE ?) ORDER BY username",
            (q, "%" + q + "%"),
        ).fetchall()
        if len(readers) == 1:
            reader = readers[0]
            records = db.execute(
                "SELECT r.*, b.title, b.isbn FROM borrow_records r JOIN books b ON b.id = r.book_id "
                "WHERE r.user_id = ? AND r.status = 'borrowed' ORDER BY r.due_date",
                (reader["id"],),
            ).fetchall()
        else:
            reader = None

    recent = db.execute(
        "SELECT r.*, b.title, u.name AS reader_name FROM borrow_records r "
        "JOIN books b ON b.id = r.book_id JOIN users u ON u.id = r.user_id "
        "WHERE r.borrow_date = ? OR r.return_date = ? ORDER BY r.id DESC LIMIT 15",
        (today().isoformat(), today().isoformat()),
    ).fetchall()
    return render_template("circulation/desk.html", q=q, readers=readers, reader=reader,
                           records=records, recent=recent)


@bp.route("/borrow", methods=("POST",))
@role_required("librarian", "admin")
def borrow():
    db = get_db()
    username = request.form.get("username", "").strip()
    isbn = request.form.get("isbn", "").strip()
    reader = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    book = db.execute("SELECT * FROM books WHERE isbn = ?", (isbn,)).fetchone()
    try:
        if reader is None:
            raise ServiceError("读者账号不存在：%s" % username)
        if book is None:
            raise ServiceError("图书 ISBN 不存在：%s" % isbn)
        borrow_book(db, book["id"], reader["id"], operator=g.user)
        flash("借出成功：《%s》→ %s" % (book["title"], reader["name"]), "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(url_for("circulation.desk", q=username))


@bp.route("/borrow/<int:book_id>", methods=("POST",))
@login_required
def self_borrow(book_id):
    """读者在线自助借阅：任何登录用户都可为自己借书。"""
    db = get_db()
    try:
        record_id = borrow_book(db, book_id, g.user["id"], operator=g.user)
        book = db.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
        due = db.execute("SELECT due_date FROM borrow_records WHERE id = ?",
                         (record_id,)).fetchone()["due_date"]
        flash("借阅成功：《%s》，应还日期 %s" % (book["title"], due), "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("circulation.my_borrows"))


@bp.route("/return/<int:record_id>", methods=("POST",))
@login_required
def give_back(record_id):
    db = get_db()
    record = db.execute("SELECT * FROM borrow_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        flash("借阅记录不存在", "error")
        return redirect(request.referrer or url_for("circulation.desk"))
    if g.user["role"] not in ("librarian", "admin") and record["user_id"] != g.user["id"]:
        flash("只能归还本人的借阅记录", "error")
        return redirect(url_for("circulation.my_borrows"))
    try:
        days, amount = return_book(db, record_id, operator=g.user)
        if days:
            flash("归还成功，逾期 %d 天，产生罚款 %.2f 元" % (days, amount), "error")
        else:
            flash("归还成功", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("circulation.my_borrows"))


@bp.route("/renew/<int:record_id>", methods=("POST",))
@login_required
def renew(record_id):
    db = get_db()
    reader_only = g.user["role"] not in ("librarian", "admin")
    try:
        new_due = renew_book(db, record_id, user_id=g.user["id"] if reader_only else None,
                             operator=g.user)
        flash("续借成功，应还日期延至 %s" % new_due.isoformat(), "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("circulation.my_borrows"))


@bp.route("/my/borrows")
@login_required
def my_borrows():
    db = get_db()
    records = db.execute(
        "SELECT r.*, b.title, b.author, b.isbn FROM borrow_records r JOIN books b ON b.id = r.book_id "
        "WHERE r.user_id = ? ORDER BY r.status, r.due_date DESC",
        (g.user["id"],),
    ).fetchall()
    reservations = db.execute(
        "SELECT res.*, b.title, b.isbn FROM reservations res JOIN books b ON b.id = res.book_id "
        "WHERE res.user_id = ? ORDER BY res.id DESC",
        (g.user["id"],),
    ).fetchall()
    waiting = [r for r in records if r["status"] == "borrowed" and overdue_days(r) > 0]
    return render_template("circulation/my_borrows.html", records=records,
                           reservations=reservations, overdue=waiting)


@bp.route("/reserve/<int:book_id>", methods=("POST",))
@login_required
def reserve(book_id):
    db = get_db()
    try:
        reserve_book(db, book_id, g.user["id"])
        flash("预约成功，到馆后将按预约顺序通知", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("books.detail", book_id=book_id))


@bp.route("/reservations/<int:reservation_id>/cancel", methods=("POST",))
@login_required
def cancel(reservation_id):
    db = get_db()
    try:
        cancel_reservation(db, reservation_id,
                           None if g.user["role"] in ("librarian", "admin") else g.user["id"])
        log_action(db, g.user, "取消预约", "预约 #%d" % reservation_id, request.remote_addr or "")
        flash("预约已取消", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("circulation.my_borrows"))
