"""首页仪表盘：按角色展示不同概览。"""
from flask import Blueprint, g, render_template

from .auth import login_required
from .db import get_db
from .services import overdue_days, setting_float, today

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def index():
    db = get_db()
    stats = {
        "titles": db.execute("SELECT COUNT(*) AS c FROM books").fetchone()["c"],
        "copies": db.execute("SELECT COALESCE(SUM(total), 0) AS c FROM books").fetchone()["c"],
        "available": db.execute("SELECT COALESCE(SUM(available), 0) AS c FROM books").fetchone()["c"],
        "borrowing": db.execute(
            "SELECT COUNT(*) AS c FROM borrow_records WHERE status = 'borrowed'").fetchone()["c"],
        "overdue": db.execute(
            "SELECT COUNT(*) AS c FROM borrow_records WHERE status = 'borrowed' AND due_date < ?",
            (today().isoformat(),)).fetchone()["c"],
        "readers": db.execute(
            "SELECT COUNT(*) AS c FROM users WHERE role IN ('student', 'teacher') AND status = 'active'"
        ).fetchone()["c"],
        "unpaid": db.execute(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM fines WHERE status = 'unpaid'").fetchone()["s"],
    }

    if g.user["role"] in ("librarian", "admin"):
        recent = db.execute(
            "SELECT r.*, b.title, b.isbn, u.name AS reader_name, u.username AS reader_username "
            "FROM borrow_records r JOIN books b ON b.id = r.book_id JOIN users u ON u.id = r.user_id "
            "ORDER BY r.id DESC LIMIT 8"
        ).fetchall()
        logs = db.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 8").fetchall()
        return render_template("dashboard.html", stats=stats, recent=recent, logs=logs, staff=True)

    records = db.execute(
        "SELECT r.*, b.title, b.author FROM borrow_records r JOIN books b ON b.id = r.book_id "
        "WHERE r.user_id = ? AND r.status = 'borrowed' ORDER BY r.due_date",
        (g.user["id"],),
    ).fetchall()
    my_fines = db.execute(
        "SELECT f.*, b.title FROM fines f JOIN borrow_records r ON r.id = f.record_id "
        "JOIN books b ON b.id = r.book_id WHERE f.user_id = ? AND f.status = 'unpaid' ORDER BY f.id DESC",
        (g.user["id"],),
    ).fetchall()
    reservations = db.execute(
        "SELECT res.*, b.title FROM reservations res JOIN books b ON b.id = res.book_id "
        "WHERE res.user_id = ? AND res.status IN ('waiting', 'ready') ORDER BY res.id DESC",
        (g.user["id"],),
    ).fetchall()
    overdue = [r for r in records if overdue_days(r) > 0]
    return render_template(
        "dashboard.html", stats=stats, records=records, my_fines=my_fines,
        reservations=reservations, overdue=overdue, rate=setting_float(db, "fine_per_day", 0.5),
        my_unpaid=sum(f["amount"] for f in my_fines), staff=False,
    )
