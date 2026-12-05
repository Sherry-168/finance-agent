-- 个人记账助手 · 数据库结构（对齐《项目方案设计文档》v1.1 §4）
-- 与队长 DDL 的差异（数据负责人决策，详见 docs/db-design.md）：
--   1. amount REAL  →  amount_cents INTEGER（存「分」，避免浮点误差）
--   2. budgets.category 用空串 '' 表示总预算（等价 NULL 语义，保证 UNIQUE 生效）
-- 时间统一用 TEXT（YYYY-MM-DD HH:MM:SS），字符串比较即时间比较。

PRAGMA foreign_keys = ON;

-- 确认凭据独立于流水，用户删除流水后，迟到的重试也不能把它重新记入。
CREATE TABLE IF NOT EXISTS draft_confirmations (
    user_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    record_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, draft_id)
);

-- 消费记录表（核心表）
CREATE TABLE IF NOT EXISTS records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL DEFAULT 'demo_user',
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),  -- 金额，单位「分」
    category    TEXT    NOT NULL,                            -- 默认或账本自定义类别
    merchant    TEXT,                                        -- 商户
    occurred_at TEXT    NOT NULL,                            -- 消费时间（≠ 记账时间）
    source      TEXT    NOT NULL DEFAULT 'text' CHECK (source IN ('text','ocr','voice','manual','demo')),
    raw_text    TEXT,                                        -- 用户原始输入 / OCR 原文
    note        TEXT,
    confirmed   INTEGER NOT NULL DEFAULT 0,                  -- 0 草稿 1 已确认
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    -- 以下为「账单识别放开 + 对话能力」扩展列（v2，由 db/dao.migrate_records_columns 幂等补齐）
    direction   TEXT    NOT NULL DEFAULT 'expense'
        CHECK (direction IN ('expense','income','refund','transfer')),  -- 收支方向
    status      TEXT,                                        -- 订单状态：completed/pending/refunded/cancelled/unknown
    account     TEXT,                                        -- 来源账户：微信/支付宝/银行卡/现金…
    refund_of   INTEGER,                                     -- 退款关联的原消费记录 id（可空）
    deleted     INTEGER NOT NULL DEFAULT 0,                  -- 软删除：0 正常 1 已撤销（可恢复）
    -- AA / 报销待收字段（非垫付记录 aa_status='none'，不参与待收统计）
    aa_total_cents      INTEGER NOT NULL DEFAULT 0,          -- 垫付总额（分）
    aa_my_share_cents   INTEGER NOT NULL DEFAULT 0,          -- 本人承担（分）
    aa_receivable_cents INTEGER NOT NULL DEFAULT 0,          -- 待收金额（分）
    aa_settled_cents    INTEGER NOT NULL DEFAULT 0,          -- 已核销金额（分）
    aa_debtor           TEXT,                                -- 债务人（谁欠我钱，可空）
    aa_status           TEXT NOT NULL DEFAULT 'none'
        CHECK (aa_status IN ('none','open','partial','settled'))
);

-- 注意：引用新列的索引（direction / refund_of / aa_status）不在此创建，
-- 旧库升级时 CREATE TABLE IF NOT EXISTS 会跳过建表，索引会因列尚不存在而失败；
-- 这些索引统一由 db/dao.migrate_records_columns 在补列之后创建。

-- 常用账目模板（用户级，点击即带出类别/商户/金额，日期默认当天）
CREATE TABLE IF NOT EXISTS templates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      TEXT    NOT NULL DEFAULT 'demo_user',
    name         TEXT    NOT NULL,                           -- 模板名称，如「通勤地铁」
    category     TEXT    NOT NULL,
    merchant     TEXT,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    note         TEXT,
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_templates_user ON templates(user_id);

CREATE INDEX IF NOT EXISTS idx_records_time ON records(user_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_records_cat  ON records(user_id, category);

-- 类别表（8 类，keywords 供规则分类兜底）
CREATE TABLE IF NOT EXISTS categories (
    name     TEXT PRIMARY KEY,
    keywords TEXT
);

-- 账本自定义类别与固定分类词典独立保存。
CREATE TABLE IF NOT EXISTS custom_categories (
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (user_id, name)
);

-- 预算表（category 为空串 '' 表示总预算；等价于队长的 NULL 语义）
CREATE TABLE IF NOT EXISTS budgets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL DEFAULT 'demo_user',
    category    TEXT    NOT NULL DEFAULT '',
    month       TEXT    NOT NULL,                             -- 'YYYY-MM'
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    UNIQUE(user_id, category, month)
);

-- 会话表（解析上下文，供澄清反问使用）
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    context    TEXT,                                          -- JSON：待补全的草稿槽位
    updated_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 主动提醒表（预算警戒 / 异常巡检），第二周新增
CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL DEFAULT 'demo_user',
    type        TEXT    NOT NULL CHECK (type IN ('budget_warning', 'budget_over', 'anomaly')),
    category    TEXT,                                         -- 关联分类；总额预算为 NULL
    level       TEXT    NOT NULL CHECK (level IN ('warning', 'danger')),
    title       TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    data        TEXT,                                         -- JSON 附加数据（used_ratio、amount 等）
    is_read     INTEGER NOT NULL DEFAULT 0,                   -- 0 未读 1 已读
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read, created_at);

-- 本地演示登录的验证码（第三周新增）
-- 早期版本把验证码/会话放在进程内存里：`uvicorn --workers > 1` 时验证码存在 worker A、
-- 校验请求打到 worker B 就会失败，进程重启还会把登录态全清掉。落库后多 worker 与重启都安全。
-- 只存 SHA-256 摘要（不存明文验证码），库文件被看到也读不出可用凭证。
CREATE TABLE IF NOT EXISTS auth_codes (
    phone       TEXT PRIMARY KEY,
    code_hash   TEXT    NOT NULL,                -- sha256(phone + ':' + code)
    expires_at  REAL    NOT NULL,                -- Unix 时间戳（秒，浮点）
    attempts    INTEGER NOT NULL DEFAULT 0,      -- 连续错误次数，达上限即作废
    sent_at     REAL    NOT NULL                 -- 用于 60 秒重发限流
);

-- 登录会话（token 只存摘要，过期时间由读取方判断）
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash  TEXT PRIMARY KEY,                -- sha256(token)
    phone       TEXT    NOT NULL,
    expires_at  REAL    NOT NULL,
    created_at  REAL    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at);
