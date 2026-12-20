"""查询统计与 CSV 报表导出。"""
import csv
import io

from flask import Blueprint, Response, g, render_template, request

from .auth import login_required, role_required
from .db import get_db
from .services import today

bp = Blueprint("reports", __name__, url_prefix="/reports")


def _range():
    start = request.args.get("start") or today().replace(day=1).isoformat()
    end = request.args.get("end") or today().isoformat()
    return start, end


def _stats(db, start, end):
    borrows = db.execute(
        "SELECT COUNT(*) AS c FROM borrow_records WHERE borrow_date BETWEEN ? AND ?",
        (start, end)).fetchone()["c"]
    returns = db.execute(
        "SELECT COUNT(*) AS c FROM borrow_records WHERE return_date BETWEEN ? AND ?",
        (start, end)).fetchone()["c"]
    readers = db.execute(
        "SELECT COUNT(DISTINCT user_id) AS c FROM borrow_records WHERE borrow_date BETWEEN ? AND ?",
        (start, end)).fetchone()["c"]
    fine_sum = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM fines WHERE substr(created_at, 1, 10) BETWEEN ? AND ?",
        (start, end)).fetchone()["s"]
    top_books = db.execute(
        "SELECT b.id, b.title, b.author, b.isbn, COUNT(*) AS times FROM borrow_records r "
        "JOIN books b ON b.id = r.book_id WHERE r.borrow_date BETWEEN ? AND ? "
        "GROUP BY b.id ORDER BY times DESC, b.title LIMIT 10",
        (start, end)).fetchall()
    top_readers = db.execute(
        "SELECT u.id, u.name, u.username, u.role, COUNT(*) AS times FROM borrow_records r "
        "JOIN users u ON u.id = r.user_id WHERE r.borrow_date BETWEEN ? AND ? "
        "GROUP BY u.id ORDER BY times DESC, u.username LIMIT 10",
        (start, end)).fetchall()
    inventory = db.execute(
        "SELECT COALESCE(NULLIF(category, ''), '未分类') AS category, COUNT(*) AS titles, "
        "COALESCE(SUM(total), 0) AS copies, COALESCE(SUM(available), 0) AS available "
        "FROM books GROUP BY COALESCE(NULLIF(category, ''), '未分类') ORDER BY copies DESC"
    ).fetchall()
    fines_by_status = db.execute(
        "SELECT status, COUNT(*) AS c, COALESCE(SUM(amount), 0) AS s FROM fines "
        "WHERE substr(created_at, 1, 10) BETWEEN ? AND ? GROUP BY status",
        (start, end)).fetchall()
    daily = db.execute(
        "SELECT borrow_date AS day, COUNT(*) AS c FROM borrow_records "
        "WHERE borrow_date BETWEEN ? AND ? GROUP BY borrow_date ORDER BY borrow_date",
        (start, end)).fetchall()
    return {
        "borrows": borrows, "returns": returns, "readers": readers, "fine_sum": fine_sum,
        "top_books": top_books, "top_readers": top_readers, "inventory": inventory,
        "fines_by_status": fines_by_status, "daily": daily,
    }


@bp.route("/")
@role_required("librarian", "admin")
def index():
    db = get_db()
    start, end = _range()
    return render_template("reports/index.html", start=start, end=end,
                           data=_stats(db, start, end))


@bp.route("/export")
@role_required("librarian", "admin")
def export():
    db = get_db()
    kind = request.args.get("type", "borrows")
    start, end = _range()

    if kind == "borrows":
        header = ["借阅编号", "ISBN", "书名", "读者账号", "读者姓名", "借出日期", "应还日期", "归还日期", "状态", "续借次数"]
        rows = db.execute(
            "SELECT r.id, b.isbn, b.title, u.username, u.name, r.borrow_date, r.due_date, "
            "r.return_date, r.status, r.renew_count FROM borrow_records r "
            "JOIN books b ON b.id = r.book_id JOIN users u ON u.id = r.user_id "
            "WHERE r.borrow_date BETWEEN ? AND ? ORDER BY r.id",
            (start, end),
        ).fetchall()
        data = [header] + [[row[0], row[1], row[2], row[3], row[4], row[5], row[6],
                            row[7] or "", "借阅中" if row[8] == "borrowed" else "已归还", row[9]]
                           for row in rows]
    elif kind == "fines":
        header = ["罚款编号", "读者账号", "读者姓名", "书名", "逾期天数", "金额", "状态", "产生时间", "处理时间", "减免理由"]
        rows = db.execute(
            "SELECT f.id, u.username, u.name, b.title, f.days, f.amount, f.status, "
            "f.created_at, f.handled_at, f.remark FROM fines f JOIN users u ON u.id = f.user_id "
            "JOIN borrow_records r ON r.id = f.record_id JOIN books b ON b.id = r.book_id "
            "WHERE substr(f.created_at, 1, 10) BETWEEN ? AND ? ORDER BY f.id",
            (start, end),
        ).fetchall()
        text = {"unpaid": "待缴纳", "paid": "已缴纳", "waived": "已减免"}
        data = [header] + [[row[0], row[1], row[2], row[3], row[4], "%.2f" % row[5],
                            text.get(row[6], row[6]), row[7], row[8] or "", row[9] or ""]
                           for row in rows]
    elif kind == "inventory":
        header = ["ISBN", "书名", "作者", "出版社", "分类", "馆藏位置", "总册数", "可借册数", "状态"]
        rows = db.execute("SELECT * FROM books ORDER BY id").fetchall()
        data = [header] + [[r["isbn"], r["title"], r["author"], r["publisher"], r["category"],
                            r["location"], r["total"], r["available"],
                            "在架" if r["status"] == "on_shelf" else "已下架"] for r in rows]
    elif kind == "rank":
        header = ["排名", "书名", "作者", "ISBN", "借阅次数"]
        rows = db.execute(
            "SELECT b.title, b.author, b.isbn, COUNT(*) AS times FROM borrow_records r "
            "JOIN books b ON b.id = r.book_id WHERE r.borrow_date BETWEEN ? AND ? "
            "GROUP BY b.id ORDER BY times DESC", (start, end)).fetchall()
        data = [header] + [[i + 1, row[0], row[1], row[2], row[3]] for i, row in enumerate(rows)]
    else:
        return Response("未知的报表类型", status=400, mimetype="text/plain")

    buf = io.StringIO()
    buf.write("\ufeff")  # BOM，保证 Excel 打开中文不乱码
    writer = csv.writer(buf)
    writer.writerows(data)
    filename = "report_%s_%s_%s.csv" % (kind, start, end)
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=%s" % filename},
    )
