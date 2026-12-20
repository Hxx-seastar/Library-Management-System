-- 图书管理系统数据库结构
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'student',   -- student / teacher / librarian / admin
    status        TEXT NOT NULL DEFAULT 'active',    -- active / lost / inactive
    phone         TEXT,
    email         TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    isbn        TEXT NOT NULL UNIQUE,
    title       TEXT NOT NULL,
    author      TEXT NOT NULL,
    publisher   TEXT,
    pub_date    TEXT,
    category    TEXT,
    location    TEXT,
    total       INTEGER NOT NULL DEFAULT 1,
    available   INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'on_shelf',    -- on_shelf / off_shelf
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS borrow_records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id     INTEGER NOT NULL REFERENCES books(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    borrow_date TEXT NOT NULL,
    due_date    TEXT NOT NULL,
    return_date TEXT,
    renew_count INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'borrowed',    -- borrowed / returned
    operator_id INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id   INTEGER NOT NULL REFERENCES borrow_records(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    days        INTEGER NOT NULL,
    amount      REAL NOT NULL,
    status      TEXT NOT NULL DEFAULT 'unpaid',      -- unpaid / paid / waived
    remark      TEXT,
    created_at  TEXT NOT NULL,
    handled_at  TEXT,
    handled_by  INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS reservations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id     INTEGER NOT NULL REFERENCES books(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    status      TEXT NOT NULL DEFAULT 'waiting',     -- waiting / ready / fulfilled / cancelled
    created_at  TEXT NOT NULL,
    ready_at    TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    username   TEXT,
    action     TEXT NOT NULL,
    detail     TEXT,
    ip         TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_borrow_user   ON borrow_records(user_id, status);
CREATE INDEX IF NOT EXISTS idx_borrow_book   ON borrow_records(book_id, status);
CREATE INDEX IF NOT EXISTS idx_fine_user     ON fines(user_id, status);
CREATE INDEX IF NOT EXISTS idx_reserve_book  ON reservations(book_id, status);
CREATE INDEX IF NOT EXISTS idx_log_time      ON logs(created_at);
