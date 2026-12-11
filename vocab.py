#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
四级单词・间隔复习系统  (CET-4 Spaced Repetition)
=================================================
零第三方依赖，只用 Python 标准库（sqlite3 / smtplib / email）。

科学依据
--------
艾宾浩斯遗忘曲线告诉我们：新学的东西在 24 小时内遗忘最快，之后逐渐变慢。
所以最省力的复习节奏是「先密后疏」，配合 Leitner 盒子法做自适应调整：

    新词入库当天 → 第 1 天 → 第 2 天 → 第 4 天 → 第 7 天 → 第 15 天 → 第 30 天 → 第 60 天 → 毕业

  · 复习时「记得」  → 进入下一阶段，间隔继续拉长
  · 复习时「忘记」  → 回退两个阶段，重新走一遍（忘了说明还没固化）
  · 走完全部 7 个阶段 → 标记为已掌握，归档不再打扰

配合「主动回忆」（先只看英文回想中文，再看答案），记忆效率远高于反复朗读。

常用命令
--------
    python vocab.py add "abandon v.放弃，抛弃" "benefit n.好处 v.受益"
    python vocab.py add --file 今天的单词.txt
    python vocab.py today                 # 看今天的复习清单（终端）
    python vocab.py today --preview       # 生成 HTML 预览文件
    python vocab.py today --send          # 生成并发送复习邮件
    python vocab.py daily                 # 定时任务调用 = today --send
    python vocab.py mail                  # 收信：读回执 / 手机发来的新词
    python vocab.py feedback --forgot "abandon,benefit"
    python vocab.py feedback --all-remembered
    python vocab.py status
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import imaplib
import io
import json
import mimetypes
import os
import re
import smtplib
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from email import policy
from email import message_from_bytes
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr, parsedate_to_datetime
from html import escape as html_escape
from html import unescape as html_unescape
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
VERSION = "0.2.0"

# ---------------------------------------------------------------- 默认配置

DEFAULT_CONFIG = {
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "smtp_ssl": True,
    "smtp_starttls": True,
    "sender": "you@example.com",
    "sender_name": "四级单词复习助手",
    "auth_code": "在这里填写邮箱授权码",
    "recipients": ["you@example.com"],
    "send_time": "07:30",
    "data_dir": "data",
    "out_dir": "out",
    "inbox_dir": "inbox",
    "daily_cap": 60,
    "vocab_target": 1800,     # 目标词量，只用于邮件标题上的进度（82/1800）
    "paused": False,          # 暂停自动发送（true = 定时任务只跑不发货）
    "ai_enabled": True,
    # AI 辅助：给只有英文的单词自动补音标 / 词性 / 中文释义 / 例句
    # 兼容任何 OpenAI 风格的接口，换成别的服务商只改 base_url + model 即可
    "ai_base_url": "https://api.deepseek.com",
    # 官方当前的模型名：deepseek-flash 即 DeepSeek-V4.1-Flash（2026-09-10 上线）
    # 旧的 deepseek-chat / deepseek-reasoner 已于 2026-07-24 退役，填了会报错
    "ai_model": "deepseek-flash",
    "ai_api_key": "",
    "ai_batch_size": 20,
    "ai_examples": True,
    "ai_memory": True,
    "ai_timeout": 60,
    # 多模态（拍照录词）时额外带的请求参数：关掉「思考」，又快又省 token。
    # 换成别的服务商若不认这个参数，程序会自动去掉它重试一次；也可以在这里改成 {}。
    "ai_vision_params": {"thinking": {"type": "disabled"}},
    "intervals": [1, 2, 4, 7, 15, 30, 60],
    "exam_date": "2027-06-12",
    # 收信（IMAP）：手机回的执 / 手机发来的新词，靠它读回来
    "imap_host": "imap.qq.com",
    "imap_port": 993,
    "imap_ssl": True,
    "mail_in_enabled": True,
    "mail_in_days": 10,          # 每次往回查几天
    "mail_in_throttle_min": 10,  # 自动任务里最多每 10 分钟查一次邮箱
    "mail_in_photos": True,      # 邮件里带图片时，用多模态模型把单词读出来
    "photo_max_edge": 1600,      # 图片先缩到这个长边再发（省 token / 防止过大）
}

PLACEHOLDER_CODES = {"", "在这里填写QQ邮箱授权码", "PASTE_YOUR_QQ_AUTH_CODE_HERE", "你的授权码"}

STAGE_LABEL = {
    0: "第 1 次复习（学后第 1 天）",
    1: "第 2 次复习（第 2 天）",
    2: "第 3 次复习（第 4 天）",
    3: "第 4 次复习（第 7 天）",
    4: "第 5 次复习（第 15 天）",
    5: "第 6 次复习（第 30 天）",
    6: "第 7 次复习（第 60 天・冲刺固化）",
}

WEEKDAY_CN = "一二三四五六日"


# ---------------------------------------------------------------- 小工具

def setup_console() -> None:
    """让 Windows 控制台能正常输出中文。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def today_str() -> str:
    return date.today().isoformat()


def parse_date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def d2s(d: date) -> str:
    return d.isoformat()


def cn_date(d: date) -> str:
    return f"{d.month} 月 {d.day} 日 周{WEEKDAY_CN[d.weekday()]}"


def days_to_exam(cfg: dict, day: date):
    """距离四级考试还有多少天；未配置或已过则返回 None。"""
    raw = str(cfg.get("exam_date") or "").strip()
    if not raw:
        return None
    try:
        exam = parse_date(raw)
    except ValueError:
        return None
    delta = (exam - day).days
    return delta if delta >= 0 else None


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            # utf-8-sig：记事本 / PowerShell 保存出来的带 BOM 的 JSON 也能正常读
            user_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(user_cfg, dict):
                cfg.update({k: v for k, v in user_cfg.items() if v is not None})
        except json.JSONDecodeError as exc:
            die(f"config.json 格式有误（不是合法 JSON）：{exc}")
    else:
        CONFIG_PATH.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    # 环境变量兜底：云端跑（GitHub Actions 等）时不必把邮箱写进任何文件
    env_sender = (os.environ.get("VOCAB_SENDER") or "").strip()
    env_rcpt = (os.environ.get("VOCAB_RECIPIENTS") or "").strip()
    if env_sender:
        cfg["sender"] = env_sender
    if env_rcpt:
        cfg["recipients"] = [x.strip() for x in env_rcpt.split(",") if x.strip()]
    return cfg


def save_config_patch(**kw) -> None:
    """只改 config.json 里指定的几个键，其它内容原样保留。"""
    data = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    data.update(kw)
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def resolve_dir(cfg: dict, key: str) -> Path:
    raw = Path(str(cfg.get(key) or DEFAULT_CONFIG[key]))
    path = raw if raw.is_absolute() else (BASE_DIR / raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_text_any(path: Path) -> str:
    """读文本文件，自动识别编码：记事本存的 UTF-8 / ANSI(GBK) / UTF-16 都能读。"""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def die(msg: str, code: int = 1):
    line = f"[×] {msg}"
    print(line, file=sys.stderr)
    _log_write(line)
    raise SystemExit(code)


def info(msg: str) -> None:
    print(msg)
    _log_write(msg)


# ---- 日志：定时任务用 pythonw 跑（没有控制台），所以由程序自己写文件 ----
_LOG_FP = None
LOG_PATH = BASE_DIR / "logs" / "daily.log"


def _open_log(cfg=None) -> None:
    """把每天的运行输出同时写进 logs/daily.log，方便出问题时排查。"""
    global _LOG_FP
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 1_000_000:
            LOG_PATH.replace(LOG_PATH.with_suffix(".log.old"))
        _LOG_FP = LOG_PATH.open("a", encoding="utf-8")
        _LOG_FP.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        _LOG_FP.flush()
    except OSError:
        _LOG_FP = None


def _log_write(line: str) -> None:
    if _LOG_FP is not None:
        try:
            _LOG_FP.write(line + "\n")
            _LOG_FP.flush()
        except OSError:
            pass


# ---------------------------------------------------------------- 数据库

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           TEXT    NOT NULL UNIQUE,      -- 归一化后的查重键
    word          TEXT    NOT NULL,             -- 原始拼写
    phonetic      TEXT    DEFAULT '',           -- 音标
    meaning       TEXT    DEFAULT '',           -- 中文释义
    added_date    TEXT    NOT NULL,             -- 入库日期
    stage         INTEGER NOT NULL DEFAULT 0,   -- 当前阶段（第几次复习）
    next_review   TEXT,                         -- 下次复习日期
    review_count  INTEGER NOT NULL DEFAULT 0,   -- 累计复习次数
    forget_count  INTEGER NOT NULL DEFAULT 0,   -- 累计遗忘次数
    last_review   TEXT,                         -- 上次复习日期
    graduated     INTEGER NOT NULL DEFAULT 0,   -- 是否已掌握归档
    extra         TEXT    DEFAULT '',            -- 备注（词根/辨析/重点，手写的）
    example       TEXT    DEFAULT '',            -- 例句（AI 补全的）
    memory        TEXT    DEFAULT '',            -- 记忆法（词根拆解/联想/谐音，AI 或手写）
    last_sent     TEXT    DEFAULT ''             -- 上次发到邮箱的日期（公平轮转用）
);
CREATE INDEX IF NOT EXISTS idx_words_next ON words(graduated, next_review);

CREATE TABLE IF NOT EXISTS history (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    day      TEXT NOT NULL,
    at       TEXT DEFAULT '',    -- 发生时刻 HH:MM:SS，方便回溯「谁在什么时候做了什么」
    word_id  INTEGER,
    word     TEXT,
    action   TEXT,      -- add / send / remember / forget / graduate
    stage    INTEGER,
    detail   TEXT
);
CREATE INDEX IF NOT EXISTS idx_history_day ON history(day);

CREATE TABLE IF NOT EXISTS daily (
    day        TEXT PRIMARY KEY,
    sent_at    TEXT,
    due_count  INTEGER,
    channel    TEXT
);

-- 收信去重：同一封邮件只处理一次（Message-ID 唯一）
CREATE TABLE IF NOT EXISTS mail_seen (
    msg_id     TEXT PRIMARY KEY,
    uid        TEXT DEFAULT '',
    received   TEXT DEFAULT '',   -- 邮件里的日期 YYYY-MM-DD
    kind       TEXT DEFAULT '',   -- self / feedback / words / unknown / ...
    summary    TEXT DEFAULT '',
    seen_at    TEXT DEFAULT ''
);

-- 小状态：上次查邮箱的时间等
CREATE TABLE IF NOT EXISTS meta (
    key        TEXT PRIMARY KEY,
    value      TEXT DEFAULT ''
);
"""


def connect(cfg: dict) -> sqlite3.Connection:
    data_dir = resolve_dir(cfg, "data_dir")
    conn = sqlite3.connect(data_dir / "words.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    # 迁移：老词库补上后加的列（ALTER 不动已有数据）
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(words)")}
    for col, ddl in (
        ("example", "ALTER TABLE words ADD COLUMN example TEXT DEFAULT ''"),
        ("memory", "ALTER TABLE words ADD COLUMN memory TEXT DEFAULT ''"),
        ("last_sent", "ALTER TABLE words ADD COLUMN last_sent TEXT DEFAULT ''"),
    ):
        if col not in cols:
            conn.execute(ddl)
            if col == "last_sent":
                # 老库补数据：从 history 回填「上次发到邮箱的日期」，否则公平轮转会从零开始
                conn.execute(
                    "UPDATE words SET last_sent = COALESCE(("
                    "  SELECT MAX(h.day) FROM history h"
                    "  WHERE h.word_id = words.id AND h.action = 'send'), '')"
                )
            conn.commit()
    hcols = {row["name"] for row in conn.execute("PRAGMA table_info(history)")}
    if "at" not in hcols:
        conn.execute("ALTER TABLE history ADD COLUMN at TEXT DEFAULT ''")
        conn.commit()
    return conn


def log_action(conn, day, word_id, word, action, stage, detail=""):
    conn.execute(
        "INSERT INTO history (day, at, word_id, word, action, stage, detail)"
        " VALUES (?,?,?,?,?,?,?)",
        (day, datetime.now().strftime("%H:%M:%S"), word_id, word, action, stage, detail),
    )


# ---------------------------------------------------------------- 词条解析

PHONETIC_RE = re.compile(r"^[/\[\uff0f](.+?)[/\]\uff0f]\s*")
# 词头：普通单词、含数字的（MP3 / 3D / B2B）、带连字符或撇号的（e-mail / don't）
WORD_RE = re.compile(r"^((?:\d+[A-Za-z]|[A-Za-z])[A-Za-z0-9\-'’.]*)\s*(.*)$")
WORD_ONLY_RE = re.compile(r"(?:\d+[A-Za-z]|[A-Za-z])[A-Za-z0-9\-'’. ]*")
# 备注（第 4 段）的常见开头，用来区分「备注」和「第二个释义」
NOTE_RE = re.compile(
    r"^(例|例句|词根|词族|词源|辨析|注意|搭配|构词|派生|用法|拓展|扩展|联想|记忆|"
    r"同义|近义|反义|提示|变体|复数|时态|⚠️|🔴|🟡|⭐|★)"
)
# 「词性 + 释义」的开头特征（n. / v. / adj. / 或直接是中文），用来判断第一段里是否连写了释义
MEANING_HEAD_RE = re.compile(r"^(?:[A-Za-z]{1,8}\.\s*|[\u4e00-\u9fff（(])")


def normalize_key(word: str) -> str:
    return re.sub(r"\s+", " ", word.strip().lower())


def parse_word_line(raw: str):
    """把一行文本解析成 (word, phonetic, meaning, note)，无法解析返回 None。

    支持的写法：
        abandon
        abandon v. 放弃，抛弃
        abandon /əˈbændən/ v. 放弃
        abandon | /əˈbændən/ | v. 放弃，抛弃      ← 推荐，最明确
        abandon | /əˈbændən/ | v. 放弃 | 词根：…  ← 第 4 段是备注/例句，会显示在答案区
        abandon<Tab>/əˈbændən/<Tab>v. 放弃
        1. abandon v. 放弃                          ← 自动去掉序号
        take off | v. 起飞，脱下                     ← 词组用 | 分隔
    """
    line = (raw or "").strip().lstrip("\ufeff")
    if not line or line.startswith("#") or line.startswith("//"):
        return None
    # 去掉 "【2024年6月真题】" "[高频词]" "Day 3:" "第 5 天" 之类的前缀
    line = re.sub(r"^[【\[（(][^】\]）)]{0,24}[】\]）)]\s*", "", line)
    line = re.sub(r"^(?:day|unit|lesson|list|part)\s*\d+\s*[:：.、)\-]?\s*", "", line, flags=re.I)
    line = re.sub(r"^第\s*\d+\s*[天课单元册]\s*[:：.、)\-]?\s*", "", line)
    # 去掉 "1." "2、" "3)" "1 " 之类的前缀
    line = re.sub(r"^\s*\d{1,3}\s*[.、)．:：]\s*", "", line).strip()
    line = re.sub(r"^\s*\d{1,3}\s+", "", line).strip()
    # 去掉 "·" "-" "•" "🔴" "⭐" 之类的项目符号
    line = re.sub(r"^[\s\-*•·🔴🟡⭐★☆]+\s*", "", line).strip()
    if not line:
        return None

    word = phonetic = meaning = note = ""

    if "\t" in line:
        parts = [p.strip() for p in line.split("\t") if p.strip()]
    elif "|" in line or "｜" in line:
        parts = [p.strip() for p in re.split(r"[|｜]", line) if p.strip()]
    else:
        parts = None

    if parts:
        # 第一段里可能连着写了释义（"procedure n. 程序 | 词根：…"），
        # 但如果后面跟的是普通单词（"take off | v. 起飞"），那就是词组，整段都算词头
        head = parts[0]
        hm = WORD_RE.match(head)
        word = head
        rest = list(parts[1:])
        if hm and MEANING_HEAD_RE.match(hm.group(2).strip()):
            word = hm.group(1)
            rest = [hm.group(2).strip()] + rest
        if rest and PHONETIC_RE.match(rest[0]):
            phonetic = PHONETIC_RE.match(rest[0]).group(1).strip()
            rest = rest[1:]
        if len(rest) >= 2:          # 最后一段当备注/例句
            note = rest[-1]
            # 判定是不是备注：以常见标记开头，或者本来就是「单词|音标|释义|备注」四段式；
            # 否则（例如 "base | 基础 | 基地" 两个释义）仍当作释义的一部分
            if NOTE_RE.match(note) or len(parts) >= 4:
                rest = rest[:-1]
            else:
                note = ""
        meaning = " / ".join(rest)
    else:
        m = WORD_RE.match(line)
        if not m:
            return None
        word = m.group(1)
        rest = m.group(2).strip()
        pm = PHONETIC_RE.match(rest)
        if pm:
            phonetic = pm.group(1).strip()
            rest = rest[pm.end():].strip()
        meaning = rest

    meaning = re.sub(r"^[\s|,，:：=\-—–]+", "", meaning).strip()
    meaning = re.sub(r"\s+", " ", meaning)
    note = re.sub(r"\s+", " ", note).strip()
    word = word.strip()
    if not word or not re.search(r"[A-Za-z]", word):
        return None
    return word, phonetic, meaning, note


def extract_words_from_text(text: str):
    """从整段文本里抽取词条，返回 (词条列表, 没能识别的行)。

    除了一行一个词条，还兼容「abandon, benefit, conflict」这种一行多个纯单词的写法；
    但只要这一行里有中文释义，就按「一整行 = 一个词条」处理，避免把释义里的逗号当分隔符。
    """
    items, skipped = [], []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue

        # 纯英文 + 有逗号/顿号 + 没有 | 或 Tab → 认为是一串单词，拆开逐个处理
        if (
            not re.search(r"[\u4e00-\u9fff]", line)
            and not re.search(r"[\t|｜]", line)
            and re.search(r"[,，、;；]", line)
        ):
            pieces = [p.strip() for p in re.split(r"[,，、;；]", line) if p.strip()]
            if len(pieces) > 1 and all(WORD_ONLY_RE.fullmatch(p) for p in pieces):
                for piece in pieces:
                    parsed = parse_word_line(piece)
                    if parsed:
                        items.append(parsed)
                continue

        parsed = parse_word_line(raw_line)
        if parsed:
            items.append(parsed)
        else:
            skipped.append(line)
    return items, skipped


# ---------------------------------------------------------------- 调度核心

def intervals(cfg) -> list:
    iv = cfg.get("intervals") or DEFAULT_CONFIG["intervals"]
    return [int(x) for x in iv]


def schedule_first(cfg, day: date) -> str:
    return d2s(day + timedelta(days=intervals(cfg)[0]))


def advance(cfg, row, day: date):
    """记得 → 进入下一阶段；返回 (新stage, 新next_review, 是否毕业)。"""
    iv = intervals(cfg)
    stage = row["stage"] + 1
    if stage >= len(iv):
        return stage, None, True
    return stage, d2s(day + timedelta(days=iv[stage])), False


def demote(cfg, row, day: date):
    """忘记 → 回退两个阶段，明天再来。"""
    iv = intervals(cfg)
    stage = max(0, row["stage"] - 2)
    return stage, d2s(day + timedelta(days=iv[stage])), False


# ---------------------------------------------------------------- 命令：add

def cmd_add(cfg, conn, args):
    day = parse_date(args.date) if args.date else date.today()

    if args.file:
        path = Path(args.file)
        if not path.exists():
            die(f"找不到文件：{path}")
        text = read_text_any(path)
        items, unparsed = extract_words_from_text(text)
    elif args.words:
        items, unparsed = extract_words_from_text("\n".join(args.words))
    else:
        text = sys.stdin.read()
        items, unparsed = extract_words_from_text(text)

    if not items:
        die("没有解析到任何单词。示例：python vocab.py add \"abandon v.放弃\"")

    added, skipped, updated, noted = [], [], [], []
    for word, phonetic, meaning, note in items:
        key = normalize_key(word)
        row = conn.execute("SELECT * FROM words WHERE key = ?", (key,)).fetchone()
        if row:
            if args.update and (meaning or phonetic):
                conn.execute(
                    "UPDATE words SET word=?, phonetic=COALESCE(NULLIF(?,''),phonetic),"
                    " meaning=COALESCE(NULLIF(?,''),meaning),"
                    " extra=COALESCE(NULLIF(?,''),extra) WHERE id=?",
                    (word, phonetic, meaning, note, row["id"]),
                )
                updated.append(word)
            elif note and not (row["extra"] or "").strip():
                # 词已经在库里，但这次带了备注（词根/🔴 重点）→ 补上，不改复习进度
                conn.execute("UPDATE words SET extra=? WHERE id=?", (note, row["id"]))
                noted.append(word)
            else:
                skipped.append(word)
            continue
        cur = conn.execute(
            "INSERT INTO words (key, word, phonetic, meaning, extra, added_date, stage, next_review)"
            " VALUES (?,?,?,?,?,?,0,?)",
            (key, word, phonetic, meaning, note, d2s(day), schedule_first(cfg, day)),
        )
        log_action(conn, d2s(day), cur.lastrowid, word, "add", 0, meaning)
        added.append(word)

    conn.commit()

    # 只有英文、没有释义的单词：交给 AI 补全（可选功能，失败不影响录入）
    if added and not getattr(args, "no_ai", False):
        miss_cols = ["meaning = ''", "phonetic = ''"]
        if cfg.get("ai_examples", True):
            miss_cols.append("example = ''")
        if cfg.get("ai_memory", True):
            miss_cols.append("memory = ''")
        miss_sql = " OR ".join(miss_cols)
        pending = conn.execute(
            f"SELECT COUNT(*) c FROM words WHERE added_date = ? AND ({miss_sql})",
            (d2s(day),),
        ).fetchone()["c"]
        if pending and ai_settings(cfg):
            new_rows = conn.execute(
                f"SELECT * FROM words WHERE added_date = ? AND ({miss_sql})",
                (d2s(day),),
            ).fetchall()
            try:
                filled = enrich_words(cfg, conn, new_rows)
            except Exception as exc:  # noqa: BLE001 - AI 只是锦上添花，绝不能挡住录入
                filled = 0
                info(f"   ⚠️ AI 补全出错，已跳过（单词已正常录入）：{type(exc).__name__}: {exc}")
            if filled:
                info(f"   🤖 AI 已补全 {filled} 个单词的音标/释义/例句/记忆法")
        elif pending:
            info(f"   ℹ️ 有 {pending} 个单词还没有释义 —— 在 config.json 里填上 ai_api_key，"
                 "以后只发英文单词就能自动补全音标和释义。")

    first_review = d2s(day + timedelta(days=intervals(cfg)[0]))
    info(f"✅ 本次录入 {len(added)} 个新词" + (f"，跳过重复 {len(skipped)} 个" if skipped else ""))
    if updated:
        info(f"   ↻ 更新释义 {len(updated)} 个：{', '.join(updated)}")
    if noted:
        info(f"   📝 给已有单词补上备注 {len(noted)} 个：{', '.join(noted)}")
    if skipped:
        info(f"   （重复未录入：{', '.join(skipped[:15])}{' …' if len(skipped) > 15 else ''}）")
    if added:
        preview = "、".join(added[:12]) + (" …" if len(added) > 12 else "")
        info(f"   新增：{preview}")
    if unparsed:
        info(f"   ⚠️ 有 {len(unparsed)} 行没能识别成单词（已跳过，请检查格式）：")
        for bad in unparsed[:10]:
            info(f"        {bad}")
        if len(unparsed) > 10:
            info(f"        …另外 {len(unparsed) - 10} 行")
    total = conn.execute("SELECT COUNT(*) c FROM words").fetchone()["c"]
    today_iso = d2s(date.today())
    if first_review <= today_iso:
        when = "日期已经过了，下次发信时会一起发给你"
    elif first_review == d2s(date.today() + timedelta(days=1)):
        when = "明天早上会自动发到你邮箱"
    else:
        when = "那天早上会自动发到你邮箱"
    info(f"📚 累计词库 {total} 个；这批词的首次复习安排在 {first_review}（{when}）")
    return 0


# ---------------------------------------------------------------- 命令：inbox

def cmd_inbox(cfg, conn, args):
    """把 inbox 文件夹里的单词文件一次性全部导入（不用记文件名）。"""
    from types import SimpleNamespace

    inbox = resolve_dir(cfg, "inbox_dir")
    exts = (".txt", ".md", ".csv")
    all_files = [p for p in inbox.iterdir() if p.is_file() and not p.name.startswith(".")]
    files = sorted(p for p in all_files if p.suffix.lower() in exts)

    if not files:
        if all_files:
            info(f"📂 inbox 里有 {len(all_files)} 个文件，但都不是文本文件：")
            for p in all_files[:10]:
                info(f"   · {p.name}")
            info("   请用「记事本」另存为 .txt 再试一次（Word 的 .docx 读不了）。")
        else:
            info(f"📂 文件夹还是空的：{inbox}")
            info("   用记事本新建一个 txt，一行一个或一串单词写进去、保存到这个文件夹就行。")
        return 0

    state_path = resolve_dir(cfg, "data_dir") / "imported.json"
    try:
        imported = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(imported, dict):
            imported = {}
    except (OSError, json.JSONDecodeError):
        imported = {}

    pending = files if args.force else [p for p in files if p.name not in imported]
    if not pending:
        info(f"📂 inbox 里的 {len(files)} 个文件都已经导入过了（要重新导入就加 --force）：")
        for p in files:
            rec = imported.get(p.name) or {}
            info(f"   · {p.name}　{rec.get('date', '?')} 入库　{rec.get('added', '?')} 个新词")
        return 0

    info(f"📥 待导入 {len(pending)} 个文件（导入过的会自动跳过）")
    grand_total = 0
    for p in pending:
        # 文件名里带 2026-10-15 / 2026.10.15 这种日期就按它入库，否则算今天
        day = date.today()
        m = re.search(r"(\d{4})[-_.](\d{1,2})[-_.](\d{1,2})", p.stem)
        if m:
            try:
                day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass
        before = conn.execute("SELECT COUNT(*) c FROM words").fetchone()["c"]
        info("")
        info(f"📄 {p.name}　（按 {d2s(day)} 入库）")
        sub = SimpleNamespace(file=str(p), words=[], update=args.update,
                              no_ai=getattr(args, "no_ai", False), date=d2s(day))
        cmd_add(cfg, conn, sub)
        added = conn.execute("SELECT COUNT(*) c FROM words").fetchone()["c"] - before
        grand_total += added
        imported[p.name] = {
            "date": d2s(day),
            "added": added,
            "imported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    state_path.write_text(json.dumps(imported, ensure_ascii=False, indent=2), encoding="utf-8")
    info("")
    if grand_total:
        total = conn.execute("SELECT COUNT(*) c FROM words").fetchone()["c"]
        info(f"✅ 本次共导入 {grand_total} 个新词，累计词库 {total} 个，明早的复习邮件会自动带上它们。")
    else:
        info("ℹ️ 没有新词（文件里的词都已经在词库里了）。")
    return 0


# ---------------------------------------------------------------- 取待复习

def fetch_due(cfg, conn, day: date, cap_scale: float = 1.0):
    # 排序规则：
    #   ① 「忘过且还没重新通过」的词优先（最需要再来一遍）
    #   ② 从没发到过邮箱的词其次（它们还没开始复习周期）
    #   ③ 其它按期排队
    # 每档内部按「上次发到邮箱的日期」升序 —— 保证公平轮转，不会天天只发同一小撮
    rows = conn.execute(
        "SELECT * FROM words WHERE graduated = 0 AND next_review IS NOT NULL AND next_review <= ?"
        " ORDER BY CASE"
        "   WHEN stage = 0 AND forget_count > 0 THEN 0"
        "   WHEN last_sent IS NULL OR last_sent = '' THEN 1"
        "   ELSE 2 END,"
        " last_sent ASC, next_review ASC, stage ASC, id ASC",
        (d2s(day),),
    ).fetchall()
    cap = int(cfg.get("daily_cap") or 0)
    if cap > 0 and len(rows) > cap:
        rows, overflow = list(rows[:cap]), list(rows[cap:])
    else:
        rows, overflow = list(rows), []
    # 疲惫降级：直接按「今天这批」的一半砍，跟 daily_cap 有没有卡住无关
    scale = max(0.1, min(1.0, float(cap_scale)))
    if scale < 1.0 and rows:
        keep = max(1, int(round(len(rows) * scale)))
        if keep < len(rows):
            overflow = rows[keep:] + overflow
            rows = rows[:keep]
    return rows, overflow


def fetch_new_today(conn, day: date) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM words WHERE added_date = ?", (d2s(day),)
    ).fetchone()["c"]


def last_feedback_day(conn):
    """上一次「回过执」是哪天（记得/忘记/毕业都算）。"""
    row = conn.execute(
        "SELECT MAX(day) AS d FROM history"
        " WHERE action IN ('remember', 'forget', 'graduate')"
    ).fetchone()
    raw = row["d"] if row else None
    if not raw:
        return None
    try:
        return parse_date(raw)
    except ValueError:
        return None


def fatigue_state(cfg, conn, day: date):
    """连续几天收到信却没回执 → 说明堆积了，自动减量，别把人劝退。

    返回 (词量缩放比例, 距上次回执多少天)；正常情况是 (1.0, gap)。
    """
    last = last_feedback_day(conn)
    if last is None:
        return 1.0, 0
    gap = (day - last).days
    if gap < 3:
        return 1.0, gap
    # 这几天里确实发过信，才说明是「收到没回」而不是「还没开始」
    sent_between = conn.execute(
        "SELECT COUNT(*) c FROM daily WHERE day > ? AND day <= ?",
        (d2s(last), d2s(day)),
    ).fetchone()["c"]
    if not sent_between:
        return 1.0, gap
    return 0.5, gap


def overall_stats(conn):
    total = conn.execute("SELECT COUNT(*) c FROM words").fetchone()["c"]
    graduated = conn.execute("SELECT COUNT(*) c FROM words WHERE graduated=1").fetchone()["c"]
    active = total - graduated
    return total, active, graduated


def streak_days(conn, day: date) -> int:
    days = {r["day"] for r in conn.execute("SELECT DISTINCT day FROM history").fetchall()}
    n = 0
    cur = day
    while d2s(cur) in days:
        n += 1
        cur -= timedelta(days=1)
    return n


def group_by_stage(rows):
    groups = {}
    for r in rows:
        groups.setdefault(r["stage"], []).append(r)
    return dict(sorted(groups.items()))


# ---------------------------------------------------------------- 邮件正文

CSS = """
body{margin:0;padding:0;background:#f4f6fa;}
.wrap{max-width:680px;margin:0 auto;padding:18px 14px 40px;
      font-family:-apple-system,'Segoe UI','Microsoft YaHei',Helvetica,Arial,sans-serif;
      color:#22262e;line-height:1.6;}
.card{background:#ffffff;border-radius:12px;padding:20px 20px 16px;margin-bottom:14px;
      box-shadow:0 1px 3px rgba(20,30,60,.08);}
.hero{background:#2f5bd7;background-image:linear-gradient(135deg,#2f5bd7,#5b8def);color:#fff;}
.hero h1{margin:0 0 6px;font-size:20px;letter-spacing:.5px;}
.hero p{margin:0;font-size:13px;opacity:.92;}
.stats{width:100%;border-collapse:collapse;margin-top:14px;}
.stats td{text-align:center;padding:8px 4px;background:rgba(255,255,255,.14);border-radius:8px;}
.stats .n{display:block;font-size:22px;font-weight:700;line-height:1.2;}
.stats .l{display:block;font-size:11px;opacity:.9;margin-top:2px;}
h2{font-size:16px;margin:0 0 12px;padding-left:10px;border-left:4px solid #2f5bd7;}
h3{font-size:13px;color:#5a6478;margin:16px 0 8px;font-weight:600;}
h3:first-of-type{margin-top:4px;}
ol.test{margin:0;padding-left:26px;}
ol.test li{margin:0 0 9px;font-size:17px;line-height:1.5;}
ol.test .ph{color:#8a93a6;font-size:12px;margin-left:7px;}
.ans{margin:0;}
.ans .row{padding:9px 0 10px;border-bottom:1px solid #eef1f7;}
.ans .row:last-child{border-bottom:none;}
.ans .hd{font-size:17px;color:#1c2b52;line-height:1.45;}
.ans .num{display:inline-block;min-width:24px;color:#b3bac9;font-size:12px;
          font-variant-numeric:tabular-nums;}
.ans .ph{color:#8a93a6;font-size:12px;margin-left:7px;}
.ans .mn{font-size:14px;color:#22262e;margin:3px 0 0 24px;line-height:1.55;}
.ex{color:#8a93a6;font-size:12px;margin-top:3px;line-height:1.5;}
.memo{color:#7a5200;background:#fff7e0;border-left:3px solid #f0b429;border-radius:4px;
      padding:3px 8px;margin-top:4px;font-size:12px;line-height:1.5;}
.tip{background:#fff8e6;border:1px solid #ffe2a8;border-radius:10px;padding:12px 14px;
     font-size:13px;color:#6b5320;}
.tip b{color:#8a5a00;}
.note{font-size:12px;color:#8a93a6;text-align:center;margin-top:6px;}
.badge{display:inline-block;background:#eef2ff;color:#2f5bd7;border-radius:20px;
       padding:2px 10px;font-size:11px;margin-left:6px;}
.overdue{color:#d14343;font-size:11px;margin-left:6px;}
code{background:#f0f3f9;border-radius:4px;padding:1px 5px;font-size:12px;color:#33405c;}
"""


def render_body(cfg, rows, overflow, day: date, stats, study_day: int, fatigue=None):
    total, active, graduated = stats
    groups = group_by_stage(rows)
    fatigue_days = fatigue or 0

    # ---------- 纯文本版 ----------
    countdown = days_to_exam(cfg, day)
    lines = [
        f"四级单词复习 · {day.year}-{day.month:02d}-{day.day:02d} 周{WEEKDAY_CN[day.weekday()]}",
        f"今日复习 {len(rows)} 词 | 累计 {total} 词 | 已掌握 {graduated} 词 | 连续打卡 {study_day} 天",
    ]
    if countdown is not None:
        lines.append(f"距四级考试（{cfg.get('exam_date')}）还有 {countdown} 天")
    lines += [
        "=" * 46,
        "",
        "【第一步】主动回忆：先只看英文，想中文意思，想不起来的打勾。",
        "",
    ]
    idx = 0
    for stage, items in groups.items():
        lines.append(f"-- {STAGE_LABEL.get(stage, '复习')}｜{len(items)} 词 --")
        for r in items:
            idx += 1
            ph = f"  /{r['phonetic']}/" if r["phonetic"] else ""
            lines.append(f"{idx:>3}. {r['word']}{ph}")
        lines.append("")
    lines += ["【第二步】对照答案 + 记忆法，忘记的记下来。", ""]
    idx = 0
    for stage, items in groups.items():
        lines.append(f"-- {STAGE_LABEL.get(stage, '复习')} --")
        for r in items:
            idx += 1
            ph = f" /{r['phonetic']}/" if r["phonetic"] else ""
            lines.append(f"{idx:>3}. {r['word']}{ph}  {r['meaning'] or '（未填释义）'}")
            if (r["extra"] or "").strip():
                lines.append(f"      {r['extra'].strip()}")
            if (r["example"] or "").strip():
                lines.append(f"      例：{r['example'].strip()}")
            if (r["memory"] or "").strip():
                lines.append(f"      记：{r['memory'].strip()}")
        lines.append("")
    if overflow:
        lines.append(
            f"※ 今日到期词较多，按上限保留 {len(rows)} 个，另有 {len(overflow)} 个顺延到明天。"
        )
        lines.append("")
    if fatigue_days >= 3:
        lines += [
            f"※ 看你 {fatigue_days} 天没回执了，今天只给你 {len(rows)} 个 —— 先找回节奏，"
            "回一封「都记得」就恢复原量。",
            "",
        ]
    lines += [
        "【第三步】回执（手机直接「回复」本邮件，正文写一行就行）：",
        "    忘记：abandon, benefit        ← 这些回退两档，明天重来",
        "    忘了 3 12 27                  ← 懒得打字就只回编号（上面 ① 里的序号）",
        "    都记得                        ← 其余自动升级到下一个间隔",
        "    （引用的原文程序会自动忽略；电脑上也可以双击「回执.bat」）",
        "",
        "【手机录新词】两种都行：",
        "    ① 拍书页：把图片当附件发过来，程序自动识别图里的单词 / 音标 / 释义；",
        "    ② 手打：正文第一行写「新词：」，下面一行一个，例如：",
        "    新词：",
        "    adopt",
        "    abandon v. 放弃",
        "    （只写英文也行，程序自动补音标 / 释义 / 记忆法）",
        "",
        "今天记得的单词，下次复习间隔会拉长到下一档：1→2→4→7→15→30→60 天。",
    ]
    new_target = int(cfg.get("new_per_day") or 0)
    if new_target:
        lines += [
            "",
            f"【今日新词】目标 {new_target} 个：背完发一封「新词：」邮件（或丢进 inbox 文件夹），"
            "明早的邮件会自动把它们排进第一次复习。",
        ]
    text_body = "\n".join(lines)

    # ---------- HTML 版 ----------
    def test_block():
        out, i = [], 0
        for stage, items in groups.items():
            out.append(f"<h3>{STAGE_LABEL.get(stage, '复习')} · {len(items)} 词</h3>")
            out.append('<ol class="test" start="%d">' % (i + 1))
            for r in items:
                i += 1
                ph = (f'<span class="ph">/{html_escape(r["phonetic"])}/</span>'
                      if r["phonetic"] else "")
                out.append(f"<li>{html_escape(r['word'])}{ph}</li>")
            out.append("</ol>")
        return "".join(out)

    def answer_block():
        # 纵向排版（不用三列表格）：手机上 390px 宽也不会挤成一团
        out, i = [], 0
        for stage, items in groups.items():
            out.append(f"<h3>{STAGE_LABEL.get(stage, '复习')} · {len(items)} 词</h3>")
            out.append('<div class="ans">')
            for r in items:
                i += 1      # 序号与上面「① 主动回忆」一一对应
                ph = (f'<span class="ph">/{html_escape(r["phonetic"])}/</span>'
                      if r["phonetic"] else "")
                meaning = html_escape(r["meaning"] or "（未填释义）")
                note = (r["extra"] or "").strip()
                example = (r["example"] or "").strip()
                memory = (r["memory"] or "").strip()
                extra = ""
                if note:
                    extra += f'<div class="ex">{html_escape(note)}</div>'
                if example:
                    extra += f'<div class="ex">例：{html_escape(example)}</div>'
                if memory:
                    extra += f'<div class="memo">🧠 {html_escape(memory)}</div>'
                out.append(
                    f'<div class="row"><div class="hd"><span class="num">{i}</span>'
                    f'<b>{html_escape(r["word"])}</b>{ph}</div>'
                    f'<div class="mn">{meaning}{extra}</div></div>'
                )
            out.append("</div>")
        return "".join(out)

    overflow_html = ""
    if overflow:
        overflow_html = (
            f'<div class="tip">⚠️ 今天到期的单词有点多（共 {len(rows) + len(overflow)} 个），'
            f"为了保证质量，本次只发了前 <b>{len(rows)}</b> 个，另外 <b>{len(overflow)}</b> "
            f"个自动顺延到明天。</div>"
        )

    countdown_html = (
        f"　·　距考试 <b>{countdown}</b> 天" if countdown is not None else ""
    )

    html_body = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>四级单词复习</title><style>{CSS}</style></head>
<body><div class="wrap">

  <div class="card hero">
    <h1>四级单词・今日复习</h1>
    <p>{day.year} 年 {day.month} 月 {day.day} 日 周{WEEKDAY_CN[day.weekday()]}　·　坚持打卡第 {study_day} 天{countdown_html}</p>
    <table class="stats"><tr>
      <td><span class="n">{len(rows)}</span><span class="l">今日复习</span></td>
      <td><span class="n">{total}</span><span class="l">累计词库</span></td>
      <td><span class="n">{graduated}</span><span class="l">已掌握</span></td>
      <td><span class="n">{active}</span><span class="l">在学中</span></td>
    </tr></table>
  </div>

  <div class="card">
    <h2>① 主动回忆（先别往下看）</h2>
    <p style="font-size:13px;color:#5a6478;margin:0 0 14px;">
      遮住下面这段，只读英文、心里（或纸上）说出中文意思。<b>回忆</b>这个动作本身才是记忆的关键，
      想不起来也别急着翻 —— 先卡 5 秒。回执时只报 <b>编号</b> 最省事：<code>忘了 3 12 27</code>
    </p>
    {test_block()}
  </div>

  <div class="card">
    <h2>② 对照答案 + 记忆法</h2>
    <p style="font-size:12px;color:#8a93a6;margin:0 0 6px;">编号和上面 ① 一一对应，想起来没想起来都能立刻对上。</p>
    {answer_block()}
  </div>

  {f'<div class="card">{overflow_html}</div>' if overflow_html else ''}

  {f'<div class="card tip">※ 看你 <b>{fatigue_days}</b> 天没回执了，今天只给你 <b>{len(rows)}</b> 个 —— '
   '先找回节奏，回一封「都记得」就恢复原量。</div>' if fatigue_days >= 3 else ''}

  <div class="card tip">
    <b>③ 回执：手机上直接回复这封邮件就行</b><br>
    看完答案，<b>回复本邮件</b>，正文只写一行：<br>
    <code>忘记：abandon, benefit</code>　或　<code>都记得</code><br>
    <b>懒得打字就只回编号</b>：<code>忘了 3 12 27</code>（就是 ① 里的序号）<br><br>
    程序会自动读你的回信（引用的原文会忽略）：忘的词<b>回退两档、明天重来</b>，
    其余自动升级到下一个间隔（1 → 2 → 4 → 7 → 15 → 30 → 60 天）。
  </div>

  {'<div class="card" style="font-size:14px;color:#5a6478;">'
   '<b style="color:#22262e;">📮 手机录新词（也同样发邮件）</b><br>'
   '<b>最省事：把书页拍下来当图片发过来</b> —— 程序用 AI 把图里的单词 / 音标 / 释义读出来，'
   '自动入库（一张图几十个词都行，不用打字）。<br><br>'
   '也可以手打：新写一封邮件（收件人就填你自己），正文第一行写 <code>新词：</code>，下面一行一个：<br>'
   '<code>新词：<br>adopt<br>abandon v. 放弃</code><br>'
   '只写英文也行，程序会自动补音标 / 释义 / 记忆法，明早的邮件就排进第一次复习。</div>'}

  {'<div class="card" style="font-size:14px;color:#5a6478;">'
   f'<b style="color:#22262e;">今日新词目标：{new_target} 个</b><br>'
   f'背完把那 {new_target} 个词发成「新词：」邮件（或丢进 <code>inbox</code> 文件夹），'
   '明早的邮件会自动把它们排进第一次复习。</div>' if new_target else ''}

  <div class="card" style="font-size:13px;color:#5a6478;">
    <b style="color:#22262e;">今天的复习方法</b><br>
    1. 早上先做一遍主动回忆，把卡壳的词抄到一张纸上；<br>
    2. 中午/睡前各扫一遍这张纸（这叫「间隔提取」，比连续背 10 遍管用）；<br>
    3. 每个词看一眼「怎么记」（词根/联想），能自己复述出「为什么是这个意思」才算真记住；<br>
    4. 能拼写出来的词，才算真的会 —— 四级有 15% 的分数丢在拼写上。
  </div>

  <div class="note">由本地单词复习程序自动生成 · 词库文件 data/words.db · 回复本邮件会自动处理成回执（记得 / 忘记）</div>
</div></body></html>"""

    return text_body, html_body


# ---------------------------------------------------------------- 发送邮件

def build_message(cfg, subject, text_body, html_body) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((str(cfg.get("sender_name") or "单词复习助手"), cfg["sender"]))
    recipients = cfg.get("recipients") or []
    if isinstance(recipients, str):
        recipients = [recipients]
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    # Date / Message-ID 缺失容易被当成垃圾邮件，这里显式补上
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=str(cfg["sender"]).split("@")[-1] or "localhost")
    msg.set_content(text_body, charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")
    return msg


def send_email(cfg, msg: EmailMessage) -> None:
    host = cfg["smtp_host"]
    port = int(cfg["smtp_port"])
    code = os.environ.get("VOCAB_AUTH_CODE") or str(cfg.get("auth_code") or "")
    sender = cfg["sender"]
    if code.strip() in PLACEHOLDER_CODES:
        die(
            "还没有配置 QQ 邮箱授权码，无法发送邮件。\n"
            f"    请打开 {CONFIG_PATH}，把 auth_code 改成你的 16 位授权码。\n"
            "    获取方法见 README.md（QQ邮箱 → 设置 → 账号 → 开启 SMTP 服务 → 生成授权码）。",
            code=3,
        )
    try:
        if cfg.get("smtp_ssl", True):
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as server:
                server.login(sender, code.strip())
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as server:
                server.ehlo()
                if cfg.get("smtp_starttls", True):
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                server.login(sender, code.strip())
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        die(
            "SMTP 登录失败：授权码不对（注意不是 QQ 密码，是 16 位授权码；\n"
            "    若刚生成，等 1~2 分钟再试，或在 QQ 邮箱里重新生成一个）。",
            code=4,
        )
    except (smtplib.SMTPException, OSError) as exc:
        die(f"发送失败：{type(exc).__name__}: {exc}", code=5)


# ---------------------------------------------------------------- 收信（IMAP）
#
# 手机端的闭环就靠这一段：复习完直接「回复」那封复习邮件（正文写「忘了：xxx」或
# 「都记得」），或者新写一封以「新词：」开头的邮件录入新词。程序隔一会儿登录一次
# 邮箱（每天 07:00 发信前必查一次），把回信读回来更新复习进度 —— 全程不用开电脑。

MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# 回信里这些行之后都是引用的原文，一律不看（QQ / 网易 / Gmail 的常见写法）
_QUOTE_PATTERNS = [
    re.compile(r"^-{2,}\s*(?:原始邮件|回复的原邮件|original message)\s*-{2,}", re.I),
    re.compile(r"^-{2,}\s*(?:forwarded message|转发的邮件|转发邮件)\s*-{2,}", re.I),
    re.compile(r"^_{10,}$"),
    re.compile(r"^(?:发件人|from)\s*[:：]", re.I),
    re.compile(r"^在.{0,90}写道\s*[:：]?\s*$"),
    re.compile(r"^on\s.{0,140}wrote\s*[:：]?\s*$", re.I),
]

_REPLY_PREFIX_RE = re.compile(r"^\s*(?:re|回复|答复|sv)\s*[:：]", re.I)
_REVIEW_SUBJECT_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_NEW_WORDS_RE = re.compile(r"^(?:新词|新单词|今日新词|录入|new\s*words?)\s*[:：]\s*(.*)$", re.I)
_FORGOT_RE = re.compile(
    r"^(?:忘了|忘记|没记住|没想起来|想不起来|不记得|错词|错的词|forgot|forgotten)"
    r"\s*[:：]?\s*(.*)$",
    re.I,
)
_ALL_OK_RE = re.compile(
    r"^(?:都记得|都记得了|都记住了|全记得|全记得了|全记住了|全都记得|全都记住了|全部记得"
    r"|全对|全对了|都对了|记得|记得了|没问题|ok|okay|all remembered)"
    r"[\s。．.!！~～,，]*$",
    re.I,
)
_SELF_MARK = "由本地单词复习程序自动生成"


def get_meta(conn, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))
    conn.commit()


def _imap_since(day: date) -> str:
    return f"{day.day:02d}-{MONTH_ABBR[day.month - 1]}-{day.year}"


def imap_target(cfg):
    """收信服务器地址：优先 imap_host，没有就从 smtp_host 推（smtp.x → imap.x）。"""
    host = str(cfg.get("imap_host") or "").strip()
    if not host:
        smtp = str(cfg.get("smtp_host") or "").strip()
        host = smtp.replace("smtp.", "imap.", 1) if smtp.startswith("smtp.") else smtp
    use_ssl = bool(cfg.get("imap_ssl", True))
    port = int(cfg.get("imap_port") or (993 if use_ssl else 143))
    return host, port, use_ssl


def imap_login(cfg):
    host, port, use_ssl = imap_target(cfg)
    if not host:
        raise RuntimeError("config.json 里没有 imap_host，也没法从 smtp_host 推断")
    code = os.environ.get("VOCAB_AUTH_CODE") or str(cfg.get("auth_code") or "")
    if code.strip() in PLACEHOLDER_CODES:
        raise RuntimeError("还没有填写邮箱授权码（config.json 的 auth_code）")
    if use_ssl:
        box = imaplib.IMAP4_SSL(host=host, port=port, timeout=30)
    else:
        box = imaplib.IMAP4(host=host, port=port, timeout=30)
        try:
            box.starttls()
        except Exception:  # noqa: BLE001 - 有些服务器不支持 STARTTLS，能连就行
            pass
    try:
        box.login(cfg["sender"], code.strip())
    except imaplib.IMAP4.error as exc:
        raise RuntimeError(
            f"IMAP 登录失败：{exc}\n"
            "    多半是邮箱没开 IMAP 服务，或授权码不对（QQ 邮箱：设置 → 账号 → "
            "开启 IMAP/SMTP 服务）。"
        ) from exc
    return box


def _fetch_raw(box, num) -> bytes:
    return _fetch_part(box, num, "(BODY.PEEK[])")


def _fetch_part(box, num, what: str) -> bytes:
    typ, data = box.fetch(num, what)
    if typ != "OK":
        return b""
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return b""


def _fetch_headers(box, num) -> bytes:
    """只取头（Message-ID 等）。带大附件的邮件不必每 10 分钟整封下载一遍。"""
    return _fetch_part(
        box, num,
        "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID DATE SUBJECT FROM)])",
    )


def _msg_text(msg) -> str:
    """取邮件正文纯文本（HTML 邮件自动去标签）。"""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001 - 异常邮件不该让整个收信流程崩
        part = None
    if part is None:
        return ""
    ctype = part.get_content_type()
    try:
        text = part.get_content()
    except Exception:  # noqa: BLE001
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", "replace")
    if not isinstance(text, str):
        text = str(text)
    if ctype == "text/html":
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>|</h\d>", "\n", text)
        text = re.sub(r"(?s)<[^>]+>", "", text)
        text = html_unescape(text)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def strip_quoted(text: str) -> str:
    """砍掉回信里引用的原文，只留用户自己写的那几行。"""
    lines = []
    for line in (text or "").splitlines():
        s = line.strip()
        if any(p.match(s) for p in _QUOTE_PATTERNS):
            break
        if s.startswith(">"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _english_tokens(text: str):
    out = []
    for piece in re.split(r"[,，、;；/|｜\s]+", text or ""):
        piece = piece.strip(" .\"'()[]{}")
        if piece and re.fullmatch(r"[A-Za-z][A-Za-z\-'’.]{0,40}", piece):
            out.append(piece)
    return out


def _parse_numbers(text: str):
    """「3 12 27」「3,12」「#3 #12」→ [3, 12, 27]。"""
    out = []
    for piece in re.split(r"[\s,，、#]+", text or ""):
        piece = piece.strip()
        if piece.isdigit() and 1 <= int(piece) <= 999:
            out.append(int(piece))
    return out


def parse_mail_body(text: str) -> dict:
    """从「用户自己写的那部分」里认出指令。

    支持：
        忘了：abandon, benefit      /  忘记: xxx  /  forgot: xxx
        忘了 3 12 27                （只回编号，对应邮件 ① 里的序号）
        都记得 / 全记得 / 全对
        新词：                       （后面一行一个，或同一行逗号分隔）
    """
    res = {"forgot": [], "forgot_numbers": [], "all_remembered": False, "new_words": ""}
    lines = text.splitlines()
    i = scanned = 0
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if not s:
            continue
        scanned += 1
        if scanned > 30:            # 只看开头，防止把引用/模板里的示例当成指令
            break

        m = _NEW_WORDS_RE.match(s)
        if m:
            chunk = []
            if m.group(1).strip():
                chunk.append(m.group(1).strip())
            while i < len(lines):
                nxt = lines[i].strip()
                if not nxt:
                    if chunk:
                        break
                    i += 1
                    continue
                if len(nxt) > 80 or _FORGOT_RE.match(nxt) or _ALL_OK_RE.match(nxt):
                    break
                chunk.append(nxt)
                i += 1
            if chunk:
                res["new_words"] = "\n".join(chunk)
            continue

        m = _FORGOT_RE.match(s)
        if m:
            rest = m.group(1).strip()
            # 「忘了：」单独一行，下一行是编号
            if not rest and i < len(lines):
                nxt = lines[i].strip()
                if nxt and re.fullmatch(r"[\d\s,，、#]+", nxt):
                    rest = nxt
                    i += 1
            # 纯编号：整个剩余部分只有数字/分隔符（避免把「忘了 3 个词」当成编号 3）
            if rest and re.fullmatch(r"[\d\s,，、#]+", rest):
                res["forgot_numbers"].extend(_parse_numbers(rest))
                continue
            words = _english_tokens(rest)
            while i < len(lines):
                nxt = lines[i].strip()
                if not nxt or len(nxt) > 60 or re.search(r"[\u4e00-\u9fff]", nxt):
                    break
                more = _english_tokens(nxt)
                if not more:
                    break
                words.extend(more)
                i += 1
            res["forgot"].extend(words)
            continue

        if _ALL_OK_RE.match(s):
            res["all_remembered"] = True
    res["forgot"] = list(dict.fromkeys(res["forgot"]))
    res["forgot_numbers"] = list(dict.fromkeys(res["forgot_numbers"]))
    return res


def _mail_day(msg) -> date:
    try:
        dt = parsedate_to_datetime(str(msg.get("Date") or ""))
        return dt.astimezone().date() if dt.tzinfo else dt.date()
    except Exception:  # noqa: BLE001
        return date.today()


def _find_review_day(raw_body: str, fallback: date):
    """从引用的原邮件里认出「这是哪天的复习」—— 隔了几天才回信也不会算错天。"""
    m = None
    for line in (raw_body or "").splitlines():
        if "四级" in line or re.search(r"主\s*题\s*[:：]", line):
            found = _REVIEW_SUBJECT_RE.search(line)
            if found:
                m = found
                break
    if not m:
        return None
    month, day_n = int(m.group(1)), int(m.group(2))
    for year in (fallback.year, fallback.year - 1):
        try:
            d = date(year, month, day_n)
        except ValueError:
            continue
        if d <= fallback + timedelta(days=1) and (fallback - d).days <= 60:
            return d
    return None


def _is_own_review(subject: str, msg, raw_body: str = "") -> bool:
    """判断这封是不是我们自己发出去的那封复习邮件（它也会出现在收件箱里）。

    只要带「回复」痕迹（Re: / In-Reply-To / References）就绝不是原件，绝不按原件跳过。
    """
    if _REPLY_PREFIX_RE.match(subject):
        return False
    if msg.get("In-Reply-To") or msg.get("References"):
        return False
    s = subject.replace(" ", "")
    # 旧格式「【四级单词・复习第 N 天】…」和新格式「[四级 82/1800 打卡12天 …]」都认
    if s.startswith(("【四级单词", "【四级", "[四级")):
        return True
    return _SELF_MARK in (raw_body or "")


def _sender_is_me(cfg, msg) -> bool:
    """发件人是不是自己（自己发出的通知/预览邮件，不是回信）。"""
    try:
        addr = parseaddr(str(msg.get("From") or ""))[1].strip().lower()
    except Exception:  # noqa: BLE001
        addr = ""
    return bool(addr) and addr == str(cfg.get("sender") or "").strip().lower()


def _remember_mail(conn, msg_id, uid, day, kind, summary) -> None:
    if isinstance(uid, bytes):
        uid = uid.decode("ascii", "ignore")
    conn.execute(
        "INSERT OR REPLACE INTO mail_seen (msg_id, uid, received, kind, summary, seen_at)"
        " VALUES (?,?,?,?,?,?)",
        (msg_id, str(uid), d2s(day), kind, summary[:300],
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()


def sent_rows(conn, day: date):
    """那天真正发到邮箱的那批词（回执只对它们生效），**保持发信时的顺序**。

    顺序很重要：邮件 ① 区的序号 1..N 就是这里的下标 +1，回信只写编号也能对上。
    """
    sent = conn.execute(
        "SELECT word_id FROM history WHERE day = ? AND action = 'send' ORDER BY id",
        (d2s(day),),
    ).fetchall()
    ids = [h["word_id"] for h in sent if h["word_id"]]
    if not ids:
        return []
    rows = conn.execute(
        "SELECT * FROM words WHERE id IN (%s)" % ",".join("?" * len(ids)), ids
    ).fetchall()
    by_id = {r["id"]: r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def numbers_to_words(scope, numbers):
    """把回信里的编号（从 1 开始，对应邮件 ① 区的序号）翻成单词；越界的忽略。"""
    out = []
    for n in numbers or []:
        if 1 <= int(n) <= len(scope):
            out.append(scope[int(n) - 1]["word"])
    return out


def _apply_words_from_mail(cfg, conn, body: str) -> str:
    # 「新词：」这一行本身不是词条，去掉（一行式「新词：adopt」由上面的解析处理）
    body = re.sub(r"^(?:新词|新单词|今日新词|录入|new\s*words?)\s*[:：]\s*$", "", body,
                  count=1, flags=re.I | re.M)
    items, _skipped = extract_words_from_text(body)
    if not items:
        return "没有识别出单词"
    from types import SimpleNamespace
    ns = SimpleNamespace(file=None, words=[body], date=None, update=False, no_ai=False)
    cmd_add(cfg, conn, ns)
    preview = "、".join(w for w, _p, _m, _n in items[:8])
    return f"新词 {len(items)} 个（{preview}{' …' if len(items) > 8 else ''}）"


# ---------------------------------------------------------------- 拍照片录词（多模态）
#
# 手机上直接拍书页发邮件，比打字快得多。图片交给多模态模型（同一个 ai_api_key），
# 让它把「单词 / 音标 / 中文释义」读出来，再走和文字录入完全一样的入库流程。

IMAGE_MAX_BYTES = 8 * 1024 * 1024
IMAGE_MAX_PER_MAIL = 4
VISION_PROMPT = """你是背单词助手。把图片里出现的所有英语单词条目按顺序识别出来，只输出 JSON 数组，不要任何解释：
[{"word":"endure","phonetic":"ɪnˈdjʊə(r)","meaning":"v. 忍受；容忍"}]
规则：
1. word 只保留英文单词或词组本身，去掉行首编号（如 611.、612、）和词性标记；
2. phonetic 不带两边的 / 或 []，图片里没有就填空字符串；
3. meaning 保留图片里的中文释义，并带上词性（v. / n. / adj. 等）；图里只有英文就留空；
4. 一行里有多个词性（如 "v./n."）就照写；词组（take off）在 word 里保留空格；
5. 图片里没有英语单词就输出 []。"""


def _shrink_image(data: bytes, mime: str, max_edge: int = 1600):
    """把手机拍的几 MB 照片压到几百 KB 再发（没装 Pillow 就原样返回）。"""
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001 - Pillow 是可选加速，不影响功能
        return data, mime or "image/jpeg"
    try:
        img = Image.open(io.BytesIO(data))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, "white")
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        w, h = img.size
        scale = min(1.0, max_edge / max(w, h)) if max_edge else 1.0
        if scale < 0.999:
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82, optimize=True)
        out = buf.getvalue()
        if out and len(out) < len(data):
            return out, "image/jpeg"
    except Exception:  # noqa: BLE001
        pass
    return data, mime or "image/jpeg"


def vision_words(cfg, image_bytes: bytes, mime: str = "image/jpeg", quiet=False):
    """图片 → [(word, phonetic, meaning)]。失败返回 []。"""
    ai = ai_settings(cfg)
    if not ai:
        if not quiet:
            info("   ⚠️ 没配 AI Key，图片识别用不了（config.json 的 ai_api_key）")
        return []
    if not image_bytes:
        return []
    data, mime = _shrink_image(image_bytes, mime, int(cfg.get("photo_max_edge") or 1600))
    b64 = base64.b64encode(data).decode("ascii")
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": VISION_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ],
    }]
    extra = cfg.get("ai_vision_params", DEFAULT_CONFIG["ai_vision_params"])
    for budget in (3000, 6000):
        try:
            # 默认关掉「思考」：识别单词有明确答案，开着会烧掉几千 token、慢 10 倍，
            # 还容易把 JSON 挤没（finish_reason=length、content 为空）。
            text = ai_chat(ai, messages, max_tokens=budget, temperature=0, extra=extra)
        except urllib.error.HTTPError as exc:
            if extra and exc.code in (400, 422):
                # 换的服务商不认这个参数：去掉重试一次
                extra = None
                try:
                    text = ai_chat(ai, messages, max_tokens=budget, temperature=0)
                except Exception as exc2:  # noqa: BLE001
                    if not quiet:
                        info(f"   ⚠️ 图片识别失败：{type(exc2).__name__}: {exc2}")
                    return []
            else:
                if not quiet:
                    info(f"   ⚠️ 图片识别失败：HTTP {exc.code} {exc.reason}")
                return []
        except Exception as exc:  # noqa: BLE001 - 识别失败不能影响其他邮件
            if not quiet:
                info(f"   ⚠️ 图片识别失败：{type(exc).__name__}: {exc}")
            return []
        rows = _extract_json_array(text)
        if rows:
            out = []
            for it in rows:
                if not isinstance(it, dict):
                    continue
                word = str(it.get("word") or "").strip()
                if not word or not re.search(r"[A-Za-z]", word):
                    continue
                out.append((
                    word,
                    str(it.get("phonetic") or "").strip().strip("/[]／［］"),
                    str(it.get("meaning") or "").strip(),
                ))
            return out
        if not (text or "").strip():
            continue    # 可能被推理过程吃掉了 token，加大预算再试一次
        return []
    return []


def photo_lines(items) -> str:
    """[(word, phonetic, meaning)] → 程序能直接解析的文本行。"""
    lines = []
    for word, phonetic, meaning in items:
        word = word.replace("|", " ").strip()
        phonetic = phonetic.replace("|", " ").strip()
        meaning = meaning.replace("|", "/").strip()
        if phonetic and meaning:
            lines.append(f"{word} | /{phonetic}/ | {meaning}")
        elif meaning:
            lines.append(f"{word} | {meaning}")
        elif phonetic:
            lines.append(f"{word} | /{phonetic}/")
        else:
            lines.append(word)
    return "\n".join(lines)


def _mail_images(cfg, msg):
    """取邮件里的图片附件（丢掉太大的、太小的）。"""
    out = []
    limit = int(cfg.get("photo_max_bytes") or IMAGE_MAX_BYTES)
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        ctype = part.get_content_type()
        if not ctype.startswith("image/"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            continue
        if 2000 < len(payload) <= limit:
            out.append((ctype, payload, part.get_filename() or ""))
        if len(out) >= IMAGE_MAX_PER_MAIL:
            break
    return out


def _photo_worth_reading(cfg, msg, subject: str) -> bool:
    """只读「自己发来的」邮件里的图；别把广告邮件里的配图也送去识别。"""
    if _sender_is_me(cfg, msg):
        return True
    return any(k in subject for k in ("新词", "单词", "词汇"))


def _apply_photo(cfg, conn, image_bytes, mime, dry_run=False, quiet=False) -> str:
    items = vision_words(cfg, image_bytes, mime, quiet=quiet)
    if not items:
        return "图片里没认出单词"
    preview = "、".join(w for w, _p, _m in items[:8])
    text = photo_lines(items)
    if dry_run:
        return f"[预览] 图片识别 {len(items)} 个：{preview}{' …' if len(items) > 8 else ''}"
    summary = _apply_words_from_mail(cfg, conn, text)
    return f"{summary}（图片识别 {len(items)} 个，{preview}{' …' if len(items) > 8 else ''}）"


def cmd_photo(cfg, conn, args):
    """本地图片直接录词：python vocab.py photo 图1.jpg 图2.png"""
    total = 0
    for name in args.files:
        path = Path(name)
        if not path.exists():
            info(f"⚠️ 找不到文件：{name}")
            continue
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        info(f"🖼  {path.name}（{path.stat().st_size // 1024} KB）")
        items = vision_words(cfg, path.read_bytes(), mime)
        if not items:
            info("   ✗ 没认出单词")
            continue
        info(f"   认出 {len(items)} 个：" + "、".join(w for w, _p, _m in items))
        if args.dry_run:
            info("   （--dry-run：只预览，没写词库）")
            for line in photo_lines(items).splitlines():
                info("      " + line)
            continue
        _apply_words_from_mail(cfg, conn, photo_lines(items))
        total += len(items)
    if total:
        info(f"✅ 图片录入完成：{total} 个词条")
    return 0


def _apply_feedback_from_mail(cfg, conn, day: date, forgot, all_remembered,
                              no_auto_remember=False, source="邮件") -> str:
    from types import SimpleNamespace
    ns = SimpleNamespace(
        forgot=",".join(forgot) if forgot else None,
        all_remembered=bool(all_remembered),
        ask=False,
        all_due=False,
        no_auto_remember=no_auto_remember,
        source=source,
        date=d2s(day),
    )
    cmd_feedback(cfg, conn, ns)
    if no_auto_remember:
        return f"{d2s(day)} 补报：把 {len(forgot)} 个词打回重来（{'、'.join(forgot[:8])}）"
    if all_remembered and not forgot:
        return f"{d2s(day)} 回执：全部记得"
    return f"{d2s(day)} 回执：忘了 {len(forgot)} 个（{'、'.join(forgot[:8])}）"


def feedback_done(conn, day: date) -> bool:
    """那天的回执是不是已经结算过了（避免同一批词被推进两次）。"""
    row = conn.execute(
        "SELECT COUNT(*) c FROM history WHERE day = ?"
        " AND action IN ('remember', 'forget', 'graduate')",
        (d2s(day),),
    ).fetchone()
    return bool(row["c"])


def process_mailbox(cfg, conn, days=None, dry_run=False, throttle_min=0, quiet=False) -> int:
    """登录邮箱，把「回执」和「新词」读回来。返回处理掉的封数。"""
    if not cfg.get("mail_in_enabled", True):
        if not quiet:
            info("📪 收信功能已关闭（config.json 里 mail_in_enabled = false）。")
        return 0

    if throttle_min > 0:
        last = get_meta(conn, "mail_checked_at")
        if last:
            try:
                age = (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds()
                if age < throttle_min * 60:
                    return 0
            except ValueError:
                pass
        set_meta(conn, "mail_checked_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    days = int(days or cfg.get("mail_in_days") or 10)
    since = date.today() - timedelta(days=days)
    box = imap_login(cfg)
    handled = 0
    try:
        typ, _ = box.select("INBOX")
        if typ != "OK":
            raise RuntimeError("打不开收件箱（INBOX）")
        typ, data = box.search(None, "SINCE", _imap_since(since))
        nums = data[0].split() if (typ == "OK" and data and data[0]) else []
        if not quiet or dry_run:
            info(f"📥 查收 {d2s(since)} 之后的邮件：共 {len(nums)} 封")

        for num in nums:
            # 先只看头：已经处理过的邮件连正文都不下载（大附件邮件不会每 10 分钟重下一遍）
            head = _fetch_headers(box, num)
            if not head:
                continue
            head_msg = message_from_bytes(head, policy=policy.default)
            msg_id = str(head_msg.get("Message-ID") or "").strip()
            if msg_id and not dry_run and conn.execute(
                "SELECT 1 FROM mail_seen WHERE msg_id = ?", (msg_id,)
            ).fetchone():
                continue

            raw = _fetch_raw(box, num)
            if not raw:
                continue
            if not msg_id:
                msg_id = "sha1:" + hashlib.sha1(raw).hexdigest()
                if not dry_run and conn.execute(
                    "SELECT 1 FROM mail_seen WHERE msg_id = ?", (msg_id,)
                ).fetchone():
                    continue
            msg = message_from_bytes(raw, policy=policy.default)

            subject = str(msg.get("Subject") or "")
            day = _mail_day(msg)
            raw_body = _msg_text(msg)
            stamp = f"{day.month}月{day.day}日"

            if _is_own_review(subject, msg, raw_body):
                if not dry_run:
                    _remember_mail(conn, msg_id, num, day, "self", "复习邮件本身，跳过")
                continue

            parsed = parse_mail_body(strip_quoted(raw_body))
            notes = []

            # ---- 新词 ----
            if parsed["new_words"]:
                if dry_run:
                    items, _ = extract_words_from_text(parsed["new_words"])
                    notes.append(f"[预览] 新词 {len(items)} 个："
                                 + "、".join(w for w, *_ in items[:10]))
                else:
                    notes.append(_apply_words_from_mail(cfg, conn, parsed["new_words"]))

            # ---- 回执 ----
            if parsed["forgot"] or parsed["forgot_numbers"] or parsed["all_remembered"]:
                target = _find_review_day(raw_body, day) or day
                scope = sent_rows(conn, target)
                known = {r["key"] for r in scope}

                # 「忘了 3 12」→ 用发信时的顺序把编号翻回单词（和邮件 ① 区序号一致）
                wanted = list(parsed["forgot"]) + numbers_to_words(scope, parsed["forgot_numbers"])
                if scope:
                    bad_nums = [n for n in parsed["forgot_numbers"]
                                if not 1 <= n <= len(scope)]
                    if bad_nums:
                        info(f"   （编号 {', '.join(map(str, bad_nums))} 超出今天的 "
                             f"{len(scope)} 个词，忽略）")
                wanted = list(dict.fromkeys(wanted))
                forgot_ok = [w for w in wanted if normalize_key(w) in known]
                forgot_bad = [w for w in wanted if normalize_key(w) not in known]
                settled = feedback_done(conn, target)

                if not scope:
                    notes.append(f"[跳过] {d2s(target)} 没有发信记录，回执不生效")
                elif wanted and not forgot_ok:
                    notes.append(f"[跳过] 这些词不在 {d2s(target)} 的清单里："
                                 + "、".join(wanted[:8]))
                elif settled and not wanted:
                    notes.append(f"[跳过] {d2s(target)} 已经回过执了，这封「都记得」不重复记")
                elif dry_run:
                    notes.append(f"[预览] {d2s(target)} 回执：忘了 {len(forgot_ok)} 个"
                                 + (f"（{'、'.join(forgot_ok[:8])}）" if forgot_ok else "")
                                 + ("，其余记得" if not parsed["all_remembered"] else ""))
                else:
                    if forgot_bad:
                        info(f"   （忽略不在清单里的：{'、'.join(forgot_bad[:8])}）")
                    # 那天已经结算过 → 只当「补报」，把写到的词打回重来，不再推进其他词
                    notes.append(_apply_feedback_from_mail(
                        cfg, conn, target, forgot_ok,
                        parsed["all_remembered"] and not forgot_ok,
                        no_auto_remember=settled,
                    ))

            # ---- 照片里的新词（手机上拍书页发过来） ----
            if cfg.get("mail_in_photos", True) and _photo_worth_reading(cfg, msg, subject):
                for ctype, img_data, _fname in _mail_images(cfg, msg):
                    notes.append(_apply_photo(cfg, conn, img_data, ctype, dry_run=dry_run))

            if not notes:
                if dry_run:
                    info(f"   · {stamp} 「{subject[:30]}」没认出指令，跳过")
                elif _sender_is_me(cfg, msg):
                    # 自己发的通知/预览邮件，不是回信 —— 记下就行，不用打扰
                    _remember_mail(conn, msg_id, num, day, "self", subject)
                else:
                    _remember_mail(conn, msg_id, num, day, "unknown", subject)
                continue

            handled += 1
            info(f"   ↳ {stamp} 邮件「{subject[:28]}」→ " + "；".join(notes))
            if not dry_run:
                if any("图片识别" in n for n in notes):
                    kind = "photo"
                elif len(notes) > 1:
                    kind = "mixed"
                elif parsed["new_words"]:
                    kind = "words"
                else:
                    kind = "feedback"
                _remember_mail(conn, msg_id, num, day, kind, "；".join(notes))
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass

    if handled:
        info(f"✅ 收信完成：处理了 {handled} 封（{'预览模式，未写词库' if dry_run else '已更新复习进度'}）")
    elif not quiet:
        info("📭 没有新的回执 / 新词邮件。")
    return handled


def cmd_mail(cfg, conn, args):
    if getattr(args, "summary", False):
        rows = conn.execute(
            "SELECT * FROM mail_seen ORDER BY seen_at DESC, received DESC LIMIT 25"
        ).fetchall()
        if not rows:
            info("📭 还没有处理过任何邮件。")
            return 0
        info(f"📥 已处理过 {len(rows)} 封（最新在上）：")
        for r in rows:
            info(f"   {r['seen_at'] or '—':<19} {r['received'] or '—':<10} "
                 f"{r['kind'] or '?':<9} {r['summary'] or ''}")
        return 0
    process_mailbox(
        cfg, conn,
        days=args.days or None,
        dry_run=args.dry_run,
        throttle_min=0,
        quiet=False,
    )
    return 0


# ---------------------------------------------------------------- 命令：today / daily

def cmd_today(cfg, conn, args):
    day = parse_date(args.date) if args.date else date.today()

    # 自动任务（daily）每次触发都顺手收一次信（有节流，默认 10 分钟一次）：
    # 手机上回的回执 10 分钟内就生效；而且这里排在发信之前，今天的清单就是最新的。
    if args.send and getattr(args, "once_a_day", False) and cfg.get("mail_in_enabled", True):
        try:
            process_mailbox(
                cfg, conn,
                throttle_min=int(cfg.get("mail_in_throttle_min") or 10),
                quiet=True,
            )
        except Exception as exc:  # noqa: BLE001 - 收信失败绝不能挡住发信
            info(f"   ⚠️ 收信失败（不影响发信）：{type(exc).__name__}: {exc}")

    # 暂停开关：只挡「自动任务」，手动 today --send 仍然可用
    if args.send and getattr(args, "once_a_day", False) and cfg.get("paused"):
        info("⏸  已暂停自动发送（config.json 里 paused = true），本次不发信。")
        info("   想恢复：python vocab.py resume    想立刻发一封：python vocab.py today --send")
        return 0

    # 自动任务（daily）一天只发一次：电脑睡眠/关机错过 7:30 后，一开机就会补发，
    # 但绝不重复打扰（手动 today --send 不受限制，想再发一次随时可以）
    if args.send and getattr(args, "once_a_day", False) and not getattr(args, "force", False):
        rec = conn.execute(
            "SELECT sent_at, due_count FROM daily WHERE day = ?", (d2s(day),)
        ).fetchone()
        if rec:
            info(f"📬 {d2s(day)} 的复习邮件已经在 {rec['sent_at']} 发过了"
                 f"（{rec['due_count']} 词），本次跳过，不重复打扰。")
            info("   （想强制再发一次：python vocab.py daily --force）")
            return 0

    # 连续几天收到信却没回执 → 自动减量（别让任务堆积把人劝退）
    cap_scale, idle_days = fatigue_state(cfg, conn, day)
    fatigue_days = idle_days if cap_scale < 1.0 else 0

    rows, overflow = fetch_due(cfg, conn, day, cap_scale=cap_scale)
    total, active, graduated = overall_stats(conn)
    study_day = max(1, streak_days(conn, day))

    if fatigue_days:
        info(f"😴 距上次回执 {fatigue_days} 天，今天自动减量到 {len(rows)} 词（回一封就恢复）。")

    if not rows and not args.send:
        info(f"📭 {d2s(day)} 没有到期要复习的单词。")
        info(f"   词库累计 {total} 词，其中已掌握 {graduated} 词。去背点新词吧！")
        return 0

    # 没有到期的词就不发信（自动任务也一样）——空邮件只会打扰人
    if not rows and args.send:
        if total == 0:
            info(f"📭 {d2s(day)} 词库还是空的，本次不发送邮件。")
            info("   先用 add 命令（或把单词发给我）录入今天背的单词。")
        else:
            info(f"📭 {d2s(day)} 没有到期要复习的单词，本次不发送邮件。")
        return 0

    # 发出的邮件里不该出现「未填释义」：先让 AI 补全（可选功能，失败照样发信）
    if args.send and rows and ai_settings(cfg):
        want_mem = bool(cfg.get("ai_memory", True))
        missing = [r for r in rows if not (r["meaning"] or "").strip()
                   or not (r["phonetic"] or "").strip()
                   or (want_mem and not (r["memory"] or "").strip())]
        if missing:
            info(f"   🤖 {len(missing)} 个单词还没有释义 / 记忆法，正在让 AI 补全…")
            try:
                enrich_words(cfg, conn, missing, quiet=True)
            except Exception as exc:  # noqa: BLE001 - AI 出错也必须照常发邮件
                info(f"   ⚠️ AI 补全出错，跳过（邮件照常发送）：{type(exc).__name__}: {exc}")
            rows, overflow = fetch_due(cfg, conn, day, cap_scale=cap_scale)

    text_body, html_body = render_body(
        cfg, rows, overflow, day, (total, active, graduated), study_day,
        fatigue=fatigue_days,
    )

    # 主题行尽量把信息放在最前面：手机上不点开就能看到进度、打卡天数、今天多少词
    countdown = days_to_exam(cfg, day)
    target = int(cfg.get("vocab_target") or 0)
    progress = f"{total}/{target}" if target else str(total)
    studied = conn.execute(
        "SELECT COUNT(DISTINCT day) c FROM history"
        " WHERE action IN ('remember', 'forget', 'graduate')"
    ).fetchone()["c"]
    parts = [f"四级 {progress}"]
    if studied:
        parts.append(f"打卡{studied}天")
    parts.append(f"今天{len(rows)}词")
    subject = (
        f"[{' '.join(parts)}] {day.month}月{day.day}日"
        + (f" 还剩{countdown}天" if countdown is not None else "")
    )

    if not args.send and not args.quiet:
        info(f"📧 主题：{subject}")

    # 控制台清单
    if not args.quiet:
        info("")
        info(f"📅 {cn_date(day)}　今日待复习 {len(rows)} 词" + (f"（另有 {len(overflow)} 词顺延）" if overflow else ""))
        info(f"   累计词库 {total} 词｜已掌握 {graduated} 词｜连续打卡 {study_day} 天")
        info("")
        for stage, items in group_by_stage(rows).items():
            info(f"  ── {STAGE_LABEL.get(stage, '复习')}：{len(items)} 词")
            for r in items:
                mark = " ⏰逾期" if r["next_review"] < d2s(day) else ""
                ph = f" /{r['phonetic']}/" if r["phonetic"] else ""
                note = (r["extra"] or "").strip()
                example = (r["example"] or "").strip()
                memory = (r["memory"] or "").strip()
                tail = f"\n       {note}" if note else ""
                tail += f"\n       例：{example}" if example else ""
                tail += f"\n       记：{memory}" if memory else ""
                info(f"     · {r['word']}{ph}　{r['meaning'] or ''}{mark}{tail}")
        info("")

    # 预览文件
    out_dir = resolve_dir(cfg, "out_dir")
    preview_path = out_dir / f"review_{d2s(day)}.html"
    preview_path.write_text(html_body, encoding="utf-8")
    if not args.quiet:
        info(f"🖼  预览文件：{preview_path}")

    if args.preview:
        info("（--preview 模式：未发送邮件）")
        return 0

    if not args.send:
        info("提示：加 --send 发送到邮箱，或加 --preview 只看不发送。")
        return 0

    # 上限外的词顺延
    for r in overflow:
        conn.execute(
            "UPDATE words SET next_review = ? WHERE id = ?",
            (d2s(day + timedelta(days=1)), r["id"]),
        )
    conn.commit()

    # ---- 抢占「今天这一封」的发送权 ----
    # daily.day 是主键，多个触发器（登录 / 解锁 / 定时重试）同时拉起进程时，
    # 只有一个能插入成功，其余靠主键冲突退出，避免同一分钟重复发 2~3 封。
    try:
        conn.execute(
            "INSERT INTO daily (day, sent_at, due_count, channel) VALUES (?,?,?,?)",
            (d2s(day), "sending", 0, "email"),
        )
        conn.commit()
    except (sqlite3.IntegrityError, sqlite3.OperationalError):
        info(f"📬 {d2s(day)} 的邮件已被另一个进程发过 / 正在发，本次跳过。")
        return 0

    msg = build_message(cfg, subject, text_body, html_body)
    try:
        send_email(cfg, msg)
    except BaseException:
        # 发失败就释放占位，留给下一次重试
        conn.execute("DELETE FROM daily WHERE day = ? AND channel = 'email'", (d2s(day),))
        conn.commit()
        raise

    conn.execute(
        "UPDATE daily SET sent_at = ?, due_count = ? WHERE day = ?",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), len(rows), d2s(day)),
    )
    for r in rows:
        log_action(conn, d2s(day), r["id"], r["word"], "send", r["stage"])
        # 记录「上次发到邮箱的日期」：保证下次优先发那些更久没露面的词
        conn.execute("UPDATE words SET last_sent = ? WHERE id = ?", (d2s(day), r["id"]))
    conn.commit()

    info(f"📧 [{datetime.now():%Y-%m-%d %H:%M:%S}] 已发送到 {', '.join(cfg.get('recipients') or [])}")
    info(f"   主题：{subject}")
    if overflow:
        info(f"   ↳ {len(overflow)} 个词顺延到明天。")
    return 0


# ---------------------------------------------------------------- 命令：feedback

def cmd_feedback(cfg, conn, args):
    day = parse_date(args.date) if args.date else date.today()

    # 回执只作用于「今天真正发出去的那批词」。
    # 积压时会有很多逾期词还没发到邮箱（用户根本没见过），绝不能算成复习过。
    sent_ids = [h["word_id"] for h in conn.execute(
        "SELECT word_id FROM history WHERE day = ? AND action = 'send'", (d2s(day),)
    ).fetchall() if h["word_id"]]
    if sent_ids and not getattr(args, "all_due", False):
        # 与邮件 ① 区的顺序一致：序号就是这里的下标 +1（--ask 列表也照这个顺序）
        due_rows = sent_rows(conn, day)
        scope = f"今天邮件里的 {len(due_rows)} 个词"
    else:
        due_rows = conn.execute(
            "SELECT * FROM words WHERE graduated = 0 AND next_review IS NOT NULL"
            " AND next_review <= ?", (d2s(day),)
        ).fetchall()
        scope = f"今天到期的全部 {len(due_rows)} 个词"
    if not due_rows:
        info("今天没有到期的单词，无需回执。")
        return 0
    info(f"📋 回执范围：{scope}（只报忘了的，其余算记得）")

    # 交互式回执：列出今天到期的词，让你只填「没想起来的」
    if getattr(args, "ask", False) and not args.forgot and not args.all_remembered:
        info("")
        info(f"📋 今天到期的单词（{len(due_rows)} 个）：")
        for i, r in enumerate(due_rows, 1):
            meaning = r["meaning"] or ""
            info(f"  {i:>3}. {r['word']}　{meaning}")
        info("")
        try:
            answer = input("把【没想起来】的单词填进来（也可以只填序号，如 3 12）\n"
                           "直接回车 = 今天全都记得：").strip()
        except (EOFError, KeyboardInterrupt):
            info("\n（没有输入，已取消，词库未改动）")
            return 0
        if answer and answer not in ("全记得", "都记得", "记得", "全对"):
            if re.fullmatch(r"[\d\s,，、#]+", answer):
                picked = numbers_to_words(due_rows, _parse_numbers(answer))
                if not picked:
                    info("\n（序号都对不上今天的清单，已取消，词库未改动）")
                    return 0
                answer = ", ".join(picked)
            args.forgot = answer
            info(f"\n→ 这些算忘记：{answer}")
        else:
            args.all_remembered = True
            info("\n→ 今天全部记得")

    if not args.forgot and not args.all_remembered:
        die(
            "请明确告诉我要怎么记：\n"
            '    python vocab.py feedback --forgot "abandon,benefit"   # 这些忘了，其余记得\n'
            "    python vocab.py feedback --all-remembered             # 今天到期的全部记得\n"
            "    python vocab.py feedback --ask                        # 交互式，逐条问"
        )

    by_key = {r["key"]: r for r in due_rows}

    forgot_keys = []
    if args.forgot:
        raw = args.forgot if isinstance(args.forgot, str) else " ".join(args.forgot)
        for piece in re.split(r"[,，、;；\s]+", raw):
            if not piece.strip():
                continue
            k = normalize_key(piece)
            if k in by_key:
                forgot_keys.append(k)
            else:
                info(f"   ⚠️ 「{piece}」不在今天到期的清单里，已忽略。")
    forgot_keys = list(dict.fromkeys(forgot_keys))

    remembered = [] if args.no_auto_remember else [r for r in due_rows if r["key"] not in forgot_keys]
    forgot = [by_key[k] for k in forgot_keys]

    graduated_now = []
    src = getattr(args, "source", None) or ("交互式" if getattr(args, "ask", False) else "命令行")
    for r in remembered:
        stage, nxt, graduated = advance(cfg, r, day)
        conn.execute(
            "UPDATE words SET stage=?, next_review=?, review_count=review_count+1,"
            " last_review=?, graduated=? WHERE id=?",
            (stage, nxt, d2s(day), 1 if graduated else 0, r["id"]),
        )
        log_action(conn, d2s(day), r["id"], r["word"],
                   "graduate" if graduated else "remember", stage, detail=f"回执记得（{src}）")
        if graduated:
            graduated_now.append(r["word"])
    for r in forgot:
        stage, nxt, _ = demote(cfg, r, day)
        conn.execute(
            "UPDATE words SET stage=?, next_review=?, review_count=review_count+1,"
            " forget_count=forget_count+1, last_review=? WHERE id=?",
            (stage, nxt, d2s(day), r["id"]),
        )
        log_action(conn, d2s(day), r["id"], r["word"], "forget", stage, detail=f"回执忘记（{src}）")
    conn.commit()

    info(f"✅ 已记录回执：记得 {len(remembered)} 词，忘记 {len(forgot)} 词")
    if forgot:
        info("   ↺ 回退两档、明天再来：" + "、".join(r["word"] for r in forgot[:20])
             + (" …" if len(forgot) > 20 else ""))
    if graduated_now:
        info(f"   🎓 通关（已掌握，不再出现）：{', '.join(graduated_now)}")
    return 0


# ---------------------------------------------------------------- 命令：mark

def cmd_mark(cfg, conn, args):
    """手动标记薄弱词：不管哪一批、也不管到期没到期，只把这几个词打回「明天优先复习」。

    用在：翻笔记本时发现某些词没记住，但那些词还没发过复习邮件。
    """
    day = parse_date(args.date) if args.date else date.today()
    raw = args.forgot if isinstance(args.forgot, str) else " ".join(args.forgot or [])
    keys = [normalize_key(p) for p in re.split(r"[,，、;；\s]+", raw) if p.strip()]
    if not keys:
        die("请用 --forgot 指定要标记的单词，例如：\n"
            '    python vocab.py mark --forgot "formation,reform,conform"')

    hit, miss = [], []
    for k in keys:
        row = conn.execute("SELECT * FROM words WHERE key = ?", (k,)).fetchone()
        if row:
            hit.append(row)
        else:
            miss.append(k)
    if miss:
        info("   ⚠️ 词库里没有这些词，已忽略：" + "、".join(miss))
    if not hit:
        return 0

    for r in hit:
        stage, nxt, _ = demote(cfg, r, day)      # 回退（stage 0 的词保持 0）
        conn.execute(
            "UPDATE words SET stage=?, next_review=?, review_count=review_count+1,"
            " forget_count=forget_count+1, last_review=? WHERE id=?",
            (stage, nxt, d2s(day), r["id"]),
        )
        log_action(conn, d2s(day), r["id"], r["word"], "forget", stage, detail="手动标记薄弱")
    conn.commit()

    info(f"✅ 已标记 {len(hit)} 个薄弱词，明天优先复习：")
    for r in hit:
        info(f"   · {r['word']}　{r['meaning'] or ''}")
    info("   （同批次的其它词没动，会照常走首次复习）")
    return 0


# ---------------------------------------------------------------- 命令：recount

def cmd_recount(cfg, conn, args):
    """重新结算某一天的复习结果：把这天发出去的词，统一按「这些忘了、其余记得」重算一遍。

    用在：回执报漏了词、报错了词，或者隔了一天才想起来补报。
    """
    day = parse_date(args.date) if args.date else date.today()
    sent = conn.execute(
        "SELECT * FROM history WHERE day = ? AND action = 'send'", (d2s(day),)
    ).fetchall()
    if not sent:
        die(f"{d2s(day)} 没有发过单词，无法重算。"
            f"（用 --date YYYY-MM-DD 指定要重算哪天）")

    pre_stage = {}
    for h in sent:
        if h["word_id"]:
            pre_stage[h["word_id"]] = h["stage"] or 0
    ids = list(pre_stage)
    rows = conn.execute(
        "SELECT * FROM words WHERE id IN (%s)" % ",".join("?" * len(ids)), ids
    ).fetchall()

    known = {r["key"]: r for r in rows}
    forgot_keys = set()
    if args.forgot:
        raw = args.forgot if isinstance(args.forgot, str) else " ".join(args.forgot)
        for piece in re.split(r"[,，、;；\s]+", raw):
            if piece.strip():
                forgot_keys.add(normalize_key(piece))
    unknown = forgot_keys - set(known)
    if unknown:
        info(f"   ⚠️ 这些词不在 {d2s(day)} 那批里，已忽略：" + "、".join(sorted(unknown)))
    forgot_keys &= set(known)

    # 当天的旧回执记录清掉，重算一遍（历史里重新写成「重算回执」）
    conn.execute(
        "DELETE FROM history WHERE day = ? AND action IN ('remember','forget','graduate')",
        (d2s(day),),
    )
    n_remember = n_forgot = 0
    for r in rows:
        base = {"stage": pre_stage[r["id"]]}
        if r["key"] in forgot_keys:
            stage, nxt, graduated = demote(cfg, base, day)
            action = "forget"
            n_forgot += 1
        else:
            stage, nxt, graduated = advance(cfg, base, day)
            action = "graduate" if graduated else "remember"
            n_remember += 1
        past = conn.execute(
            "SELECT COUNT(*) c FROM history WHERE word_id = ? AND action = 'forget'",
            (r["id"],),
        ).fetchone()["c"]
        # 复习次数 = 历史上复习过几次 + 今天这一次（今天旧的记录刚被清掉）
        past_reviews = conn.execute(
            "SELECT COUNT(*) c FROM history WHERE word_id = ?"
            " AND action IN ('remember','forget','graduate')", (r["id"],)
        ).fetchone()["c"]
        conn.execute(
            "UPDATE words SET stage=?, next_review=?, forget_count=?, last_review=?,"
            " review_count=?, graduated=? WHERE id=?",
            (stage, nxt, past + (1 if action == "forget" else 0), d2s(day),
             past_reviews + 1, 1 if action == "graduate" else 0, r["id"]),
        )
        log_action(conn, d2s(day), r["id"], r["word"], action, stage, detail="重算回执")
    conn.commit()

    info(f"✅ 已重算 {len(rows)} 个词（{d2s(day)} 那批）：记得 {n_remember}，忘记 {n_forgot}")
    if forgot_keys:
        info("   ↺ 明天重来：" + "、".join(sorted(known[k]["word"] for k in forgot_keys)))
    info("")
    for row in conn.execute(
        "SELECT next_review, COUNT(*) c FROM words WHERE graduated = 0"
        " GROUP BY next_review ORDER BY next_review LIMIT 8"
    ):
        info(f"   {row['next_review']} 需要复习 {row['c']} 词")
    return 0


# ---------------------------------------------------------------- 命令：pause / resume

def cmd_pause(cfg, conn, args):
    save_config_patch(paused=True)
    info("⏸  已暂停自动发送。")
    info("   · 每天定时任务仍会触发，但只写一行日志，不发邮件")
    info("   · 词库、复习进度、忘词记录全部保留，一个都不会丢")
    info("   · 恢复：python vocab.py resume（或双击「恢复自动发送.bat」）")
    return 0


def cmd_resume(cfg, conn, args):
    save_config_patch(paused=False)
    send_time = vocab_send_time(cfg)
    info(f"▶️  已恢复自动发送，明天起每天 {send_time} 发信（错过会在开机后补发）。")
    info("   想立刻收一封现在的：python vocab.py today --send")
    return 0


def vocab_send_time(cfg) -> str:
    return str(cfg.get("send_time") or DEFAULT_CONFIG.get("send_time") or "07:00")


# ---------------------------------------------------------------- 命令：status / list / export

def cmd_status(cfg, conn, args):
    day = date.today()
    total, active, graduated = overall_stats(conn)
    rows, overflow = fetch_due(cfg, conn, day)
    forgotten = conn.execute("SELECT COUNT(*) c FROM words WHERE forget_count > 0").fetchone()["c"]
    sent_days = conn.execute("SELECT COUNT(*) c FROM daily").fetchone()["c"]

    info("")
    info("📊 四级单词复习 · 总览")
    info("─" * 44)
    info(f"  累计词库     {total} 词")
    info(f"  在学中       {active} 词")
    info(f"  已掌握       {graduated} 词 🎓")
    info(f"  今日到期     {len(rows)} 词" + (f"（超上限顺延 {len(overflow)} 词）" if overflow else ""))
    info(f"  今日新增     {fetch_new_today(conn, day)} 词")
    info(f"  曾遗忘过     {forgotten} 词")
    info(f"  连续打卡     {streak_days(conn, day)} 天")
    info(f"  已发送邮件   {sent_days} 次")
    info("")
    info("  各阶段分布（阶段 = 第几次复习）：")
    dist = conn.execute(
        "SELECT stage, COUNT(*) c FROM words WHERE graduated=0 GROUP BY stage ORDER BY stage"
    ).fetchall()
    if not dist:
        info("    （还没有单词，先用 add 命令录入）")
    for r in dist:
        bar = "█" * min(40, r["c"])
        info(f"    {STAGE_LABEL.get(r['stage'], '?'):<26} {r['c']:>4}  {bar}")
    info("")
    recent = conn.execute("SELECT day, sent_at, due_count FROM daily ORDER BY day DESC LIMIT 7").fetchall()
    if recent:
        info("  最近发送记录：")
        for r in recent:
            info(f"    {r['day']}　{r['due_count']:>3} 词　{r['sent_at']}")
        info("")
    return 0


def cmd_list(cfg, conn, args):
    day = date.today()
    if args.due:
        rows = conn.execute(
            "SELECT * FROM words WHERE graduated=0 AND next_review <= ? ORDER BY next_review",
            (d2s(day),),
        ).fetchall()
    elif args.upcoming:
        rows = conn.execute(
            "SELECT * FROM words WHERE graduated=0 AND next_review > ?"
            " ORDER BY next_review LIMIT ?",
            (d2s(day), args.limit),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM words ORDER BY id DESC LIMIT ?", (args.limit,)).fetchall()
    if not rows:
        info("（没有符合条件的单词）")
        return 0
    for r in rows:
        ph = f" /{r['phonetic']}/" if r["phonetic"] else ""
        state = "🎓已掌握" if r["graduated"] else f"阶段{r['stage']}·下次{r['next_review']}"
        info(f"{r['word']}{ph}\t{r['meaning'] or ''}\t[{state}]")
    info(f"—— 共 {len(rows)} 条")
    return 0


def cmd_export(cfg, conn, args):
    out_dir = resolve_dir(cfg, "out_dir")
    rows = conn.execute("SELECT * FROM words ORDER BY id").fetchall()
    target = out_dir / f"words_{today_str()}.csv"
    import csv

    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["单词", "音标", "释义", "备注", "例句", "记忆法", "入库日期", "阶段", "下次复习",
                         "复习次数", "遗忘次数", "已掌握"])
        for r in rows:
            writer.writerow([r["word"], r["phonetic"], r["meaning"], r["extra"], r["example"],
                             r["memory"], r["added_date"], r["stage"], r["next_review"] or "",
                             r["review_count"], r["forget_count"],
                             "是" if r["graduated"] else "否"])
    info(f"📄 已导出 {len(rows)} 条到 {target}")
    return 0


# ---------------------------------------------------------------- AI 辅助（可选）

AI_SYSTEM_PROMPT = (
    "你是资深的大学英语四级词汇老师，讲课风格像刘晓燕：爱用词根词缀拆字、联想、谐音、串记，"
    "说话口语化、接地气，爱讲「这个词为什么是这个意思」。用户会给你一串英文单词，"
    "你要为每个单词给出：国际音标（不带斜杠）、词性加简明中文释义、"
    "一个贴近四级真题或日常场景的英文例句（不超过 14 个词）及其中文翻译，"
    "以及一句「记忆法」：用词根/词缀拆解、联想、谐音或串记，讲清这个词为什么是这个意思，"
    "要具体、有画面感，不超过 50 个汉字，不许说「多读多背」「注意积累」这类空话。"
    "只输出 JSON 数组，不要任何解释文字，不要 markdown 代码块。"
)


def ai_settings(cfg):
    """返回 AI 配置；没开或没填 key 时返回 None。"""
    if not cfg.get("ai_enabled", True):
        return None
    key = (
        os.environ.get("DEEPSEEK_API_KEY")
        or os.environ.get("VOCAB_AI_KEY")
        or str(cfg.get("ai_api_key") or "").strip()
    )
    if not key:
        return None
    return {
        "key": key,
        "base_url": str(cfg.get("ai_base_url") or DEFAULT_CONFIG["ai_base_url"]).rstrip("/"),
        "model": str(cfg.get("ai_model") or DEFAULT_CONFIG["ai_model"]),
        "timeout": int(cfg.get("ai_timeout") or 60),
    }


def ai_chat(ai, messages, max_tokens=None, temperature=0.2, extra=None) -> str:
    url = ai["base_url"] + "/chat/completions"
    payload = {"model": ai["model"], "messages": messages,
               "temperature": temperature, "stream": False}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if extra:
        payload.update(extra)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + ai["key"]},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=ai["timeout"]) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


def _extract_json_array(text: str):
    """从模型回复里抠出 JSON 数组（容忍 ```json 包裹和多余解释）。"""
    if not text:
        return None
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else None


def ai_lookup(cfg, words, want_examples, ai=None, quiet=False) -> dict:
    """把一批单词交给模型，返回 {归一化词: {phonetic, meaning, example}}。失败返回 {}。"""
    ai = ai or ai_settings(cfg)
    if not ai or not words:
        return {}

    fields = '"word","phonetic","meaning","memory"'
    schema = ('[{"word":"abandon","phonetic":"əˈbændən","meaning":"v. 放弃，抛弃；遗弃",'
              '"memory":"a(加强)+band(捆绑)+on → 把东西捆起来扔出去 → 放弃"}]')
    if want_examples:
        fields += ',"example","example_zh"'
        schema = ('[{"word":"abandon","phonetic":"əˈbændən","meaning":"v. 放弃，抛弃；遗弃",'
                  '"memory":"a(加强)+band(捆绑)+on → 把东西捆起来扔出去 → 放弃",'
                  '"example":"He abandoned his old car by the road.","example_zh":"他把旧车丢在了路边。"}]')

    user_prompt = (
        f"单词：{'、'.join(words)}\n\n"
        f"为上面每个单词输出一个 JSON 对象，字段为 {fields}，"
        f"释义格式像「v. 放弃，抛弃；遗弃」这样带词性；"
        f"memory 要像老师讲记忆法那样，先拆词根/词缀或找谐音、联想，再落到词义上，"
        f"一句讲完，不超过 50 个汉字。\n"
        f"严格按这个格式输出 JSON 数组（顺序与输入一致，不要多也不要少）：\n{schema}"
    )

    last_error = ""
    for attempt in (1, 2):
        raw = ""
        try:
            raw = ai_chat(ai, [
                {"role": "system", "content": AI_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ])
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:180]
            except Exception:
                pass
            last_error = f"接口返回 HTTP {exc.code} {detail}"
            if exc.code in (401, 403):
                if not quiet:
                    info(f"   ⚠️ AI 接口鉴权失败（{exc.code}）：请检查 config.json 里的 ai_api_key。{detail}")
                return {}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = f"网络错误 {exc}"
        except Exception as exc:  # noqa: BLE001 - 任何异常都不该影响背单词
            last_error = f"{type(exc).__name__}: {exc}"

        data = _extract_json_array(raw)
        if data:
            out = {}
            for item in data:
                if not isinstance(item, dict):
                    continue
                key = normalize_key(str(item.get("word") or ""))
                if not key:
                    continue
                example = str(item.get("example") or "").strip()
                example_zh = str(item.get("example_zh") or "").strip()
                out[key] = {
                    "phonetic": str(item.get("phonetic") or "").strip().strip("/"),
                    "meaning": str(item.get("meaning") or "").strip(),
                    "memory": str(item.get("memory") or "").strip(),
                    "example": f"{example}　——　{example_zh}" if (example and example_zh) else example,
                }
            if out:
                return out
        if attempt == 1:
            time.sleep(2)

    if not quiet:
        info(f"   ⚠️ AI 补全失败，本次跳过（{last_error or '返回内容不是合法 JSON'}）")
    return {}


def enrich_words(cfg, conn, rows, force=False, want_examples=None, dry_run=False, quiet=False) -> int:
    """给缺音标 / 缺释义的单词补全信息，返回更新条数。"""
    ai = ai_settings(cfg)
    if ai is None:
        if not quiet:
            info("   ℹ️ 没配置 AI：在 config.json 的 ai_api_key 里填上 API Key，"
                 "以后只发英文单词就能自动补音标和释义。")
        return 0

    if want_examples is None:
        want_examples = bool(cfg.get("ai_examples", True))
    want_memory = bool(cfg.get("ai_memory", True))

    if force:
        targets = list(rows)
    else:
        targets = [r for r in rows if not (r["meaning"] or "").strip()
                   or not (r["phonetic"] or "").strip()
                   or (want_examples and not (r["example"] or "").strip())
                   or (want_memory and not (r["memory"] or "").strip())]
    if not targets:
        return 0

    batch_size = max(1, int(cfg.get("ai_batch_size") or 20))
    updated = 0
    for i in range(0, len(targets), batch_size):
        batch = targets[i:i + batch_size]
        if not quiet:
            info(f"   🤖 正在让 {ai['model']} 补全 {len(batch)} 个单词"
                 f"（{i // batch_size + 1}/{(len(targets) + batch_size - 1) // batch_size}）…")
        result = ai_lookup(cfg, [r["word"] for r in batch], want_examples, ai=ai, quiet=quiet)
        for r in batch:
            hit = result.get(r["key"])
            if not hit:
                continue
            phonetic = hit["phonetic"] if (force or not (r["phonetic"] or "").strip()) else r["phonetic"]
            meaning = hit["meaning"] if (force or not (r["meaning"] or "").strip()) else r["meaning"]
            example = hit["example"] if (force or not (r["example"] or "").strip()) else r["example"]
            memory = hit.get("memory", "") if (force or not (r["memory"] or "").strip()) else r["memory"]
            if dry_run:
                info(f"      · {r['word']}: {phonetic} | {meaning}"
                     + (f" | 记：{memory}" if memory else "")
                     + (f" | {example}" if example else ""))
                updated += 1
                continue
            conn.execute(
                "UPDATE words SET phonetic=?, meaning=?, example=?, memory=? WHERE id=?",
                (phonetic or "", meaning or "", example or "", memory or "", r["id"]),
            )
            updated += 1
        if not dry_run:
            conn.commit()
    return updated


def cmd_enrich(cfg, conn, args):
    """手动补全：python vocab.py enrich"""
    if ai_settings(cfg) is None:
        die(
            "还没有配置 AI 接口，无法补全。\n"
            f"    请在 {CONFIG_PATH} 里填写 ai_api_key（DeepSeek 的 Key 在 platform.deepseek.com 申请），\n"
            "    模型名用 ai_model 指定（默认 deepseek-flash，换成你账号里可用的名字即可）。"
        )
    if args.word:
        rows = conn.execute(
            "SELECT * FROM words WHERE key IN (%s)" % ",".join("?" * len(args.word)),
            [normalize_key(w) for w in args.word],
        ).fetchall()
        if not rows:
            die("词库里找不到：" + ", ".join(args.word))
    elif args.all:
        rows = conn.execute("SELECT * FROM words ORDER BY id").fetchall()
    else:
        rows = conn.execute("SELECT * FROM words ORDER BY id").fetchall()

    if not args.all and not args.word:
        want_ex = not args.no_examples
        want_mem = bool(cfg.get("ai_memory", True))
        rows = [r for r in rows if not (r["meaning"] or "").strip()
                or not (r["phonetic"] or "").strip()
                or (want_ex and not (r["example"] or "").strip())
                or (want_mem and not (r["memory"] or "").strip())]
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        info("✅ 所有单词都已经补齐了（音标 / 释义" + ("/ 例句" if not args.no_examples else "") + "），不需要补全。")
        return 0

    info(f"共 {len(rows)} 个单词待补全" + ("（--dry-run：只看不写库）" if args.dry_run else ""))
    n = enrich_words(cfg, conn, rows, force=args.all, want_examples=not args.no_examples,
                     dry_run=args.dry_run)
    if args.dry_run:
        info(f"ℹ️ 试运行：如果正式执行，会补全 {n} 个单词。")
    else:
        info(f"✅ 已补全 {n} 个单词的音标 / 释义" + (" / 例句" if not args.no_examples else ""))
    return 0


# ---------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(
        prog="vocab.py",
        description="四级单词・艾宾浩斯间隔复习系统（自动发邮件到你的邮箱）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--version", action="version", version=f"cet4-words {VERSION}")
    sub = p.add_subparsers(dest="cmd")

    pa = sub.add_parser("add", help="录入今天新背的单词")
    pa.add_argument("words", nargs="*", help='例如 "abandon v.放弃" 或 "abandon | /əˈbændən/ | v.放弃"')
    pa.add_argument("--file", "-f", help="从文本文件批量录入（UTF-8）")
    pa.add_argument("--update", action="store_true", help="单词已存在时更新释义")
    pa.add_argument("--no-ai", action="store_true", help="这次录入不调用 AI 补全")
    pa.add_argument("--date", help="（测试用）指定入库日期 YYYY-MM-DD")

    pt = sub.add_parser("today", help="生成今天的复习清单")
    pt.add_argument("--send", action="store_true", help="发送到邮箱")
    pt.add_argument("--preview", action="store_true", help="只生成本地 HTML 预览，不发送")
    pt.add_argument("--quiet", action="store_true", help="不打印清单明细")
    pt.add_argument("--date", help="（测试用）指定日期 YYYY-MM-DD")

    pd = sub.add_parser("daily", help="定时任务专用：today --send（一天只发一次）")
    pd.add_argument("--force", action="store_true", help="今天已经发过也强制再发一次")
    pd.add_argument("--date", help=argparse.SUPPRESS)
    pd.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)

    pf = sub.add_parser("feedback", help="回执：告诉程序哪些词忘了")
    pf.add_argument("--forgot", help='忘记的单词，逗号分隔："abandon,benefit"')
    pf.add_argument("--all-remembered", action="store_true", help="今天到期的全部记得")
    pf.add_argument("--ask", action="store_true", help="交互式：列出今天到期的词，让你填忘了的")
    pf.add_argument("--all-due", action="store_true",
                    help="对所有逾期词生效（默认只作用于今天邮件里的那批）")
    pf.add_argument("--no-auto-remember", action="store_true",
                    help="只应用 --forgot 的回退，其余保持不变")
    pf.add_argument("--date", help="（测试用）指定日期 YYYY-MM-DD")

    pi = sub.add_parser("inbox", help="把 inbox 文件夹里的单词文件一次性全部导入")
    pi.add_argument("--force", action="store_true", help="重新导入已经导入过的文件")
    pi.add_argument("--update", action="store_true", help="单词已存在时更新释义")
    pi.add_argument("--no-ai", action="store_true", help="不调用 AI 补全")

    pmi = sub.add_parser("mail", help="收信：把邮箱里的回执 / 新词读回来（手机回信靠它）")
    pmi.add_argument("--days", type=int, default=0, help="往回查几天（默认 config 的 mail_in_days）")
    pmi.add_argument("--dry-run", action="store_true", help="只看看会处理什么，不改词库")
    pmi.add_argument("--summary", action="store_true",
                     help="看看已经处理过哪些邮件（不连邮箱）")

    pp = sub.add_parser("photo", help="从图片里识别单词并录入（拍书页、拍单词表都行）")
    pp.add_argument("files", nargs="+", help="图片路径，可以给多个")
    pp.add_argument("--dry-run", action="store_true", help="只识别预览，不写词库")

    pr = sub.add_parser("recount", help="重新结算某天的回执（报漏了/报错了词就用它）")
    pr.add_argument("--forgot", help='那天忘记的单词，逗号分隔："assess,access"')
    pr.add_argument("--date", help="要重算哪天（默认今天）")

    pm = sub.add_parser("mark", help="手动标记薄弱词：不管批次，只把这几个词打回明天重来")
    pm.add_argument("--forgot", nargs="*", help='要标记的单词，逗号或空格分隔："formation,reform"')
    pm.add_argument("--date", help="（测试用）指定日期 YYYY-MM-DD")

    sub.add_parser("status", help="查看总览统计")
    sub.add_parser("pause", help="暂停自动发送（词库和进度都保留）")
    sub.add_parser("resume", help="恢复自动发送")

    pe = sub.add_parser("enrich", help="用 AI 给单词补全音标 / 释义 / 例句")
    pe.add_argument("word", nargs="*", help="只补这几个单词（不给就补全所有缺信息的）")
    pe.add_argument("--all", action="store_true", help="重刷全部单词（包括已有的释义）")
    pe.add_argument("--no-examples", action="store_true", help="不要例句，更省 token")
    pe.add_argument("--dry-run", action="store_true", help="只看会补成什么，不写进词库")
    pe.add_argument("--limit", type=int, default=0, help="最多补几个")

    pl = sub.add_parser("list", help="列出单词")
    pl.add_argument("--due", action="store_true", help="只列今天到期的")
    pl.add_argument("--upcoming", action="store_true", help="列出未来的复习安排")
    pl.add_argument("--limit", type=int, default=100)

    sub.add_parser("export", help="导出全部单词为 CSV")
    return p


def main(argv=None) -> int:
    setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0

    cfg = load_config()
    conn = connect(cfg)

    # 定时任务 / 快捷方式发信、以及回执，都写进 logs/daily.log（pythonw 没有控制台）
    if (args.cmd in ("daily", "feedback", "mail")
            or (args.cmd == "today" and getattr(args, "send", False))):
        _open_log(cfg)

    try:
        if args.cmd == "add":
            return cmd_add(cfg, conn, args)
        if args.cmd == "inbox":
            return cmd_inbox(cfg, conn, args)
        if args.cmd in ("today", "daily"):
            if args.cmd == "daily":
                args.send = True
                args.preview = False
                args.once_a_day = True          # 自动任务：一天只发一次
            else:
                args.once_a_day = False         # 手动执行：想发几次就几次
            return cmd_today(cfg, conn, args)
        if args.cmd == "feedback":
            if args.all_remembered and not args.forgot:
                args.forgot = None
            return cmd_feedback(cfg, conn, args)
        if args.cmd == "recount":
            return cmd_recount(cfg, conn, args)
        if args.cmd == "mark":
            return cmd_mark(cfg, conn, args)
        if args.cmd == "mail":
            return cmd_mail(cfg, conn, args)
        if args.cmd == "photo":
            return cmd_photo(cfg, conn, args)
        if args.cmd == "status":
            return cmd_status(cfg, conn, args)
        if args.cmd == "pause":
            return cmd_pause(cfg, conn, args)
        if args.cmd == "resume":
            return cmd_resume(cfg, conn, args)
        if args.cmd == "enrich":
            return cmd_enrich(cfg, conn, args)
        if args.cmd == "list":
            return cmd_list(cfg, conn, args)
        if args.cmd == "export":
            return cmd_export(cfg, conn, args)
    except SystemExit as exc:
        _log_write(f"[退出码 {exc.code}]")
        raise
    finally:
        conn.close()
        _log_write("[完成]")
        if _LOG_FP is not None:
            _LOG_FP.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
