"""登录、注册、注销与权限装饰器。"""
import functools

from flask import (Blueprint, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .services import log_action

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_logged_in_user():
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = get_db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if g.user is None:
            session.clear()


def login_required(view):
    @functools.wraps(view)
    def wrapped(**kwargs):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(**kwargs)

    return wrapped


def role_required(*roles):
    """限制只有指定角色可访问。"""
    def decorator(view):
        @functools.wraps(view)
        def wrapped(**kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            if g.user["role"] not in roles:
                flash("当前账号无权访问该功能", "error")
                return redirect(url_for("main.index"))
            return view(**kwargs)

        return wrapped

    return decorator


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("用户名或密码错误", "error")
        elif user["status"] == "inactive":
            flash("账号已注销，无法登录", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            log_action(db, user, "登录系统", "角色：%s" % user["role"], request.remote_addr or "")
            flash("欢迎回来，%s" % user["name"], "success")
            nxt = request.args.get("next")
            return redirect(nxt or url_for("main.index"))
    return render_template("login.html")


@bp.route("/register", methods=("GET", "POST"))
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()

        error = None
        if not username or not name:
            error = "用户名和姓名不能为空"
        elif len(password) < 6:
            error = "密码至少 6 位"
        elif password != confirm:
            error = "两次输入的密码不一致"

        db = get_db()
        if error is None and db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            error = "用户名已被占用"

        if error:
            flash(error, "error")
        else:
            db.execute(
                "INSERT INTO users (username, password_hash, name, role, status, phone, email, created_at) "
                "VALUES (?, ?, ?, 'student', 'active', ?, ?, datetime('now', 'localtime'))",
                (username, generate_password_hash(password), name, phone, email),
            )
            db.commit()
            flash("注册成功，请登录", "success")
            return redirect(url_for("auth.login"))
    return render_template("register.html")


@bp.route("/logout")
def logout():
    session.clear()
    flash("已退出登录", "success")
    return redirect(url_for("auth.login"))


@bp.route("/profile", methods=("GET", "POST"))
@login_required
def profile():
    """读者自助修改资料与密码。"""
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        old_password = request.form.get("old_password", "")
        new_password = request.form.get("new_password", "")

        if not name:
            flash("姓名不能为空", "error")
        elif new_password:
            if not check_password_hash(g.user["password_hash"], old_password):
                flash("原密码不正确", "error")
            elif len(new_password) < 6:
                flash("新密码至少 6 位", "error")
            else:
                db.execute("UPDATE users SET name = ?, phone = ?, email = ?, password_hash = ? "
                           "WHERE id = ?",
                           (name, phone, email, generate_password_hash(new_password), g.user["id"]))
                db.commit()
                log_action(db, g.user, "修改个人资料", "含密码变更", request.remote_addr or "")
                flash("资料已更新，密码已修改", "success")
                return redirect(url_for("auth.profile"))
        else:
            db.execute("UPDATE users SET name = ?, phone = ?, email = ? WHERE id = ?",
                       (name, phone, email, g.user["id"]))
            db.commit()
            log_action(db, g.user, "修改个人资料", "联系方式更新", request.remote_addr or "")
            flash("资料已更新", "success")
            return redirect(url_for("auth.profile"))
    return render_template("profile.html")
