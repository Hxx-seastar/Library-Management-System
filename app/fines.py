"""逾期罚款：列表、缴纳登记、减免审批。"""
from flask import (Blueprint, flash, g, redirect, render_template, request,
                   url_for)

from .auth import login_required, role_required
from .db import get_db
from .services import (ServiceError, log_action, pay_fine, setting_float,
                       unsettled_amount, waive_fine)

bp = Blueprint("fines", __name__, url_prefix="/fines")


@bp.route("/")
@login_required
def index():
    db = get_db()
    staff = g.user["role"] in ("librarian", "admin")
    status = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()

    where, params = ["1=1"], []
    if not staff:
        where.append("f.user_id = ?")
        params.append(g.user["id"])
    if status in ("unpaid", "paid", "waived"):
        where.append("f.status = ?")
        params.append(status)
    if q and staff:
        where.append("(u.username LIKE ? OR u.name LIKE ? OR b.title LIKE ?)")
        params += ["%" + q + "%"] * 3
    clause = " AND ".join(where)

    rows = db.execute(
        "SELECT f.*, u.name AS reader_name, u.username AS reader_username, b.title, b.isbn, "
        "r.borrow_date, r.due_date, r.return_date FROM fines f "
        "JOIN users u ON u.id = f.user_id JOIN borrow_records r ON r.id = f.record_id "
        "JOIN books b ON b.id = r.book_id WHERE " + clause + " ORDER BY f.id DESC LIMIT 200",
        params,
    ).fetchall()

    summary = db.execute(
        "SELECT status, COUNT(*) AS c, COALESCE(SUM(amount), 0) AS s FROM fines "
        + ("WHERE user_id = ? " if not staff else "")
        + "GROUP BY status",
        (g.user["id"],) if not staff else (),
    ).fetchall()
    totals = {row["status"]: {"count": row["c"], "amount": row["s"]} for row in summary}
    return render_template(
        "fines/list.html", fines=rows, status=status, q=q, staff=staff,
        totals=totals, rate=setting_float(db, "fine_per_day", 0.5),
        my_unpaid=unsettled_amount(db, g.user["id"]),
    )


@bp.route("/<int:fine_id>/pay", methods=("POST",))
@login_required
def pay(fine_id):
    db = get_db()
    fine = db.execute("SELECT * FROM fines WHERE id = ?", (fine_id,)).fetchone()
    if fine is None:
        flash("罚款记录不存在", "error")
        return redirect(url_for("fines.index"))
    if g.user["role"] not in ("librarian", "admin") and fine["user_id"] != g.user["id"]:
        flash("只能缴纳本人的罚款", "error")
        return redirect(url_for("fines.index"))
    try:
        pay_fine(db, fine_id, operator=g.user)
        flash("罚款已缴纳登记", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("fines.index"))


@bp.route("/<int:fine_id>/waive", methods=("POST",))
@role_required("librarian", "admin")
def waive(fine_id):
    db = get_db()
    remark = request.form.get("remark", "").strip()
    try:
        waive_fine(db, fine_id, remark, operator=g.user)
        flash("罚款已减免", "success")
    except ServiceError as exc:
        flash(str(exc), "error")
    return redirect(request.referrer or url_for("fines.index"))
