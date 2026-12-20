"""图书管理：检索、详情、新增、编辑、上下架。"""
from datetime import date

from flask import (Blueprint, flash, g, redirect, render_template, request,
                   url_for)

from .auth import login_required, role_required
from .db import get_db
from .services import ServiceError, log_action

bp = Blueprint("books", __name__, url_prefix="/books")

PER_PAGE = 10


def _categories(db):
    rows = db.execute(
        "SELECT DISTINCT category FROM books WHERE category IS NOT NULL AND category <> '' ORDER BY category"
    ).fetchall()
    return [r["category"] for r in rows]


@bp.route("/")
@login_required
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()
    shelf = request.args.get("shelf", "all")
    only_available = request.args.get("available") == "1"
    page = max(1, request.args.get("page", type=int) or 1)

    where, params = ["1=1"], []
    if q:
        where.append("(isbn LIKE ? OR title LIKE ? OR author LIKE ? OR publisher LIKE ?)")
        params += ["%" + q + "%"] * 4
    if category:
        where.append("category = ?")
        params.append(category)
    if shelf in ("on_shelf", "off_shelf"):
        where.append("status = ?")
        params.append(shelf)
    if only_available:
        where.append("available > 0 AND status = 'on_shelf'")
    clause = " AND ".join(where)

    total = db.execute("SELECT COUNT(*) AS c FROM books WHERE " + clause, params).fetchone()["c"]
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages)
    books = db.execute(
        "SELECT * FROM books WHERE " + clause + " ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, (page - 1) * PER_PAGE],
    ).fetchall()

    my_reservations = {r["book_id"]: r for r in db.execute(
        "SELECT * FROM reservations WHERE user_id = ? AND status IN ('waiting', 'ready')",
        (g.user["id"],)).fetchall()}

    return render_template(
        "books/list.html", books=books, categories=_categories(db), q=q,
        category=category, shelf=shelf, only_available=only_available,
        page=page, pages=pages, total=total, my_reservations=my_reservations,
    )


@bp.route("/<int:book_id>")
@login_required
def detail(book_id):
    db = get_db()
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        flash("图书不存在", "error")
        return redirect(url_for("books.index"))
    current = db.execute(
        "SELECT r.*, u.name AS reader_name, u.username AS reader_username FROM borrow_records r "
        "JOIN users u ON u.id = r.user_id WHERE r.book_id = ? AND r.status = 'borrowed' ORDER BY r.due_date",
        (book_id,),
    ).fetchall()
    history = db.execute(
        "SELECT r.*, u.name AS reader_name FROM borrow_records r JOIN users u ON u.id = r.user_id "
        "WHERE r.book_id = ? AND r.status = 'returned' ORDER BY r.return_date DESC LIMIT 10",
        (book_id,),
    ).fetchall()
    queue = db.execute(
        "SELECT res.*, u.name AS reader_name FROM reservations res JOIN users u ON u.id = res.user_id "
        "WHERE res.book_id = ? AND res.status IN ('waiting', 'ready') ORDER BY res.id",
        (book_id,),
    ).fetchall()
    mine = db.execute(
        "SELECT * FROM reservations WHERE book_id = ? AND user_id = ? AND status IN ('waiting', 'ready')",
        (book_id, g.user["id"]),
    ).fetchone()
    return render_template(
        "books/detail.html", book=book, current=current, history=history,
        queue=queue, mine=mine,
    )


def _form_data():
    return {
        "isbn": request.form.get("isbn", "").strip(),
        "title": request.form.get("title", "").strip(),
        "author": request.form.get("author", "").strip(),
        "publisher": request.form.get("publisher", "").strip(),
        "pub_date": request.form.get("pub_date", "").strip(),
        "category": request.form.get("category", "").strip(),
        "location": request.form.get("location", "").strip(),
        "total": request.form.get("total", type=int) or 0,
    }


def _validate(data):
    if not data["isbn"] or not data["title"] or not data["author"]:
        raise ServiceError("ISBN、书名、作者为必填项")
    if data["total"] < 1:
        raise ServiceError("总册数至少为 1")
    if data["pub_date"]:
        try:
            date.fromisoformat(data["pub_date"])
        except ValueError:
            raise ServiceError("出版日期格式应为 YYYY-MM-DD")


@bp.route("/new", methods=("GET", "POST"))
@role_required("librarian", "admin")
def create():
    if request.method == "POST":
        data = _form_data()
        db = get_db()
        try:
            _validate(data)
            if db.execute("SELECT 1 FROM books WHERE isbn = ?", (data["isbn"],)).fetchone():
                raise ServiceError("该 ISBN 已存在")
            db.execute(
                "INSERT INTO books (isbn, title, author, publisher, pub_date, category, location, "
                "total, available, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'on_shelf', "
                "datetime('now', 'localtime'))",
                (data["isbn"], data["title"], data["author"], data["publisher"], data["pub_date"],
                 data["category"], data["location"], data["total"], data["total"]),
            )
            db.commit()
            log_action(db, g.user, "新增图书", "《%s》ISBN %s" % (data["title"], data["isbn"]),
                       request.remote_addr or "")
            flash("图书已入库", "success")
            return redirect(url_for("books.index"))
        except ServiceError as exc:
            flash(str(exc), "error")
            return render_template("books/form.html", book=data, mode="new")
    return render_template("books/form.html", book=None, mode="new")


@bp.route("/<int:book_id>/edit", methods=("GET", "POST"))
@role_required("librarian", "admin")
def edit(book_id):
    db = get_db()
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        flash("图书不存在", "error")
        return redirect(url_for("books.index"))

    if request.method == "POST":
        data = _form_data()
        borrowed = db.execute(
            "SELECT COUNT(*) AS c FROM borrow_records WHERE book_id = ? AND status = 'borrowed'",
            (book_id,)).fetchone()["c"]
        try:
            _validate(data)
            if data["total"] < borrowed:
                raise ServiceError("总册数不能小于当前在借册数（%d 册）" % borrowed)
            if db.execute("SELECT 1 FROM books WHERE isbn = ? AND id <> ?",
                          (data["isbn"], book_id)).fetchone():
                raise ServiceError("该 ISBN 已被其他图书使用")
            db.execute(
                "UPDATE books SET isbn = ?, title = ?, author = ?, publisher = ?, pub_date = ?, "
                "category = ?, location = ?, total = ?, available = ? WHERE id = ?",
                (data["isbn"], data["title"], data["author"], data["publisher"], data["pub_date"],
                 data["category"], data["location"], data["total"], data["total"] - borrowed, book_id),
            )
            db.commit()
            log_action(db, g.user, "修改图书", "《%s》" % data["title"], request.remote_addr or "")
            flash("图书信息已更新", "success")
            return redirect(url_for("books.detail", book_id=book_id))
        except ServiceError as exc:
            flash(str(exc), "error")
            return render_template("books/form.html", book=data, mode="edit", book_id=book_id)
    return render_template("books/form.html", book=book, mode="edit", book_id=book_id)


@bp.route("/<int:book_id>/toggle", methods=("POST",))
@role_required("librarian", "admin")
def toggle(book_id):
    db = get_db()
    book = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        flash("图书不存在", "error")
        return redirect(url_for("books.index"))
    new_status = "off_shelf" if book["status"] == "on_shelf" else "on_shelf"
    db.execute("UPDATE books SET status = ? WHERE id = ?", (new_status, book_id))
    db.commit()
    log_action(db, g.user, "上架图书" if new_status == "on_shelf" else "下架图书",
               "《%s》" % book["title"], request.remote_addr or "")
    flash("已%s《%s》" % ("上架" if new_status == "on_shelf" else "下架", book["title"]), "success")
    return redirect(request.referrer or url_for("books.index"))
