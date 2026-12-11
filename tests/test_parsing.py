# -*- coding: utf-8 -*-
"""解析逻辑的单元测试：不连邮箱、不碰词库、不调 AI。

    python -m unittest discover -s tests -v
    python -m pytest -q            # pytest 也能直接收集
"""
from __future__ import annotations

import os
import sqlite3
import sys
import unittest
from datetime import date
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import vocab as V  # noqa: E402

# 一封真实回信的尾巴（QQ 邮箱的引用格式）——里面的示例词绝不能被当成回执
QQ_QUOTE = """
------------------ 原始邮件 ------------------
发件人: "四级单词复习助手" <you@example.com>
时　间: 2026年12月11日 12:44
收件人: "you" <you@example.com>
主　题: 【四级单词・复习第 5 天】12月11日 周五｜今日 27 词（累计 82）

【第三步】回执（手机直接「回复」本邮件，正文写一行就行）：
    忘记：abandon, benefit        ← 这些回退两档，明天重来
    都记得                        ← 其余自动升级到下一个间隔
"""


def _msg(raw: str):
    return message_from_bytes(raw.encode("utf-8"), policy=policy.default)


class TestParseMailBody(unittest.TestCase):
    CASES = [
        # 说明, 回信正文, 期望忘了的词, 期望"都记得", 期望新词条数
        ("都记得", "都记得\n" + QQ_QUOTE, [], True, 0),
        ("全对了", "全对了！\n" + QQ_QUOTE, [], True, 0),
        ("忘了两个", "忘记：abandon, benefit\n" + QQ_QUOTE, ["abandon", "benefit"], False, 0),
        ("忘了两个-多行", "忘了：\nabandon\nbenefit\n", ["abandon", "benefit"], False, 0),
        ("中文句子不算指令", "今天好几个都忘了，明天再来\n" + QQ_QUOTE, [], False, 0),
        ("忘了-带释义", "忘记：abandon v.放弃, benefit\n", ["abandon", "benefit"], False, 0),
        ("新词-三行", "新词：\nadopt v. 采用\nabandon\nbenefit | /ˈbenɪfɪt/ | n. 好处\n",
         [], False, 3),
        ("新词-一行逗号", "新词：adopt, benefit\n", [], False, 2),
        ("新词+回执", "新词：\nadopt v. 采用\n\n都记得\n", [], True, 1),
        ("空回信", "\n\n", [], False, 0),
    ]

    def test_cases(self):
        for name, body, forgot, all_remembered, n_words in self.CASES:
            with self.subTest(name):
                parsed = V.parse_mail_body(V.strip_quoted(body))
                self.assertEqual(parsed["forgot"], forgot)
                self.assertIs(parsed["all_remembered"], all_remembered)
                words = (V.extract_words_from_text(parsed["new_words"])[0]
                         if parsed["new_words"] else [])
                self.assertEqual(len(words), n_words)

    def test_quoted_template_is_ignored(self):
        """整段引用（没有用户自己写的内容）不能当成回执。"""
        parsed = V.parse_mail_body(V.strip_quoted(QQ_QUOTE))
        self.assertEqual(parsed, {
            "forgot": [], "forgot_numbers": [], "all_remembered": False, "new_words": "",
        })

    def test_strip_quoted_keeps_user_lines(self):
        body = "忘了：abandon\n\n> 引用的一行\n------------------ 原始邮件 ------------------\n忘记：x"
        self.assertEqual(V.strip_quoted(body).strip(), "忘了：abandon")


class TestNumberReply(unittest.TestCase):
    """只回编号（邮件 ① 区的序号）—— 手机上打字最少的方式。"""

    def test_number_only(self):
        parsed = V.parse_mail_body("忘了 3 12 27")
        self.assertEqual(parsed["forgot_numbers"], [3, 12, 27])
        self.assertEqual(parsed["forgot"], [])

    def test_number_after_keyword_line(self):
        parsed = V.parse_mail_body("忘了：\n3, 12\n")
        self.assertEqual(parsed["forgot_numbers"], [3, 12])

    def test_chinese_sentence_with_number_is_not_an_index(self):
        # 「忘了 3 个词」不是编号 3
        parsed = V.parse_mail_body("忘了 3 个词")
        self.assertEqual(parsed["forgot_numbers"], [])
        parsed = V.parse_mail_body("今天忘了 3 个词")
        self.assertEqual(parsed["forgot_numbers"], [])

    def test_mixed_words_and_numbers(self):
        parsed = V.parse_mail_body("忘了 abandon, 5")
        self.assertEqual(parsed["forgot"], ["abandon"])
        self.assertEqual(parsed["forgot_numbers"], [])

    def test_numbers_to_words(self):
        scope = [{"word": "alpha"}, {"word": "beta"}, {"word": "gamma"}]
        self.assertEqual(V.numbers_to_words(scope, [1, 3]), ["alpha", "gamma"])
        self.assertEqual(V.numbers_to_words(scope, [1, 9, 0]), ["alpha"])  # 越界忽略


class TestReviewDay(unittest.TestCase):
    def test_from_quoted_subject(self):
        """隔几天才回信，也要能从引用标题里认出是哪天的复习。"""
        self.assertEqual(V._find_review_day(QQ_QUOTE, date(2026, 12, 14)), date(2026, 12, 11))
        self.assertIsNone(V._find_review_day("没有引用", date(2026, 12, 14)))

    def test_new_subject_format_still_parsed(self):
        """新主题形如「[四级 82/1800 打卡12天 今天27词] 12月11日 还剩182天」。"""
        quote = ("主　题: [四级 82/1800 打卡12天 今天27词] 12月11日 还剩182天\n"
                 "【第三步】回执\n    都记得")
        self.assertEqual(V._find_review_day(quote, date(2026, 12, 12)), date(2026, 12, 11))


class TestOwnReview(unittest.TestCase):
    def test_own_mail_is_skipped(self):
        own = _msg(
            "From: you@example.com\r\nTo: you@example.com\r\n"
            "Subject: 【四级单词・复习第 5 天】12月11日 周五\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n【第一步】\n"
        )
        self.assertTrue(V._is_own_review(str(own["Subject"]), own, V._msg_text(own)))

    def test_reply_is_not_own_mail(self):
        reply = _msg(
            "From: you@example.com\r\nTo: you@example.com\r\n"
            "Subject: 回复：【四级单词・复习第 5 天】12月11日 周五\r\n"
            "In-Reply-To: <a@b>\r\nReferences: <a@b>\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n都记得"
        )
        self.assertFalse(V._is_own_review(str(reply["Subject"]), reply, V._msg_text(reply)))

    def test_new_subject_format_counts_as_own(self):
        m = _msg(
            "From: you@example.com\r\nTo: you@example.com\r\n"
            "Subject: [四级 82/1800 打卡12天 今天27词] 12月11日 还剩182天\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n【第一步】\n"
        )
        self.assertTrue(V._is_own_review(str(m["Subject"]), m, V._msg_text(m)))


class TestPhoto(unittest.TestCase):
    def test_photo_lines_roundtrip(self):
        lines = V.photo_lines([
            ("endure", "ɪnˈdjʊə(r)", "v. 忍受；容忍"),
            ("take off", "", "v. 起飞"),
            ("lonely", "ˈləʊnli", ""),
            ("weird|word", "w", "n. 带竖线|的释义"),
        ])
        items, skipped = V.extract_words_from_text(lines)
        self.assertFalse(skipped)
        self.assertEqual([w for w, *_ in items], ["endure", "take off", "lonely", "weird word"])
        self.assertEqual(items[0][1], "ɪnˈdjʊə(r)")
        self.assertNotIn("|", items[3][2])

    def test_mail_images_picks_attachment(self):
        msg = EmailMessage()
        msg["From"] = "you@example.com"
        msg["To"] = "you@example.com"
        msg["Subject"] = "单词照片"
        msg.set_content("看图")
        msg.add_attachment(b"\xff\xd8" + b"0" * 5000, maintype="image", subtype="jpeg",
                           filename="page.jpg")
        msg.add_attachment(b"tiny", maintype="image", subtype="png", filename="icon.png")
        imgs = V._mail_images(dict(V.DEFAULT_CONFIG), msg)
        self.assertEqual(len(imgs), 1)          # 太小的图标不算
        self.assertEqual(imgs[0][0], "image/jpeg")
        self.assertGreater(len(imgs[0][1]), 2000)


class TestFatigueAndCap(unittest.TestCase):
    """连续几天收到信却没回执 → 自动减量；每天的词量上限照常生效。"""

    def _conn(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(V.SCHEMA)
        return conn

    def test_no_history_keeps_full_size(self):
        conn = self._conn()
        self.assertEqual(
            V.fatigue_state(dict(V.DEFAULT_CONFIG), conn, date(2026, 12, 11)), (1.0, 0))

    def test_four_days_silent_halves(self):
        conn = self._conn()
        conn.execute("INSERT INTO history (day, action) VALUES ('2026-12-07', 'remember')")
        for d in ("2026-12-08", "2026-12-09", "2026-12-11"):
            conn.execute("INSERT INTO daily (day, sent_at, due_count, channel)"
                         " VALUES (?, '07:30', 10, 'email')", (d,))
        conn.commit()
        scale, gap = V.fatigue_state(dict(V.DEFAULT_CONFIG), conn, date(2026, 12, 11))
        self.assertEqual(gap, 4)
        self.assertAlmostEqual(scale, 0.5)

    def test_recent_feedback_keeps_full_size(self):
        conn = self._conn()
        conn.execute("INSERT INTO history (day, action) VALUES ('2026-12-10', 'remember')")
        conn.commit()
        self.assertEqual(V.fatigue_state(dict(V.DEFAULT_CONFIG), conn, date(2026, 12, 11)),
                         (1.0, 1))

    def test_silence_without_sends_keeps_full_size(self):
        # 几天没打卡，但这几天也没发过信（比如还没开始用）→ 不该减量
        conn = self._conn()
        conn.execute("INSERT INTO history (day, action) VALUES ('2026-12-01', 'remember')")
        conn.commit()
        self.assertEqual(V.fatigue_state(dict(V.DEFAULT_CONFIG), conn, date(2026, 12, 11)),
                         (1.0, 10))

    def test_fetch_due_scales_cap(self):
        conn = self._conn()
        for i in range(10):
            conn.execute(
                "INSERT INTO words (key, word, added_date, stage, next_review)"
                " VALUES (?, ?, '2026-12-01', 1, '2026-12-11')", (f"w{i}", f"w{i}"))
        conn.commit()
        cfg = dict(V.DEFAULT_CONFIG)
        cfg["daily_cap"] = 6
        rows, _ = V.fetch_due(cfg, conn, date(2026, 12, 11))
        self.assertEqual(len(rows), 6)
        rows, overflow = V.fetch_due(cfg, conn, date(2026, 12, 11), cap_scale=0.5)
        self.assertEqual(len(rows), 3)          # 6 的一半
        self.assertEqual(len(overflow), 7)      # 剩下的都顺延

    def test_fetch_due_halves_even_below_cap(self):
        conn = self._conn()
        for i in range(10):
            conn.execute(
                "INSERT INTO words (key, word, added_date, stage, next_review)"
                " VALUES (?, ?, '2026-12-01', 1, '2026-12-11')", (f"w{i}", f"w{i}"))
        conn.commit()
        cfg = dict(V.DEFAULT_CONFIG)
        cfg["daily_cap"] = 180                    # 上限没卡住，也要减半
        rows, _ = V.fetch_due(cfg, conn, date(2026, 12, 11))
        self.assertEqual(len(rows), 10)
        rows, overflow = V.fetch_due(cfg, conn, date(2026, 12, 11), cap_scale=0.5)
        self.assertEqual(len(rows), 5)
        self.assertEqual(len(overflow), 5)


class TestDefaults(unittest.TestCase):
    def test_no_personal_mailbox_committed(self):
        """防止把私人邮箱/密钥提交进仓库。"""
        self.assertEqual(V.DEFAULT_CONFIG["sender"], "you@example.com")
        self.assertEqual(V.DEFAULT_CONFIG["ai_api_key"], "")
        self.assertIn("在这里", V.DEFAULT_CONFIG["auth_code"])

    def test_sender_from_environment(self):
        """云端跑（GitHub Actions）时靠环境变量给邮箱，不写 config.json。"""
        tmp_cfg = Path(__file__).parent / "_cfg_env_test.json"
        tmp_cfg.write_text("{}", encoding="utf-8")
        old = V.CONFIG_PATH
        V.CONFIG_PATH = tmp_cfg
        try:
            with mock.patch.dict(os.environ, {
                "VOCAB_SENDER": "a@b.c",
                "VOCAB_RECIPIENTS": "a@b.c, d@e.f",
            }):
                cfg = V.load_config()
        finally:
            V.CONFIG_PATH = old
            tmp_cfg.unlink(missing_ok=True)
        self.assertEqual(cfg["sender"], "a@b.c")
        self.assertEqual(cfg["recipients"], ["a@b.c", "d@e.f"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
