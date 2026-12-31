"""SQLite 落库：原始事件、群/成员 openid 映射、消息 id 索引、操作审计。"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    group_openid TEXT PRIMARY KEY,
    first_seen   INTEGER NOT NULL,
    last_seen    INTEGER NOT NULL,
    note         TEXT,
    title        TEXT
);
CREATE TABLE IF NOT EXISTS members (
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    union_openid  TEXT,
    nickname      TEXT,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    msg_count     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (group_openid, member_openid)
);
CREATE TABLE IF NOT EXISTS messages (
    message_id    TEXT PRIMARY KEY,
    group_openid  TEXT NOT NULL,
    member_openid TEXT,
    content       TEXT,
    created_at    INTEGER NOT NULL,
    recalled      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_group_time ON messages(group_openid, created_at DESC);
CREATE TABLE IF NOT EXISTS audit (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            INTEGER NOT NULL,
    action        TEXT NOT NULL,
    group_openid  TEXT,
    target_openid TEXT,
    payload       TEXT,
    ok            INTEGER NOT NULL,
    result        TEXT
);
CREATE TABLE IF NOT EXISTS raw_events (
    event_key     TEXT PRIMARY KEY,
    event_type    TEXT NOT NULL,
    group_openid  TEXT,
    payload       TEXT,
    received_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_events_type ON raw_events(event_type, received_at DESC);

CREATE TABLE IF NOT EXISTS rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    match_type  TEXT NOT NULL,              -- contains | regex
    pattern     TEXT NOT NULL,
    action      TEXT NOT NULL,              -- recall | mute | recall_mute
    params      TEXT NOT NULL DEFAULT '{}', -- {"minutes": 10}
    groups      TEXT NOT NULL DEFAULT '[]', -- 空数组 = 全部群
    active_hours TEXT NOT NULL DEFAULT '',  -- {"start":"23:00","end":"07:00","days":[0-6],"tz":"Asia/Shanghai"}；空 = 全天
    enabled     INTEGER NOT NULL DEFAULT 1,
    hits        INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL,
    last_hit_at INTEGER
);
CREATE TABLE IF NOT EXISTS disposals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id       INTEGER,
    group_openid  TEXT,
    member_openid TEXT,
    message_id    TEXT,
    action        TEXT,
    ok            INTEGER NOT NULL,
    result        TEXT,
    created_at    INTEGER NOT NULL,
    reviewed      INTEGER NOT NULL DEFAULT 0,
    reviewed_at   INTEGER,
    review_note   TEXT,
    mute_id       INTEGER,                  -- 关联的 mutes.id（直连撤销，避免同秒时间戳误伤）
    warning_id    INTEGER                   -- 关联的 warnings.id（直连冲销）
);
CREATE INDEX IF NOT EXISTS idx_disposals_time ON disposals(created_at DESC);
CREATE TABLE IF NOT EXISTS schedules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    cron        TEXT NOT NULL,              -- 5 段 cron：分 时 日 月 周
    text        TEXT NOT NULL,
    groups      TEXT NOT NULL DEFAULT '[]',
    enabled     INTEGER NOT NULL DEFAULT 1,
    last_run    INTEGER,
    next_run    INTEGER,
    last_result TEXT,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics_hourly (
    bucket       INTEGER NOT NULL,
    group_openid TEXT NOT NULL,
    messages     INTEGER NOT NULL,
    members      INTEGER NOT NULL,
    PRIMARY KEY (bucket, group_openid)
);
CREATE TABLE IF NOT EXISTS chat_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT,
    role          TEXT NOT NULL,
    content       TEXT NOT NULL,
    model         TEXT,
    kind          TEXT,
    scene         TEXT,
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_group ON chat_history(group_openid, id DESC);
CREATE TABLE IF NOT EXISTS chat_usage (
    day          TEXT NOT NULL,
    group_openid TEXT NOT NULL,
    calls        INTEGER NOT NULL DEFAULT 0,
    tokens       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, group_openid)
);
CREATE TABLE IF NOT EXISTS image_archive (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256        TEXT UNIQUE,
    url           TEXT NOT NULL,
    size          INTEGER,
    width         INTEGER,
    height        INTEGER,
    source        TEXT,
    group_openid  TEXT,
    member_openid TEXT,
    bed_id        TEXT,
    reused        INTEGER DEFAULT 0,
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_image_created ON image_archive(created_at);

CREATE TABLE IF NOT EXISTS warnings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    reason        TEXT,
    source        TEXT,                    -- rule / manual / ...
    message_id    TEXT,
    created_by    TEXT,
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_warnings_member ON warnings(group_openid, member_openid, created_at DESC);

CREATE TABLE IF NOT EXISTS verifications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    mode          TEXT NOT NULL DEFAULT 'code',   -- code | math | button
    code          TEXT NOT NULL,                 -- 4 位数字验证码 / 算式答案 或 按钮 token
    status        TEXT NOT NULL DEFAULT 'pending', -- pending/passed/kicked/exhausted/expired/send_failed/superseded/dry_run
    created_at    INTEGER NOT NULL,
    expires_at    INTEGER NOT NULL,
    done_at       INTEGER,
    attempts      INTEGER NOT NULL DEFAULT 0,    -- 答错次数
    reminded      INTEGER NOT NULL DEFAULT 0,    -- 是否已发倒计时提醒
    remind_at     INTEGER                        -- 提醒时间点（NULL=不提醒）
);
CREATE INDEX IF NOT EXISTS idx_verifications_due ON verifications(status, expires_at);

CREATE TABLE IF NOT EXISTS join_approvals (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    token            TEXT NOT NULL,               -- 按钮 data：ja:<hex>
    group_openid     TEXT NOT NULL,
    member_openid    TEXT NOT NULL,               -- 申请人
    join_request_id  TEXT,
    risk_tips        TEXT,
    is_bot           INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'pending', -- pending/approved/declined/expired/superseded/dry_run
    acted_by         TEXT,                        -- 点击按钮的管理员
    created_at       INTEGER NOT NULL,
    done_at          INTEGER
);
CREATE INDEX IF NOT EXISTS idx_join_approvals_token ON join_approvals(token, status);

CREATE TABLE IF NOT EXISTS shared_lists (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,               -- blacklist 共享黑名单 | whitelist 白名单豁免
    group_openid  TEXT NOT NULL DEFAULT '',    -- '' = 全部群
    member_openid TEXT NOT NULL,
    note          TEXT,
    created_by    TEXT,
    created_at    INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_shared_lists_uniq
    ON shared_lists(kind, group_openid, member_openid);
CREATE INDEX IF NOT EXISTS idx_shared_lists_lookup ON shared_lists(kind, member_openid);

CREATE TABLE IF NOT EXISTS checkins (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    day           TEXT NOT NULL,               -- YYYY-MM-DD（本地日期）
    streak        INTEGER NOT NULL DEFAULT 1, -- 连续签到天数
    points        INTEGER NOT NULL DEFAULT 1, -- 本次获得积分
    created_at    INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_checkins_uniq ON checkins(group_openid, member_openid, day);
CREATE INDEX IF NOT EXISTS idx_checkins_group_day ON checkins(group_openid, day);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS group_settings (
    group_openid TEXT PRIMARY KEY,
    auto_rules   INTEGER NOT NULL DEFAULT 1,
    note         TEXT,
    updated_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS mutes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    minutes       INTEGER NOT NULL,
    source        TEXT NOT NULL,              -- rule / vision / flood / manual
    expires_at    INTEGER NOT NULL,
    done          INTEGER NOT NULL DEFAULT 0, -- 0 待解禁 / 1 已解禁 / 2 已主动解除
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mutes_due ON mutes(done, expires_at);
CREATE TABLE IF NOT EXISTS appeals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_openid  TEXT NOT NULL,
    member_openid TEXT NOT NULL,
    disposal_id   INTEGER NOT NULL,          -- 被申诉的 disposals.id
    action        TEXT,                      -- 快照：原处置动作
    reason        TEXT NOT NULL,             -- 申诉理由
    status        TEXT NOT NULL DEFAULT 'open', -- open / accepted / rejected / ignored
    note          TEXT,                      -- 管理员结论（驳回理由等）
    handled_by    TEXT,                      -- 处理人（面板账号标识）
    handled_at    INTEGER,
    result        TEXT,                      -- 撤销执行明细（解禁/移出黑名单/标记误判）
    created_at    INTEGER NOT NULL,
    trace_id      INTEGER                    -- 关联的 action='appeal' 痕迹行 id
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_appeals_disposal ON appeals(disposal_id);
CREATE INDEX IF NOT EXISTS idx_appeals_status ON appeals(status, created_at DESC);
CREATE TABLE IF NOT EXISTS lexicon (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    word        TEXT NOT NULL,
    category    TEXT NOT NULL DEFAULT 'custom',   -- dirty 脏话 / ads 广告 / custom 自定义
    note        TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1,
    hits        INTEGER NOT NULL DEFAULT 0,
    last_hit_at INTEGER,
    created_at  INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lexicon_word ON lexicon(word COLLATE NOCASE);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            # WAL：读写并发不互相阻塞，Webhook 写入与 CLI 读取可同时进行
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            # 老库补列：群名不从事件推送，需要调用 info 接口后缓存
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(groups)").fetchall()]
            if "title" not in cols:
                conn.execute("ALTER TABLE groups ADD COLUMN title TEXT")
            ccols = [r["name"] for r in conn.execute("PRAGMA table_info(chat_history)").fetchall()]
            if "model" not in ccols:
                conn.execute("ALTER TABLE chat_history ADD COLUMN model TEXT")
            if "kind" not in ccols:
                conn.execute("ALTER TABLE chat_history ADD COLUMN kind TEXT")
            if "scene" not in ccols:
                conn.execute("ALTER TABLE chat_history ADD COLUMN scene TEXT")
            dcols = [r["name"] for r in conn.execute("PRAGMA table_info(disposals)").fetchall()]
            rcols = [r["name"] for r in conn.execute("PRAGMA table_info(rules)").fetchall()]
            if "active_hours" not in rcols:
                conn.execute("ALTER TABLE rules ADD COLUMN active_hours TEXT NOT NULL DEFAULT ''")
            if "mistaken" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN mistaken INTEGER NOT NULL DEFAULT 0")
            if "mistaken_at" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN mistaken_at INTEGER")
            if "reverted" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN reverted INTEGER NOT NULL DEFAULT 0")
            if "reviewed" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
            if "reviewed_at" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN reviewed_at INTEGER")
            if "review_note" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN review_note TEXT")
            if "mute_id" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN mute_id INTEGER")
            if "warning_id" not in dcols:
                conn.execute("ALTER TABLE disposals ADD COLUMN warning_id INTEGER")
            acols = [r["name"] for r in conn.execute("PRAGMA table_info(appeals)").fetchall()]
            if "trace_id" not in acols:
                conn.execute("ALTER TABLE appeals ADD COLUMN trace_id INTEGER")
            gcols = [r["name"] for r in conn.execute("PRAGMA table_info(group_settings)").fetchall()]
            if "policy" not in gcols:
                conn.execute("ALTER TABLE group_settings ADD COLUMN policy TEXT")
            vcols = [r["name"] for r in conn.execute("PRAGMA table_info(verifications)").fetchall()]
            if vcols:
                if "attempts" not in vcols:
                    conn.execute("ALTER TABLE verifications ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
                if "reminded" not in vcols:
                    conn.execute("ALTER TABLE verifications ADD COLUMN reminded INTEGER NOT NULL DEFAULT 0")
                if "remind_at" not in vcols:
                    conn.execute("ALTER TABLE verifications ADD COLUMN remind_at INTEGER")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------------- 写入 ----------------

    def touch_group(self, group_openid: str):
        now = int(time.time())
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO groups(group_openid, first_seen, last_seen) VALUES(?,?,?) "
                "ON CONFLICT(group_openid) DO UPDATE SET last_seen=excluded.last_seen",
                (group_openid, now, now))

    def touch_member(self, group_openid: str, member_openid: str,
                     union_openid: str | None = None, nickname: str | None = None):
        now = int(time.time())
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO members(group_openid, member_openid, union_openid, nickname, first_seen, last_seen, msg_count) "
                "VALUES(?,?,?,?,?,?,1) "
                "ON CONFLICT(group_openid, member_openid) DO UPDATE SET "
                "last_seen=excluded.last_seen, msg_count=msg_count+1, "
                "union_openid=COALESCE(excluded.union_openid, union_openid), "
                "nickname=COALESCE(excluded.nickname, nickname)",
                (group_openid, member_openid, union_openid, nickname, now, now))

    def add_message(self, message_id: str, group_openid: str, member_openid: str | None,
                    content: str | None, created_at: int | None = None):
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO messages(message_id, group_openid, member_openid, content, created_at) "
                "VALUES(?,?,?,?,?)",
                (message_id, group_openid, member_openid, content, created_at or int(time.time())))

    def mark_recalled(self, message_id: str):
        with self._conn() as conn:
            conn.execute("UPDATE messages SET recalled=1 WHERE message_id=?", (message_id,))

    def log_action(self, action: str, group_openid: str | None, target_openid: str | None,
                   payload: str, ok: bool, result: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO audit(ts, action, group_openid, target_openid, payload, ok, result) "
                "VALUES(?,?,?,?,?,?,?)",
                (int(time.time()), action, group_openid, target_openid, payload, int(ok), result))

    def record_event(self, event_key: str, event_type: str, group_openid: str | None,
                     payload: str) -> bool:
        """写原始事件，主键去重。True 表示首次收到（重推的返回 False）。"""
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO raw_events(event_key, event_type, group_openid, payload, received_at) "
                "VALUES(?,?,?,?,?)",
                (event_key, event_type, group_openid, payload, int(time.time())))
            return cur.rowcount > 0

    # ---------------- 查询 ----------------

    def set_group_title(self, group_openid: str, title: str):
        if not title:
            return
        with self._conn() as conn:
            conn.execute("UPDATE groups SET title=? WHERE group_openid=? AND "
                         "(title IS NULL OR title<>?)", (title, group_openid, title))

    def groups_missing_title(self, limit: int = 8) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT group_openid FROM groups WHERE title IS NULL OR title='' LIMIT ?",
                (limit,)).fetchall()
        return [r["group_openid"] for r in rows]

    def list_groups(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT g.group_openid, g.title, g.last_seen, "
                "(SELECT COUNT(*) FROM members m WHERE m.group_openid=g.group_openid) AS members, "
                "(SELECT COUNT(*) FROM messages x WHERE x.group_openid=g.group_openid) AS messages, "
                "COALESCE((SELECT s.auto_rules FROM group_settings s "
                "          WHERE s.group_openid=g.group_openid), 1) AS auto_rules "
                "FROM groups g ORDER BY g.last_seen DESC").fetchall()

    def list_members(self, group_openid: str, limit: int = 50) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT member_openid, nickname, union_openid, first_seen, last_seen, msg_count "
                "FROM members WHERE group_openid=? ORDER BY last_seen DESC LIMIT ?",
                (group_openid, limit)).fetchall()

    def find_members_by_nickname(self, group_openid: str, nickname: str, limit: int = 5) -> list[sqlite3.Row]:
        nick = (nickname or "").strip()
        if not nick:
            return []
        with self._conn() as conn:
            return conn.execute(
                "SELECT member_openid, nickname FROM members WHERE group_openid=? "
                "AND nickname=? COLLATE NOCASE LIMIT ?", (group_openid, nick, limit)).fetchall()

    def member_nickname(self, group_openid: str, member_openid: str) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT nickname FROM members WHERE group_openid=? AND member_openid=?",
                (group_openid, member_openid)).fetchone()
        return (row["nickname"] if row and row["nickname"] else "")

    def last_message(self, group_openid: str, only_active: bool = True) -> sqlite3.Row | None:
        sql = "SELECT * FROM messages WHERE group_openid=?"
        if only_active:
            sql += " AND recalled=0"
        sql += " ORDER BY created_at DESC LIMIT 1"
        with self._conn() as conn:
            return conn.execute(sql, (group_openid,)).fetchone()

    def recent_audit(self, limit: int = 20) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def recent_events(self, limit: int = 20, event_type: str | None = None) -> list[sqlite3.Row]:
        sql = "SELECT event_type, group_openid, received_at, payload FROM raw_events"
        args: tuple = ()
        if event_type:
            sql += " WHERE event_type=?"
            args = (event_type,)
        sql += " ORDER BY received_at DESC LIMIT ?"
        with self._conn() as conn:
            return conn.execute(sql, args + (limit,)).fetchall()

    def event_types(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT event_type, COUNT(*) AS n, MAX(received_at) AS last_at "
                "FROM raw_events GROUP BY event_type ORDER BY n DESC").fetchall()

    def all_raw_events(self) -> list[sqlite3.Row]:
        """全量原始事件，供 reindex 重放（代码补了处理逻辑后回填索引）。"""
        with self._conn() as conn:
            return conn.execute(
                "SELECT event_type, payload FROM raw_events ORDER BY received_at").fetchall()

    # ---------------- 规则 ----------------

    def list_rules(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM rules"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id DESC"
        with self._conn() as conn:
            return conn.execute(sql).fetchall()

    def add_rule(self, name: str, match_type: str, pattern: str, action: str,
                 params: str = "{}", groups: str = "[]", enabled: bool = True,
                 active_hours: str = "") -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO rules(name, match_type, pattern, action, params, groups, active_hours, "
                "enabled, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (name, match_type, pattern, action, params, groups, active_hours or "",
                 int(enabled), int(time.time())))
            return int(cur.lastrowid)

    def update_rule(self, rule_id: int, name: str, match_type: str, pattern: str,
                    action: str, params: str, groups: str, active_hours: str = ""):
        with self._conn() as conn:
            conn.execute(
                "UPDATE rules SET name=?, match_type=?, pattern=?, action=?, params=?, groups=?, "
                "active_hours=? WHERE id=?",
                (name, match_type, pattern, action, params, groups, active_hours or "", rule_id))

    def get_rule(self, rule_id: int) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM rules WHERE id=?", (int(rule_id),)).fetchone()

    def set_rule_enabled(self, rule_id: int, enabled: bool):
        with self._conn() as conn:
            conn.execute("UPDATE rules SET enabled=? WHERE id=?", (int(enabled), rule_id))

    def delete_rule(self, rule_id: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM rules WHERE id=?", (rule_id,))

    def bump_rule(self, rule_id: int):
        with self._conn() as conn:
            conn.execute("UPDATE rules SET hits=hits+1, last_hit_at=? WHERE id=?",
                         (int(time.time()), rule_id))

    def log_disposal(self, rule_id: int | None, group_openid: str, member_openid: str | None,
                     message_id: str | None, action: str, ok: bool, result: str,
                     mute_id: int | None = None, warning_id: int | None = None) -> int:
        """写处置记录；mute_id / warning_id 把处置与实际禁言/警告行直连，
        撤销时只动关联的那一行，不靠时间戳猜测（同秒边界会误伤后续处罚）。"""
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO disposals(rule_id, group_openid, member_openid, message_id, action, ok, result, "
                "created_at, mute_id, warning_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (rule_id, group_openid, member_openid, message_id, action, int(ok), result,
                 int(time.time()), mute_id, warning_id))
            return int(cur.lastrowid)

    def link_disposal(self, did: int, mute_id: int | None = None, warning_id: int | None = None):
        """处置行已先写、禁言/警告后落库时回填关联 id（warnings 阶梯处罚场景）。"""
        sets, args = [], []
        if mute_id:
            sets.append("mute_id=?"); args.append(int(mute_id))
        if warning_id:
            sets.append("warning_id=?"); args.append(int(warning_id))
        if not sets:
            return
        with self._conn() as conn:
            conn.execute(f"UPDATE disposals SET {', '.join(sets)} WHERE id=?", (*args, int(did)))

    def mute_is_pending(self, mute_id: int) -> bool:
        """该禁言记录是否仍未到期/未解除。"""
        with self._conn() as conn:
            row = conn.execute("SELECT 1 FROM mutes WHERE id=? AND done=0",
                               (int(mute_id),)).fetchone()
        return bool(row)

    def pending_mutes_after(self, group_openid: str, member_openid: str,
                            mute_id: int) -> list[sqlite3.Row]:
        """该成员在 `mute_id` 之后新增、且仍待解禁的记录（用于判断能否安全解禁）。

        平台只能按「群 + 成员」解禁，无法只解某一条；存在更新的待解禁记录时必须放弃解禁，
        否则会连带解除管理员后来施加的处罚。
        """
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM mutes WHERE group_openid=? AND member_openid=? AND done=0 AND id>? "
                "ORDER BY id",
                (group_openid, member_openid, int(mute_id))).fetchall()

    def clear_mute_by_id(self, mute_id: int) -> bool:
        """只清指定 mutes 行（直连 id 优先，绝不影响其他禁言）。"""
        with self._conn() as conn:
            cur = conn.execute("UPDATE mutes SET done=2 WHERE id=? AND done=0", (int(mute_id),))
            return cur.rowcount > 0

    def void_warning_by_id(self, warning_id: int) -> bool:
        """只删指定 warnings 行（直连 id 优先）。"""
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM warnings WHERE id=?", (int(warning_id),))
            return cur.rowcount > 0

    def recent_disposals(self, limit: int = 50) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT d.*, mb.nickname FROM disposals d "
                "LEFT JOIN members mb ON mb.group_openid = d.group_openid "
                "AND mb.member_openid = d.member_openid "
                "ORDER BY d.id DESC LIMIT ?", (limit,)).fetchall()

    # ---------------- 定时任务 ----------------

    def list_schedules(self) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM schedules ORDER BY id DESC").fetchall()

    def add_schedule(self, name: str, cron: str, text: str, groups: str = "[]",
                     enabled: bool = True) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO schedules(name, cron, text, groups, enabled, created_at) VALUES(?,?,?,?,?,?)",
                (name, cron, text, groups, int(enabled), int(time.time())))
            return int(cur.lastrowid)

    def set_schedule_enabled(self, sid: int, enabled: bool):
        with self._conn() as conn:
            conn.execute("UPDATE schedules SET enabled=? WHERE id=?", (int(enabled), sid))

    def delete_schedule(self, sid: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM schedules WHERE id=?", (sid,))

    def finish_schedule(self, sid: int, next_run: int | None, result: str):
        with self._conn() as conn:
            conn.execute("UPDATE schedules SET last_run=?, next_run=?, last_result=? WHERE id=?",
                         (int(time.time()), next_run, result, sid))

    def due_schedules(self, now: int) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM schedules WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=?",
                (now,)).fetchall()

    # ---------------- 群设置 ----------------

    def get_group_setting(self, group_openid: str) -> dict:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM group_settings WHERE group_openid=?",
                               (group_openid,)).fetchone()
        return dict(row) if row else {"group_openid": group_openid, "auto_rules": 1, "note": None}

    def set_group_note(self, group_openid: str, note: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO group_settings(group_openid, note, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(group_openid) DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at",
                (group_openid, note, int(time.time())))

    def latest_message_by_member(self, group_openid: str, member_openid: str):
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM messages WHERE group_openid=? AND member_openid=? "
                "ORDER BY created_at DESC LIMIT 1", (group_openid, member_openid)).fetchone()

    def pending_report_exists(self, group_openid: str, member_openid: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM disposals WHERE action='report' AND reviewed=0 "
                "AND group_openid=? AND member_openid=? LIMIT 1",
                (group_openid, member_openid)).fetchone()
        return row is not None

    def message_row(self, group_openid: str, message_id: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM messages WHERE group_openid=? AND message_id=?",
                                (group_openid, message_id)).fetchone()

    def set_group_auto_rules(self, group_openid: str, enabled: bool):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO group_settings(group_openid, auto_rules, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(group_openid) DO UPDATE SET auto_rules=excluded.auto_rules, "
                "updated_at=excluded.updated_at",
                (group_openid, int(enabled), int(time.time())))

    # ---------------- 群级策略（JSON，字段缺省视为默认） ----------------

    POLICY_DEFAULTS = {
        "flood_enabled": 0,          # 刷屏检测开关
        "flood_window_sec": 10,      # 统计窗口（秒）
        "flood_max_msgs": 0,         # 窗口内消息数超过即判定（0=关闭）
        "flood_repeat": 0,           # 连续重复条数阈值（0=关闭）
        "flood_mute_minutes": 10,    # 刷屏禁言时长
        "flood_action": "mute",      # mute | recall_mute
        "vision_enabled": -1,        # -1 跟随全局 / 0 关闭 / 1 开启
        "vision_action": "",         # 空 = 跟随全局
        "vision_minutes": 0,         # 0 = 跟随全局
        "welcome_enabled": 0,        # 进群欢迎开关
        "welcome_text": "",          # 欢迎文案（可用 {name} 占位）
        "leave_enabled": 0,          # 退群播报开关
        "leave_text": "",            # 退群播报文案（可用 {name} 占位）
        "join_approval": "manual",   # manual 人工审核 | auto 低风险自动通过（风险提示/机器人转人工）
        "join_approve_notify": 0,    # 1=入群申请在群内发带「同意/拒绝」按钮的审批通知（仅管理员可点）
        "join_approve_text": "",     # 审批通知文案（可用 {name} {risk}；留空用内置）
        "verify_mode": "none",       # none 关闭 | code 数字验证码 | math 算式验证 | button 按钮验证
        "verify_timeout_sec": 120,   # 验证时限（秒）
        "verify_kick": 1,            # 超时未验证是否移出群（1 是 / 0 否）
        "verify_text": "",           # 自定义验证文案（可用 {code} {seconds} {name}；math 的 {code} 是算式）
        "verify_max_attempts": 3,    # 答错次数上限（0=不限）；达到后按 verify_kick 移出
        "verify_remind_sec": 60,     # 到期前多少秒发一次提醒（0=关闭；超过时限时按半程提醒）
        "warn_mute_at": 2,           # 近 N 天警告达到几次自动禁言（0=关闭禁言阶梯）
        "warn_mute_minutes": 10,     # 阶梯禁言时长
        "warn_kick_at": 3,           # 近 N 天警告达到几次自动移出（0=关闭踢出阶梯）
        "warn_window_days": 7,       # 警告统计窗口（天）
        "warn_text": "",             # 警告文案（可用 {reason} {count} {mute_at} {kick_at}）
        "text_mod_enabled": -1,      # -1 跟随全局 / 0 关闭 / 1 开启
        "text_mod_action": "",       # 空=跟随全局 | none/recall/mute/recall_mute
        "text_mod_minutes": 0,       # 0=跟随全局
    }

    def get_group_policy(self, group_openid: str) -> dict:
        import json as _json
        with self._conn() as conn:
            row = conn.execute("SELECT policy FROM group_settings WHERE group_openid=?",
                               (group_openid,)).fetchone()
        out = dict(self.POLICY_DEFAULTS)
        if row and row["policy"]:
            try:
                out.update(_json.loads(row["policy"]) or {})
            except Exception:
                pass
        return out

    def update_group_policy(self, group_openid: str, patch: dict) -> dict:
        import json as _json
        cur = self.get_group_policy(group_openid)
        cur.update(patch or {})
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO group_settings(group_openid, policy, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(group_openid) DO UPDATE SET policy=excluded.policy, "
                "updated_at=excluded.updated_at",
                (group_openid, _json.dumps(cur, ensure_ascii=False), int(time.time())))
        return cur

    # ---------------- 禁言到期表（定时解禁） ----------------

    def add_mute(self, group_openid: str, member_openid: str, minutes: int,
                 source: str = "manual", expires_at: int | None = None) -> int:
        now = int(time.time())
        expires = expires_at or (now + max(1, int(minutes)) * 60)
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO mutes(group_openid, member_openid, minutes, source, expires_at, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (group_openid, member_openid, int(minutes), source, expires, now))
            return cur.lastrowid

    def due_mutes(self, now: int) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM mutes WHERE done=0 AND expires_at<=? ORDER BY expires_at", (now,)).fetchall()

    def mark_mute_done(self, mute_id: int, state: int = 1):
        with self._conn() as conn:
            conn.execute("UPDATE mutes SET done=? WHERE id=?", (state, mute_id))

    def clear_mutes(self, group_openid: str, member_openid: str):
        """手动解禁时把未到期的记录一并标记为已解除（避免到点又解一次）。"""
        with self._conn() as conn:
            conn.execute("UPDATE mutes SET done=2 WHERE group_openid=? AND member_openid=? AND done=0",
                         (group_openid, member_openid))

    def latest_pending_mute(self, group_openid: str, member_openid: str) -> sqlite3.Row | None:
        """该成员当前未到期的禁言记录中最新的一条（撤销时用于核对是否为被申诉的原处罚）。"""
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM mutes WHERE group_openid=? AND member_openid=? AND done=0 "
                "ORDER BY id DESC LIMIT 1",
                (group_openid, member_openid)).fetchone()

    def clear_mutes_up_to(self, group_openid: str, member_openid: str, mute_id: int) -> int:
        """只清 `id <= mute_id` 的待解禁记录（被申诉原处罚及其更早的禁言），

        保留更晚的人工禁言（如撤销后管理员再次违规处罚），避免连带解除。
        返回被清的条数。
        """
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE mutes SET done=2 WHERE group_openid=? AND member_openid=? AND done=0 AND id<=?",
                (group_openid, member_openid, int(mute_id)))
            return int(cur.rowcount or 0)

    def pending_mutes(self, group_openid: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        sql = ("SELECT m.*, mb.nickname FROM mutes m LEFT JOIN members mb "
               "ON mb.group_openid=m.group_openid AND mb.member_openid=m.member_openid "
               "WHERE m.done=0")
        args: list = []
        if group_openid:
            sql += " AND m.group_openid=?"
            args.append(group_openid)
        sql += " ORDER BY m.expires_at LIMIT ?"
        args.append(limit)
        with self._conn() as conn:
            return conn.execute(sql, tuple(args)).fetchall()

    # ---------------- 处置误判标记 / 回滚 ----------------

    def get_disposal(self, did: int) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM disposals WHERE id=?", (did,)).fetchone()

    def mark_disposal_mistaken(self, did: int, mistaken: bool = True, reverted: bool = False):
        with self._conn() as conn:
            conn.execute("UPDATE disposals SET mistaken=?, mistaken_at=? WHERE id=?",
                         (int(mistaken), int(time.time()), did))
            if reverted:
                conn.execute("UPDATE disposals SET reverted=1 WHERE id=?", (did,))

    # ---------------- 对话 ----------------

    def add_chat(self, group_openid: str, member_openid: str | None, role: str, content: str,
                 model: str | None = None, kind: str | None = None, scene: str = "group"):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_history(group_openid, member_openid, role, content, model, kind, "
                "scene, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (group_openid, member_openid, role, content, model, kind, scene, int(time.time())))

    def chat_context(self, group_openid: str, turns: int = 6) -> list[sqlite3.Row]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT role, content FROM chat_history WHERE group_openid=? ORDER BY id DESC LIMIT ?",
                (group_openid, turns * 2)).fetchall()
        return list(reversed(rows))

    def recent_chats(self, limit: int = 40) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT h.*, g.title AS group_title, mb.nickname AS member_nickname "
                "FROM chat_history h "
                "LEFT JOIN groups g ON g.group_openid = h.group_openid "
                "LEFT JOIN members mb ON mb.group_openid = h.group_openid "
                "AND mb.member_openid = h.member_openid "
                "ORDER BY h.id DESC LIMIT ?", (limit,)).fetchall()

    def bump_chat_usage(self, group_openid: str, tokens: int = 0) -> int:
        day = time.strftime("%Y-%m-%d")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_usage(day, group_openid, calls, tokens) VALUES(?,?,1,?) "
                "ON CONFLICT(day, group_openid) DO UPDATE SET calls=calls+1, tokens=tokens+excluded.tokens",
                (day, group_openid, tokens))
            row = conn.execute("SELECT calls FROM chat_usage WHERE day=? AND group_openid=?",
                               (day, group_openid)).fetchone()
        return int(row["calls"]) if row else 0

    def chat_calls_today(self, group_openid: str) -> int:
        day = time.strftime("%Y-%m-%d")
        with self._conn() as conn:
            row = conn.execute("SELECT calls FROM chat_usage WHERE day=? AND group_openid=?",
                               (day, group_openid)).fetchone()
        return int(row["calls"]) if row else 0

    def chat_usage_today(self) -> dict:
        day = time.strftime("%Y-%m-%d")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(calls),0) AS c, COALESCE(SUM(tokens),0) AS t "
                "FROM chat_usage WHERE day=?", (day,)).fetchone()
        return {"calls": int(row["c"]), "tokens": int(row["t"])}

    # ---------------- 图片归档 ----------------

    def find_image_by_sha(self, sha: str):
        with self._conn() as conn:
            return conn.execute(
                "SELECT url, size FROM image_archive WHERE sha256=?", (sha,)).fetchone()

    def add_image(self, sha: str, url: str, size: int, w: int, h: int,
                  source: str, group: str = "", member: str = "",
                  bed_id: str = "", reused: int = 0):
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO image_archive"
                "(sha256,url,size,width,height,source,group_openid,member_openid,bed_id,reused,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (sha, url, size, w, h, source, group, member, bed_id, reused,
                 int(time.time())))

    def image_stats(self) -> dict:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size),0) AS total, "
                "MAX(created_at) AS last_at FROM image_archive").fetchone()
            last = conn.execute(
                "SELECT url, source FROM image_archive ORDER BY id DESC LIMIT 1").fetchone()
        return {"count": row["n"], "bytes": row["total"],
                "last_at": row["last_at"] or 0,
                "last_url": last["url"] if last else "",
                "last_source": last["source"] if last else ""}

    def list_images(self, limit: int = 100, offset: int = 0) -> list:
        with self._conn() as conn:
            return conn.execute(
                "SELECT id, url, sha256, size, width, height, source, group_openid, member_openid, created_at "
                "FROM image_archive ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()

    def recent_images(self, limit: int = 20) -> list:
        with self._conn() as conn:
            return conn.execute(
                "SELECT id, url, size, source, group_openid, member_openid, created_at "
                "FROM image_archive ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # ---------------- KV ----------------

    def get_kv(self, key: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        # key 存在但 value 为 NULL 时也要回落 default，避免下游把 None 当开关/动作值
        return row["value"] if row and row["value"] is not None else default

    def set_kv(self, key: str, value: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO kv(key, value, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, value, int(time.time())))

    # ---------------- 统计聚合 ----------------

    def upsert_metrics(self, bucket: int, group_openid: str, messages: int, members: int):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO metrics_hourly(bucket, group_openid, messages, members) VALUES(?,?,?,?) "
                "ON CONFLICT(bucket, group_openid) DO UPDATE SET messages=excluded.messages, "
                "members=excluded.members",
                (bucket, group_openid, messages, members))

    def aggregate_hours(self, hours: int = 48):
        """把最近 N 小时的消息量写进 metrics_hourly，供长期统计。"""
        now_bucket = int(time.time() // 3600) * 3600
        start = now_bucket - hours * 3600
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT (created_at/3600)*3600 AS b, group_openid, COUNT(*) AS n, "
                "COUNT(DISTINCT member_openid) AS m FROM messages WHERE created_at>=? "
                "GROUP BY b, group_openid", (start,)).fetchall()
        for r in rows:
            self.upsert_metrics(int(r["b"]), r["group_openid"], int(r["n"]), int(r["m"]))

    def stats(self) -> dict:
        with self._conn() as conn:
            one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
            return {
                "groups": one("SELECT COUNT(*) FROM groups"),
                "members": one("SELECT COUNT(*) FROM members"),
                "messages": one("SELECT COUNT(*) FROM messages"),
                "events": one("SELECT COUNT(*) FROM raw_events"),
                "audit": one("SELECT COUNT(*) FROM audit"),
                "today_events": one(
                    "SELECT COUNT(*) FROM raw_events WHERE received_at >= strftime('%s','now','start of day')"),
            }

    def hourly_messages(self, group_openid: str | None = None, hours: int = 24) -> list[dict]:
        """按小时聚合消息量，供趋势图。返回 [{bucket, n}]，bucket 为整点时间戳。"""
        since = int(time.time()) - hours * 3600
        sql = ("SELECT (created_at/3600)*3600 AS bucket, COUNT(*) AS n FROM messages "
               "WHERE created_at >= ?")
        args: tuple = (since,)
        if group_openid:
            sql += " AND group_openid=?"
            args = (since, group_openid)
        sql += " GROUP BY bucket ORDER BY bucket"
        now_bucket = int(time.time() // 3600) * 3600
        with self._conn() as conn:
            rows = {int(r["bucket"]): int(r["n"]) for r in conn.execute(sql, args).fetchall()}
        # 补齐空桶，前端不用处理断点
        return [{"bucket": b, "n": rows.get(b, 0)}
                for b in range(now_bucket - (hours - 1) * 3600, now_bucket + 1, 3600)]

    def top_members(self, group_openid: str, limit: int = 5) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT member_openid, nickname, msg_count, last_seen FROM members "
                "WHERE group_openid=? ORDER BY msg_count DESC LIMIT ?",
                (group_openid, limit)).fetchall()

    def messages_between(self, group_openid: str, since_ts: int, until_ts: int,
                         limit: int = 100) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT message_id, group_openid, member_openid, content, created_at, recalled "
                "FROM messages WHERE group_openid=? AND created_at>=? AND created_at<=? "
                "AND recalled=0 ORDER BY created_at ASC, rowid ASC LIMIT ?",
                (group_openid, int(since_ts), int(until_ts), limit)).fetchall()

    def message_handled(self, group_openid: str, message_id: str) -> bool:
        """该消息是否已有非报告/非人工标记的处置记录（避免整窗审核与实时规则/审核重复处置）。"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM disposals WHERE group_openid=? AND message_id=? "
                "AND action NOT IN ('report','manual') LIMIT 1",
                (group_openid, message_id)).fetchone()
        return row is not None

    def search_messages(self, group_openid: str, q: str = "", limit: int = 50) -> list[sqlite3.Row]:
        sql = ("SELECT m.message_id, m.member_openid, m.content, m.created_at, m.recalled, "
               "mb.nickname FROM messages m "
               "LEFT JOIN members mb ON mb.group_openid=m.group_openid "
               "AND mb.member_openid=m.member_openid WHERE m.group_openid=?")
        args: list = [group_openid]
        if q:
            sql += " AND m.content LIKE ?"
            args.append(f"%{q}%")
        sql += " ORDER BY m.created_at DESC LIMIT ?"
        args.append(limit)
        with self._conn() as conn:
            return conn.execute(sql, tuple(args)).fetchall()

    def messages(self, group_openid: str, limit: int = 50) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT m.message_id, m.member_openid, m.content, m.created_at, m.recalled, "
                "mb.nickname FROM messages m "
                "LEFT JOIN members mb ON mb.group_openid=m.group_openid "
                "AND mb.member_openid=m.member_openid "
                "WHERE m.group_openid=? ORDER BY m.created_at DESC LIMIT ?",
                (group_openid, limit)).fetchall()

    def recent_active_members(self, group_openid: str, hours: int = 24,
                              limit: int = 30) -> list[sqlite3.Row]:
        """平台成员列表不可用（11253）时的降级：最近 N 小时发过言的成员。"""
        since = int(time.time()) - hours * 3600
        with self._conn() as conn:
            return conn.execute(
                "SELECT mb.member_openid, mb.nickname, mb.msg_count, mb.last_seen, "
                "COUNT(x.message_id) AS recent_msgs FROM members mb "
                "LEFT JOIN messages x ON x.group_openid=mb.group_openid "
                "AND x.member_openid=mb.member_openid AND x.created_at>=? "
                "WHERE mb.group_openid=? AND mb.last_seen>=? "
                "GROUP BY mb.member_openid ORDER BY mb.last_seen DESC LIMIT ?",
                (since, group_openid, since, limit)).fetchall()

    def count_members(self, group_openid: str) -> int:
        with self._conn() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM members WHERE group_openid=?",
                (group_openid,)).fetchone()[0])

    def inactive_members(self, group_openid: str, days: int = 30,
                         limit: int = 500) -> list[sqlite3.Row]:
        """超过 N 天未发言的本地成员（以 members.last_seen 为准，按最久未活跃升序）。"""
        cutoff = int(time.time()) - days * 86400
        with self._conn() as conn:
            return conn.execute(
                "SELECT member_openid, nickname, msg_count, first_seen, last_seen "
                "FROM members WHERE group_openid=? AND last_seen<? "
                "ORDER BY last_seen ASC LIMIT ?",
                (group_openid, cutoff, limit)).fetchall()

    def count_inactive_members(self, group_openid: str, days: int = 30) -> int:
        cutoff = int(time.time()) - days * 86400
        with self._conn() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM members WHERE group_openid=? AND last_seen<?",
                (group_openid, cutoff)).fetchone()[0])

    def group_quota(self, group_openid: str, now: float | None = None) -> dict:
        """今日配额消耗（自然日，按本机时区）：@全体成功次数与面板/定时主动发送条数。

        数据取自 audit 成功记录，只反映经过本服务的发送；平台真实配额以接口返回为准。
        """
        import datetime as _dt
        now = time.time() if now is None else float(now)
        d = _dt.datetime.fromtimestamp(now)
        day0 = _dt.datetime(d.year, d.month, d.day)
        start = int(day0.timestamp())
        end = int((day0 + _dt.timedelta(days=1)).timestamp())
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT action, COUNT(*) AS n, MAX(ts) AS last_ts FROM audit "
                "WHERE group_openid=? AND ts>=? AND ts<? AND ok=1 "
                "AND action IN ('at-all','send','schedule') GROUP BY action",
                (group_openid, start, end)).fetchall()
        by = {r["action"]: dict(r) for r in rows}
        at_all_used = int((by.get("at-all") or {}).get("n") or 0)
        send_today = int((by.get("send") or {}).get("n") or 0)
        schedule_today = int((by.get("schedule") or {}).get("n") or 0)
        active = at_all_used + send_today + schedule_today
        last = max((int(r["last_ts"] or 0) for r in rows), default=0) or None
        return {
            "group_openid": group_openid,
            "day_start": start, "day_end": end,
            "at_all_used": at_all_used, "at_all_limit": 1,
            "at_all_left": max(0, 1 - at_all_used),
            "at_all_last": (by.get("at-all") or {}).get("last_ts"),
            "send_today": send_today, "schedule_today": schedule_today,
            "active_today": active, "active_ref_limit": 1000,
            "active_left_est": max(0, 1000 - active),
            "active_last": last,
        }

    def member_detail(self, group_openid: str, member_openid: str,
                      limit: int = 20) -> dict:
        """成员画像：基础信息 + 当前有效禁言 + 最近消息 + 最近处置。

        成员可能只在平台成员表里（本地未发过言），此时 member 为 None，
        消息/处置仍按 member_openid 查，返回空列表即可。
        """
        now = int(time.time())
        with self._conn() as conn:
            row = conn.execute(
                "SELECT member_openid, nickname, union_openid, first_seen, last_seen, msg_count "
                "FROM members WHERE group_openid=? AND member_openid=?",
                (group_openid, member_openid)).fetchone()
            agg = conn.execute(
                "SELECT COUNT(*) AS kept, COALESCE(SUM(recalled), 0) AS recalled "
                "FROM messages WHERE group_openid=? AND member_openid=?",
                (group_openid, member_openid)).fetchone()
            msgs = conn.execute(
                "SELECT message_id, content, created_at, recalled FROM messages "
                "WHERE group_openid=? AND member_openid=? ORDER BY created_at DESC LIMIT ?",
                (group_openid, member_openid, limit)).fetchall()
            disps = conn.execute(
                "SELECT id, rule_id, action, ok, result, created_at, mistaken, reverted "
                "FROM disposals WHERE group_openid=? AND member_openid=? "
                "ORDER BY created_at DESC LIMIT ?",
                (group_openid, member_openid, limit)).fetchall()
            mute = conn.execute(
                "SELECT id, minutes, source, expires_at, created_at FROM mutes "
                "WHERE group_openid=? AND member_openid=? AND done=0 AND expires_at>? "
                "ORDER BY expires_at DESC LIMIT 1",
                (group_openid, member_openid, now)).fetchone()
        warns = self.recent_warnings(group_openid, member_openid, 10)
        return {
            "member": dict(row) if row else None,
            "mute": dict(mute) if mute else None,
            "messages": [dict(r) for r in msgs],
            "disposals": [dict(r) for r in disps],
            "warnings": [dict(r) for r in warns],
            "warn_count_7d": self.count_warnings(group_openid, member_openid, int(now) - 7 * 86400),
            "kept_messages": int(agg["kept"] or 0),
            "recalled_messages": int(agg["recalled"] or 0),
        }

    VISION_ALERT_ACTIONS = ("vision-none", "vision-recall", "vision-mute", "vision-recall_mute")

    def vision_alerts(self, limit: int = 50, group_openid: str | None = None,
                      scope: str = "pending") -> list[sqlite3.Row]:
        """图片审核告警查询。

        scope="pending"：只返回待复核项（动作为「只提示」且未人工复核）；
        scope="all"：返回全部图片审核告警（含自动处置与已复核项）。
        """
        sql = ("SELECT d.*, mb.nickname, x.content AS message_content, "
               "COALESCE(x.recalled, 0) AS message_recalled, g.title AS group_title "
               "FROM disposals d "
               "LEFT JOIN members mb ON mb.group_openid=d.group_openid "
               "AND mb.member_openid=d.member_openid "
               "LEFT JOIN messages x ON x.message_id=d.message_id "
               "LEFT JOIN groups g ON g.group_openid=d.group_openid "
               "WHERE 1=1")
        args: list = []
        if scope == "all":
            # 「全部告警」页签需要看到申诉痕迹的历史记录
            actions = self.VISION_ALERT_ACTIONS + ("manual", "report", "appeal")
            marks = ",".join("?" for _ in actions)
            sql += f" AND d.action IN ({marks})"
            args.extend(actions)
        else:
            # 待复核只处理可处置的告警：申诉走独立审批接口，不进这条队列
            # （申诉痕迹的 reviewed 字段在结案时统一 mark_reviewed）
            sql += " AND d.action IN ('vision-none','manual','report') AND d.reviewed=0"
        if group_openid:
            sql += " AND d.group_openid=?"
            args.append(group_openid)
        sql += " ORDER BY d.created_at DESC LIMIT ?"
        args.append(limit)
        with self._conn() as conn:
            return conn.execute(sql, tuple(args)).fetchall()

    def pending_reviews(self, limit: int = 50, group_openid: str | None = None) -> list[sqlite3.Row]:
        """待复核队列：图片审核动作为「只提示」(vision-none) 且未人工复核的告警。"""
        return self.vision_alerts(limit, group_openid, scope="pending")

    def mark_reviewed(self, did: int, note: str = ""):
        with self._conn() as conn:
            conn.execute("UPDATE disposals SET reviewed=1, reviewed_at=?, review_note=? WHERE id=?",
                         (int(time.time()), note, did))

    # ---------------- 申诉（appeals） ----------------

    def recent_disposals_for_member(self, group_openid: str, member_openid: str,
                                    since_ts: int, limit: int = 5) -> list[sqlite3.Row]:
        """该成员在时间窗内的最近几条处置（不做可申诉判定，由调用方按 `appealable()` 过滤）。

        SQL 只排除明显不是处罚的记录：举报、审批、申诉痕迹、已回滚项与只记录类动作
        （`*-none` / `*-record` / `*-only`）不再进入候选，避免挡住真正的处罚申诉。
        """
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM disposals WHERE group_openid=? AND member_openid=? "
                "AND created_at>=? AND ok=1 "
                "AND action NOT IN ('report','approve','join-notify','join-approve','appeal') "
                "AND action NOT LIKE 'join-%' "
                "AND action NOT LIKE '%-none' AND action NOT LIKE '%-record' "
                "AND action NOT LIKE '%-only' "
                "AND IFNULL(reverted, 0)=0 "
                "ORDER BY id DESC LIMIT ?",
                (group_openid, member_openid, int(since_ts),
                 max(1, min(int(limit), 50)))).fetchall()

    def appeal_exists(self, disposal_id: int) -> bool:
        with self._conn() as conn:
            row = conn.execute("SELECT 1 FROM appeals WHERE disposal_id=? LIMIT 1",
                               (int(disposal_id),)).fetchone()
        return row is not None

    def add_appeal(self, group_openid: str, member_openid: str, disposal_id: int, reason: str,
                   action: str = "") -> int:
        """写入申诉；同一处置重复申诉返回 0（UNIQUE 兜底，并发安全）。"""
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    "INSERT INTO appeals(group_openid, member_openid, disposal_id, action, reason, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (group_openid, member_openid, int(disposal_id), action or "", reason,
                     int(time.time())))
                return int(cur.lastrowid)
        except sqlite3.IntegrityError:
            return 0

    def get_appeal(self, aid: int) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute("SELECT * FROM appeals WHERE id=?", (int(aid),)).fetchone()

    def list_appeals(self, status: str = "", limit: int = 50,
                     group_openid: str | None = None) -> list[sqlite3.Row]:
        sql = ("SELECT a.*, mb.nickname, g.title AS group_title, x.action AS disposal_action, "
               "x.created_at AS disposal_at, x.result AS disposal_result, "
               "x.message_id AS message_id, m2.content AS message_content "
               "FROM appeals a "
               "LEFT JOIN members mb ON mb.group_openid=a.group_openid "
               "AND mb.member_openid=a.member_openid "
               "LEFT JOIN groups g ON g.group_openid=a.group_openid "
               "LEFT JOIN disposals x ON x.id=a.disposal_id "
               "LEFT JOIN messages m2 ON m2.message_id=x.message_id "
               "WHERE 1=1")
        args: list = []
        if status:
            sql += " AND a.status=?"
            args.append(status)
        if group_openid:
            sql += " AND a.group_openid=?"
            args.append(group_openid)
        sql += " ORDER BY a.id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 300)))
        with self._conn() as conn:
            return conn.execute(sql, tuple(args)).fetchall()

    def set_appeal_trace(self, aid: int, trace_id: int | None):
        """把申诉痕迹行 id 写回 appeals，供结案时 mark_reviewed 定位。"""
        if not trace_id:
            return
        with self._conn() as conn:
            conn.execute("UPDATE appeals SET trace_id=? WHERE id=?", (int(trace_id), int(aid)))

    def set_appeal_status(self, aid: int, status: str, note: str = "",
                          handled_by: str = "", result: str = "") -> bool:
        """仅允许从 open 流转一次，返回是否真的更新（防并发重复处理）。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE appeals SET status=?, note=?, handled_by=?, handled_at=?, result=? "
                "WHERE id=? AND status='open'",
                (status, note, handled_by, int(time.time()), result, int(aid)))
            return cur.rowcount > 0

    def claim_appeal(self, aid: int, handled_by: str = "") -> bool:
        """原子认领：仅当 status='open' 时改为 processing，返回是否抢到。

        用于「通过」流程先占位再执行撤销，避免两个管理员并发点击时重复解禁/重复移出黑名单。
        同时写 `handled_at` 为认领时间：回收超时认领以此为基准，不写则回收条件
        `IFNULL(handled_at, 0) <= cutoff` 会把刚认领的记录立即判为超时。
        """
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE appeals SET status='processing', handled_by=?, handled_at=? "
                "WHERE id=? AND status='open'",
                (handled_by, int(time.time()), int(aid)))
            return cur.rowcount > 0

    def finish_claimed_appeal(self, aid: int, status: str, note: str = "",
                              handled_by: str = "", result: str = "") -> bool:
        """把已认领（processing）的申诉落为终态；非 processing 时不生效。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE appeals SET status=?, note=?, handled_by=?, handled_at=?, result=? "
                "WHERE id=? AND status='processing'",
                (status, note, handled_by, int(time.time()), result, int(aid)))
            return cur.rowcount > 0

    def release_appeal(self, aid: int):
        """撤销失败时把 processing 退回 open，允许重试。退回时清 handled_at，
        否则旧认领时间残留会让下次回收的基准判断失真。"""
        with self._conn() as conn:
            conn.execute("UPDATE appeals SET status='open', handled_by=NULL, handled_at=NULL "
                         "WHERE id=? AND status='processing'",
                         (int(aid),))

    def recover_stale_appeals(self, max_age: int = 600) -> int:
        """把超时仍停在 processing 的申诉退回 open（进程在认领后崩溃/重启的兜底）。

        正常路径下 processing 只存在于一次撤销调用期间；超过 max_age 秒仍未结案的
        视为中断未完成。回收基准用 COALESCE(handled_at, created_at)：认领时间缺失
        （旧数据）时回落到申诉创建时间，避免刚认领就被误判超时。返回回收条数。
        """
        cutoff = int(time.time()) - max(60, int(max_age))
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE appeals SET status='open', handled_by=NULL, handled_at=NULL "
                "WHERE status='processing' AND COALESCE(handled_at, created_at) <= ?", (cutoff,))
            return int(cur.rowcount or 0)

    def count_open_appeals(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) FROM appeals WHERE status='open'").fetchone()
        return int(row[0] if row else 0)

    # ---------------- 违禁词词库（lexicon） ----------------

    def list_lexicon(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM lexicon"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id DESC"
        with self._conn() as conn:
            return conn.execute(sql).fetchall()

    def add_lexicon_words(self, words: list[str], category: str = "custom",
                          note: str = "") -> tuple[int, int]:
        """批量写入词条，返回 (新增数, 已存在数)。word 唯一（不区分大小写）。"""
        now = int(time.time())
        added = skipped = 0
        with self._conn() as conn:
            for w in words:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO lexicon(word, category, note, created_at) VALUES(?,?,?,?)",
                    (w, category, note or None, now))
                if cur.rowcount:
                    added += 1
                else:
                    skipped += 1
        return added, skipped

    def set_lexicon_enabled(self, lid: int, enabled: bool):
        with self._conn() as conn:
            conn.execute("UPDATE lexicon SET enabled=? WHERE id=?", (int(enabled), int(lid)))

    def delete_lexicon(self, lid: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM lexicon WHERE id=?", (int(lid),))

    def bump_lexicon(self, lid: int):
        with self._conn() as conn:
            conn.execute("UPDATE lexicon SET hits=hits+1, last_hit_at=? WHERE id=?",
                         (int(time.time()), int(lid)))

    def lexicon_stats(self) -> dict:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(enabled), 0) AS enabled FROM lexicon"
            ).fetchone()
        return {"total": int(row["total"] or 0), "enabled": int(row["enabled"] or 0)}

    # ---------------- 警告（warn）与阶梯处罚 ----------------

    def add_warning(self, group_openid: str, member_openid: str, reason: str,
                    source: str = "rule", message_id: str | None = None,
                    created_by: str = "") -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO warnings(group_openid, member_openid, reason, source, message_id, created_by, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (group_openid, member_openid, reason[:200], source, message_id, created_by, int(time.time())))
            return int(cur.lastrowid)

    def disposals_by_warning(self, warning_id: int) -> list[sqlite3.Row]:
        """同一警告触发的全部处置行（含 warn-mute / warn-kick 升级行）。"""
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM disposals WHERE warning_id=? ORDER BY id", (int(warning_id),)).fetchall()

    def latest_warning_id(self, group_openid: str, member_openid: str) -> int | None:
        """该成员最新一条警告的 id（供处置行回填直连关联）。"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM warnings WHERE group_openid=? AND member_openid=? "
                "ORDER BY id DESC LIMIT 1", (group_openid, member_openid)).fetchone()
        return int(row["id"]) if row else None

    def count_warnings(self, group_openid: str, member_openid: str, since_ts: int) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM warnings WHERE group_openid=? AND member_openid=? AND created_at>=?",
                (group_openid, member_openid, int(since_ts))).fetchone()
        return int(row[0] if row else 0)

    def recent_warnings(self, group_openid: str, member_openid: str, limit: int = 10) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT id, reason, source, message_id, created_by, created_at FROM warnings "
                "WHERE group_openid=? AND member_openid=? ORDER BY id DESC LIMIT ?",
                (group_openid, member_openid, limit)).fetchall()

    def void_latest_warning(self, group_openid: str, member_openid: str,
                            before_ts: int | None = None) -> bool:
        """冲销一条警告：删除最近一次、且在处置时间之前（或不限）的警告。

        申诉通过后把 warn 类处置标记误判时调用，让警告计数与阶梯处罚一并回退；
        若该成员在处置之后又新增了警告，则不冲销（防止误冲新警告）。
        """
        with self._conn() as conn:
            if before_ts:
                # 严格小于：同秒新增的警告不可被误删（旧数据兜底路径）
                row = conn.execute(
                    "SELECT id FROM warnings WHERE group_openid=? AND member_openid=? "
                    "AND created_at<? ORDER BY id DESC LIMIT 1",
                    (group_openid, member_openid, int(before_ts))).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM warnings WHERE group_openid=? AND member_openid=? "
                    "ORDER BY id DESC LIMIT 1",
                    (group_openid, member_openid)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM warnings WHERE id=?", (int(row["id"]),))
            return True

    # ---------------- 签到打卡 ----------------

    def add_checkin(self, group_openid: str, member_openid: str, day: str,
                    today_ts: int | None = None) -> dict:
        """签到：当天已签返回 existing=True；否则按上一次连续签到的日期间隔计算连续天数。"""
        now = int(today_ts or time.time())
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, streak, created_at FROM checkins "
                "WHERE group_openid=? AND member_openid=? AND day=?",
                (group_openid, member_openid, day)).fetchone()
            if row:
                return {"existing": True, "streak": int(row["streak"]),
                        "created_at": int(row["created_at"])}
            prev = conn.execute(
                "SELECT day, streak FROM checkins WHERE group_openid=? AND member_openid=? "
                "ORDER BY day DESC LIMIT 1",
                (group_openid, member_openid)).fetchone()
            streak = 1
            if prev:
                from datetime import date
                try:
                    pd = date.fromisoformat(prev["day"])
                    cd = date.fromisoformat(day)
                    delta = (cd - pd).days
                except ValueError:
                    delta = 0
                streak = int(prev["streak"]) + 1 if delta == 1 else 1
            points = 1 + min(streak - 1, 6)  # 连续签到奖励：第 N 天得 min(N,7) 分
            conn.execute(
                "INSERT INTO checkins(group_openid, member_openid, day, streak, points, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (group_openid, member_openid, day, streak, points, now))
            return {"existing": False, "streak": streak, "points": points, "created_at": now}

    def checkin_stats(self, group_openid: str, day: str) -> dict:
        """某天的签到概况：今日签到人数 / 总签到次数 / 最长连续天数。"""
        with self._conn() as conn:
            today = conn.execute(
                "SELECT COUNT(*) AS n FROM checkins WHERE group_openid=? AND day=?",
                (group_openid, day)).fetchone()["n"]
            total = conn.execute(
                "SELECT COUNT(*) AS n, COUNT(DISTINCT member_openid) AS m FROM checkins "
                "WHERE group_openid=?", (group_openid,)).fetchone()
            best = conn.execute(
                "SELECT member_openid, MAX(streak) AS s FROM checkins WHERE group_openid=? "
                "GROUP BY member_openid ORDER BY s DESC LIMIT 1", (group_openid,)).fetchone()
        return {"today": int(today or 0), "total": int(total["n"] or 0),
                "members": int(total["m"] or 0),
                "best_streak": int(best["s"]) if best and best["s"] else 0,
                "best_member": (best["member_openid"] if best else "") or ""}

    def member_checkin(self, group_openid: str, member_openid: str, day: str) -> dict:
        """成员签到记录：今日是否已签、连续天数、总天数、总积分。"""
        with self._conn() as conn:
            today = conn.execute(
                "SELECT streak, points, created_at FROM checkins "
                "WHERE group_openid=? AND member_openid=? AND day=?",
                (group_openid, member_openid, day)).fetchone()
            agg = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(points), 0) AS p FROM checkins "
                "WHERE group_openid=? AND member_openid=?",
                (group_openid, member_openid)).fetchone()
            last = conn.execute(
                "SELECT day, streak FROM checkins WHERE group_openid=? AND member_openid=? "
                "ORDER BY day DESC LIMIT 1", (group_openid, member_openid)).fetchone()
        return {"today": bool(today), "streak": int(today["streak"]) if today else
                (int(last["streak"]) if last else 0),
                "days": int(agg["n"] or 0), "points": int(agg["p"] or 0),
                "last_day": last["day"] if last else ""}

    def checkin_rank(self, group_openid: str, limit: int = 10) -> list[sqlite3.Row]:
        with self._conn() as conn:
            return conn.execute(
                "SELECT c.member_openid, mb.nickname, COUNT(*) AS days, "
                "COALESCE(SUM(c.points), 0) AS points, MAX(c.streak) AS best_streak "
                "FROM checkins c LEFT JOIN members mb ON mb.group_openid=c.group_openid "
                "AND mb.member_openid=c.member_openid WHERE c.group_openid=? "
                "GROUP BY c.member_openid ORDER BY days DESC, points DESC LIMIT ?",
                (group_openid, limit)).fetchall()

    # ---------------- 发言榜 / 词云 ----------------

    def members_rank(self, group_openid: str, days: int = 7, limit: int = 10) -> list[sqlite3.Row]:
        """按时间窗统计发言条数排行（按成员分组）。"""
        since = int(time.time()) - max(1, int(days)) * 86400
        with self._conn() as conn:
            return conn.execute(
                "SELECT m.member_openid, mb.nickname, COUNT(*) AS n FROM messages m "
                "LEFT JOIN members mb ON mb.group_openid=m.group_openid "
                "AND mb.member_openid=m.member_openid "
                "WHERE m.group_openid=? AND m.created_at>=? AND m.recalled=0 "
                "GROUP BY m.member_openid ORDER BY n DESC LIMIT ?",
                (group_openid, since, limit)).fetchall()

    def message_texts(self, group_openid: str, days: int = 7, limit: int = 5000) -> list[str]:
        """取时间窗内未撤回消息的文本，供词云统计（在应用层分词的输入）。"""
        since = int(time.time()) - max(1, int(days)) * 86400
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT content FROM messages WHERE group_openid=? AND created_at>=? "
                "AND recalled=0 AND content IS NOT NULL AND content<>'' "
                "ORDER BY created_at DESC LIMIT ?",
                (group_openid, since, limit)).fetchall()
        return [r["content"] or "" for r in rows]

        # ---------------- 本地共享名单（多群共享黑名单 / 白名单豁免） ----------------

    def add_shared_list(self, kind: str, member_openid: str, group_openid: str = "",
                        note: str = "", created_by: str = ""):
        """写入名单项（同 kind+群+成员 重复写入则更新备注与时间）。"""
        now = int(time.time())
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO shared_lists(kind, group_openid, member_openid, note, created_by, created_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(kind, group_openid, member_openid) DO UPDATE SET "
                "note=excluded.note, created_by=excluded.created_by, created_at=excluded.created_at",
                (kind, group_openid or "", member_openid, note or "", created_by or "", now))

    def remove_shared_list(self, kind: str, member_openid: str, group_openid: str = "") -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM shared_lists WHERE kind=? AND group_openid=? AND member_openid=?",
                (kind, group_openid or "", member_openid))
        return int(cur.rowcount or 0)

    def list_shared_lists(self, kind: str | None = None, group_openid: str | None = None,
                          limit: int = 500) -> list[sqlite3.Row]:
        """group_openid 为 None 时列全部；给出时只列「全部群 + 该群」的条目。"""
        sql = "SELECT * FROM shared_lists WHERE 1=1"
        args: list = []
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if group_openid is not None:
            sql += " AND group_openid IN ('', ?)"
            args.append(group_openid)
        sql += " ORDER BY kind, group_openid, id DESC LIMIT ?"
        args.append(limit)
        with self._conn() as conn:
            return conn.execute(sql, args).fetchall()

    def _in_shared_list(self, kind: str, group_openid: str, member_openid: str) -> bool:
        if not group_openid or not member_openid:
            return False
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM shared_lists WHERE kind=? AND member_openid=? "
                "AND group_openid IN ('', ?) LIMIT 1",
                (kind, member_openid, group_openid)).fetchone()
        return row is not None

    def is_blacklisted(self, group_openid: str, member_openid: str) -> bool:
        """命中共享黑名单（本群条目或全部群条目）。"""
        return self._in_shared_list("blacklist", group_openid, member_openid)

    def is_whitelisted(self, group_openid: str, member_openid: str) -> bool:
        """命中白名单豁免（本群条目或全部群条目）。"""
        return self._in_shared_list("whitelist", group_openid, member_openid)

    # ---------------- 入群申请群内按钮审批 ----------------

    def add_join_approval(self, token: str, group_openid: str, member_openid: str,
                          join_request_id: str | None, risk_tips: str = "",
                          is_bot: bool = False) -> int:
        """登记一条待审批的入群申请；同群同申请人旧的 pending 自动作废（避免多个按钮同时生效）。"""
        now = int(time.time())
        with self._conn() as conn:
            conn.execute(
                "UPDATE join_approvals SET status='superseded', done_at=? "
                "WHERE group_openid=? AND member_openid=? AND status='pending'",
                (now, group_openid, member_openid))
            cur = conn.execute(
                "INSERT INTO join_approvals(token, group_openid, member_openid, join_request_id, "
                "risk_tips, is_bot, status, created_at) VALUES(?,?,?,?,?,?,'pending',?)",
                (token, group_openid, member_openid, join_request_id or None,
                 risk_tips or "", int(bool(is_bot)), now))
            return int(cur.lastrowid)

    def pending_join_approval(self, token: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM join_approvals WHERE token=? AND status='pending' "
                "ORDER BY id DESC LIMIT 1", (token,)).fetchone()

    def join_approval_exists(self, group_openid: str, member_openid: str,
                             join_request_id: str | None = None) -> bool:
        """同一申请已有 pending 记录 → 不重复发通知（事件重投/重复推送时去重）。"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM join_approvals WHERE group_openid=? AND member_openid=? "
                "AND status='pending' AND COALESCE(join_request_id,'')=COALESCE(?,'') LIMIT 1",
                (group_openid, member_openid, join_request_id or "")).fetchone()
        return row is not None

    def mark_join_approval(self, ja_id: int, status: str, acted_by: str | None = None):
        with self._conn() as conn:
            conn.execute(
                "UPDATE join_approvals SET status=?, acted_by=COALESCE(?, acted_by), done_at=? "
                "WHERE id=?", (status, acted_by, int(time.time()), ja_id))

    def expire_join_approvals(self, before_ts: int) -> int:
        """把早于 before_ts 仍未处理的按钮审批标记为 expired（超时后按钮点不动，避免陈旧申请被误批）。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE join_approvals SET status='expired', done_at=? "
                "WHERE status='pending' AND created_at<?", (int(time.time()), int(before_ts)))
            return int(cur.rowcount or 0)

    # ---------------- 入群验证 ----------------

    def add_verification(self, group_openid: str, member_openid: str, mode: str,
                         code: str, timeout_sec: int, remind_sec: int = 0) -> int:
        now = int(time.time())
        timeout_sec = max(1, int(timeout_sec))
        remind_at = None
        if remind_sec and int(remind_sec) > 0:
            rsec = min(int(remind_sec), max(1, timeout_sec // 2))
            remind_at = now + timeout_sec - rsec
        with self._conn() as conn:
            conn.execute(
                "UPDATE verifications SET status='superseded', done_at=? "
                "WHERE group_openid=? AND member_openid=? AND status='pending'",
                (now, group_openid, member_openid))
            cur = conn.execute(
                "INSERT INTO verifications(group_openid, member_openid, mode, code, status, "
                "created_at, expires_at, remind_at) VALUES(?,?,?,?, 'pending', ?, ?, ?)",
                (group_openid, member_openid, mode, code, now, now + timeout_sec, remind_at))
            return int(cur.lastrowid)

    def bump_verification_attempt(self, vid: int) -> int:
        with self._conn() as conn:
            conn.execute("UPDATE verifications SET attempts=attempts+1 WHERE id=?", (vid,))
            row = conn.execute("SELECT attempts FROM verifications WHERE id=?", (vid,)).fetchone()
        return int(row["attempts"] if row else 0)

    def due_verification_reminders(self, now: int | None = None, limit: int = 100) -> list[sqlite3.Row]:
        now = int(time.time()) if now is None else int(now)
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM verifications WHERE status='pending' AND reminded=0 "
                "AND remind_at IS NOT NULL AND remind_at<=? AND expires_at>? "
                "ORDER BY remind_at LIMIT ?", (now, now, limit)).fetchall()

    def mark_verification_reminded(self, vid: int):
        with self._conn() as conn:
            conn.execute("UPDATE verifications SET reminded=1 WHERE id=?", (vid,))

    def pending_verification(self, group_openid: str, member_openid: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM verifications WHERE group_openid=? AND member_openid=? "
                "AND status='pending' ORDER BY id DESC LIMIT 1",
                (group_openid, member_openid)).fetchone()

    def pending_verification_by_token(self, group_openid: str, token: str) -> sqlite3.Row | None:
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM verifications WHERE group_openid=? AND code=? AND status='pending' "
                "ORDER BY id DESC LIMIT 1", (group_openid, token)).fetchone()

    def due_verifications(self, now: int | None = None, limit: int = 100) -> list[sqlite3.Row]:
        now = int(time.time()) if now is None else int(now)
        with self._conn() as conn:
            return conn.execute(
                "SELECT * FROM verifications WHERE status='pending' AND expires_at<=? "
                "ORDER BY expires_at LIMIT ?", (now, limit)).fetchall()

    def mark_verification(self, vid: int, status: str):
        with self._conn() as conn:
            conn.execute("UPDATE verifications SET status=?, done_at=? WHERE id=?",
                         (status, int(time.time()), vid))

    # ---------------- 数据库维护（大小 / 备份 / 清理） ----------------

    def db_info(self) -> dict:
        def _size(path: Path) -> int:
            try:
                return path.stat().st_size
            except OSError:
                return 0
        main = _size(self.path)
        wal = _size(self.path.with_name(self.path.name + "-wal"))
        counts: dict[str, int] = {}
        with self._conn() as conn:
            for label, table in (("messages", "messages"), ("events", "raw_events"),
                                 ("audit", "audit"), ("disposals", "disposals"),
                                 ("chats", "chat_history")):
                try:
                    counts[label] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                except sqlite3.Error:
                    counts[label] = 0
        return {"path": str(self.path), "bytes": main, "wal_bytes": wal,
                "total_bytes": main + wal, "counts": counts}

    def backup_to(self, dest: str | Path):
        """用 SQLite 在线备份 API 生成一致性快照（WAL 下直接复制文件可能损坏）。"""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(self.path), timeout=10)
        try:
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

    _CLEANUP_TABLES = (
        ("messages", "messages", "created_at"),
        ("events", "raw_events", "received_at"),
        ("audit", "audit", "ts"),
        ("disposals", "disposals", "created_at"),
        ("appeals", "appeals", "created_at"),
        ("chats", "chat_history", "created_at"),
    )

    def cleanup_preview(self, before_ts: int) -> dict:
        out: dict[str, int] = {}
        with self._conn() as conn:
            for label, table, col in self._CLEANUP_TABLES:
                out[label] = int(conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col}<?", (before_ts,)).fetchone()[0])
        return out

    def cleanup(self, before_ts: int) -> dict:
        """删除早于 before_ts 的消息/事件/审计/处置/对话记录，返回各表删除条数。"""
        out: dict[str, int] = {}
        with self._conn() as conn:
            for label, table, col in self._CLEANUP_TABLES:
                cur = conn.execute(f"DELETE FROM {table} WHERE {col}<?", (before_ts,))
                out[label] = int(cur.rowcount or 0)
        try:
            with self._conn() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        return out

    def event_stream(self, limit: int = 50, event_type: str | None = None) -> list[sqlite3.Row]:
        sql = "SELECT event_type, group_openid, payload, received_at FROM raw_events"
        args: tuple = ()
        if event_type:
            sql += " WHERE event_type=?"
            args = (event_type,)
        sql += " ORDER BY received_at DESC LIMIT ?"
        with self._conn() as conn:
            return conn.execute(sql, args + (limit,)).fetchall()
