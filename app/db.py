"""数据库连接与初始化。"""
import sqlite3

import click
from flask import current_app, g


def get_db():
    """获取当前请求的 SQLite 连接（按请求缓存）。"""
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """按 schema.sql 建表（可重复执行）。"""
    db = get_db()
    with current_app.open_resource("schema.sql") as f:
        db.executescript(f.read().decode("utf-8"))
    db.commit()


@click.command("init-db")
def init_db_command():
    """重建空表并写入初始数据。"""
    init_db()
    from .seed import seed_data
    seed_data()
    click.echo("数据库已初始化。")


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
