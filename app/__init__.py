"""图书管理系统应用工厂。"""
import os

from flask import Flask

from . import db as db_module


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("LIBRARY_SECRET_KEY", "library-dev-secret"),
        DATABASE=os.path.join(app.instance_path, "library.sqlite3"),
        BACKUP_DIR=os.path.join(app.instance_path, "backups"),
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["BACKUP_DIR"], exist_ok=True)

    db_module.init_app(app)
    with app.app_context():
        db_module.init_db()
        from .seed import seed_data
        seed_data()

    from .auth import bp as auth_bp
    from .main import bp as main_bp
    from .books import bp as books_bp
    from .circulation import bp as circulation_bp
    from .fines import bp as fines_bp
    from .reports import bp as reports_bp
    from .admin import bp as admin_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(books_bp)
    app.register_blueprint(circulation_bp)
    app.register_blueprint(fines_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(admin_bp)

    app.jinja_env.filters["money"] = lambda v: "%.2f" % float(v or 0)
    from .services import overdue_days
    app.jinja_env.filters["overdue_days"] = overdue_days

    @app.context_processor
    def inject_globals():
        from .services import ROLE_TEXT, STATUS_TEXT, FINE_STATUS_TEXT, setting
        return {
            "role_text": ROLE_TEXT,
            "status_text": STATUS_TEXT,
            "fine_status_text": FINE_STATUS_TEXT,
            "library_name": setting(db_module.get_db(), "library_name", "星海大学图书馆"),
        }

    return app
