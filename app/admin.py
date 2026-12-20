"""系统管理：用户、参数、操作日志、数据备份与恢复。"""
import os
import shutil
from datetime import datetime

from flask import (Blueprint, current_app, flash, g, redirect,
                   render_template, request, send_from_directory, url_for)
from werkzeug.security import generate_password_hash

from .auth import role_required
from .db import get_db
from .services import (ROLE_TEXT, ServiceError, log_action, now_text,
                       set_setting, setting)

bp = Blueprint("admin", __name__, url_prefix="/admin")

PARAM_KEYS = [
    ("library_name", "图书馆名称", "text"),
    ("fine_per_day", "逾期罚款标准（元/天）", "float"),
    ("max_unpaid_fines", "未缴罚款限额（元，超过则禁止借书）", "float"),
    ("max_renew", "最大续借次数", "int"),
    ("renew_days", "每次续借天数", "int"),
    ("limit_student", "学生借阅上限（册）", "int"),
    ("days_student", "学生借阅期限（天）", "int"),
    ("limit_teacher", "教师借阅上限（册）", "int"),
    ("days_teacher", "教师借阅期限（天）", "int"),
    ("limit_librarian", "馆员借阅上限（册）", "int"),
    ("days_librarian", "馆员借阅期限（天）", "int"),
    ("limit_admin", "管理员借阅上限（册）", "int"),
    ("days_admin", "管理员借阅期限（天）", "int"),
]


@bp.route("/users")
@role_required("librarian", "admin")
def users():
    db = get_db()
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "").strip()
    status = request.args.get("status", "").strip()
    where, params = ["1=1"], []
    if q:
        where.append("(username LIKE ? OR name LIKE ? OR email LIKE ?)")
        params += ["%" + q + "%"] * 3
    if role in ROLE_TEXT:
        where.append("role = ?")
        params.append(role)
    if status in ("active", "lost", "inactive"):
        where.append("status = ?")
        params.append(status)
    rows = db.execute(
        "SELECT u.*, (SELECT COUNT(*) FROM borrow_records r WHERE r.user_id = u.id AND r.status = 'borrowed') "
        "AS borrowing FROM users u WHERE " + " AND ".join(where) + " ORDER BY u.id",
        params,
    ).fetchall()
    return render_template("admin/users.html", users=rows, q=q, role=role, status=status)


@bp.route("/users/<int:user_id>/status", methods=("POST",))
@role_required("librarian", "admin")
def change_status(user_id):
    db = get_db()
    new_status = request.form.get("status", "")
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        flash("用户不存在", "error")
        return redirect(url_for("admin.users"))
    if new_status not in ("active", "lost", "inactive"):
        flash("无效的状态", "error")
        return redirect(url_for("admin.users"))
    if user["id"] == g.user["id"]:
        flash("不能修改自己的账号状态", "error")
        return redirect(url_for("admin.users"))
    db.execute("UPDATE users SET status = ? WHERE id = ?", (new_status, user_id))
    db.commit()
    log_action(db, g.user, "修改读者状态",
               "%s：%s → %s" % (user["username"], user["status"], new_status), request.remote_addr or "")
    flash("已将 %s 的状态改为“%s”" % (user["name"], {"active": "正常", "lost": "已挂失",
                                                     "inactive": "已注销"}[new_status]), "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/new", methods=("POST",))
@role_required("admin")
def create_user():
    db = get_db()
    username = request.form.get("username", "").strip()
    name = request.form.get("name", "").strip()
    password = request.form.get("password", "")
    role = request.form.get("role", "librarian")
    if role not in ("student", "teacher", "librarian", "admin"):
        flash("无效的角色", "error")
        return redirect(url_for("admin.users"))
    if not username or not name or len(password) < 6:
        flash("账号、姓名必填，密码至少 6 位", "error")
        return redirect(url_for("admin.users"))
    if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        flash("账号已存在", "error")
        return redirect(url_for("admin.users"))
    db.execute(
        "INSERT INTO users (username, password_hash, name, role, status, created_at) "
        "VALUES (?, ?, ?, ?, 'active', ?)",
        (username, generate_password_hash(password), name, role, now_text()),
    )
    db.commit()
    log_action(db, g.user, "新增用户", "%s（%s）" % (username, ROLE_TEXT[role]), request.remote_addr or "")
    flash("用户已创建", "success")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/role", methods=("POST",))
@role_required("admin")
def change_role(user_id):
    db = get_db()
    role = request.form.get("role", "")
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None or role not in ROLE_TEXT:
        flash("参数无效", "error")
        return redirect(url_for("admin.users"))
    if user["id"] == g.user["id"]:
        flash("不能修改自己的角色", "error")
        return redirect(url_for("admin.users"))
    db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
    db.commit()
    log_action(db, g.user, "调整角色", "%s：%s → %s" % (user["username"], user["role"], role),
               request.remote_addr or "")
    flash("角色已更新", "success")
    return redirect(url_for("admin.users"))


@bp.route("/settings", methods=("GET", "POST"))
@role_required("admin")
def settings():
    db = get_db()
    if request.method == "POST":
        try:
            for key, label, kind in PARAM_KEYS:
                raw = request.form.get(key, "").strip()
                if kind == "text":
                    if not raw:
                        raise ServiceError("%s 不能为空" % label)
                    set_setting(db, key, raw)
                else:
                    value = float(raw) if kind == "float" else int(raw)
                    if value < 0:
                        raise ServiceError("%s 不能为负数" % label)
                    set_setting(db, key, value)
            db.commit()
            log_action(db, g.user, "修改系统参数", "借阅与罚款参数更新", request.remote_addr or "")
            flash("参数已保存", "success")
        except (ServiceError, ValueError):
            db.rollback()
            flash("参数格式不正确，请检查后重试", "error")
        return redirect(url_for("admin.settings"))
    values = {key: setting(db, key, "") for key, _, _ in PARAM_KEYS}
    return render_template("admin/settings.html", params=PARAM_KEYS, values=values)


@bp.route("/logs")
@role_required("admin")
def logs():
    db = get_db()
    q = request.args.get("q", "").strip()
    where, params = ["1=1"], []
    if q:
        where.append("(username LIKE ? OR action LIKE ? OR detail LIKE ?)")
        params += ["%" + q + "%"] * 3
    rows = db.execute(
        "SELECT * FROM logs WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 300", params
    ).fetchall()
    return render_template("admin/logs.html", logs=rows, q=q)


@bp.route("/backup")
@role_required("admin")
def backup():
    files = []
    for name in sorted(os.listdir(current_app.config["BACKUP_DIR"]), reverse=True):
        path = os.path.join(current_app.config["BACKUP_DIR"], name)
        if os.path.isfile(path):
            stat = os.stat(path)
            files.append({
                "name": name,
                "size": "%.1f KB" % (stat.st_size / 1024),
                "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    return render_template("admin/backup.html", files=files,
                           db_path=current_app.config["DATABASE"])


@bp.route("/backup/create", methods=("POST",))
@role_required("admin")
def backup_create():
    db = get_db()
    db.commit()
    name = "library_%s.sqlite3" % datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(current_app.config["DATABASE"],
                 os.path.join(current_app.config["BACKUP_DIR"], name))
    log_action(db, g.user, "创建数据备份", name, request.remote_addr or "")
    flash("备份已创建：%s" % name, "success")
    return redirect(url_for("admin.backup"))


@bp.route("/backup/restore/<name>", methods=("POST",))
@role_required("admin")
def backup_restore(name):
    path = os.path.join(current_app.config["BACKUP_DIR"], name)
    if not os.path.isfile(path):
        flash("备份文件不存在", "error")
        return redirect(url_for("admin.backup"))
    db = get_db()
    db.close()
    g.pop("db", None)
    shutil.copy2(path, current_app.config["DATABASE"])
    flash("已从 %s 恢复数据" % name, "success")
    return redirect(url_for("admin.backup"))


@bp.route("/backup/download/<name>")
@role_required("admin")
def backup_download(name):
    return send_from_directory(current_app.config["BACKUP_DIR"], name, as_attachment=True)
