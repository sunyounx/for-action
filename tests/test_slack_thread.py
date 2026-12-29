import json
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from src import db, notifier

CH = "slack:C1"


class FakeDb:
    """pending_teams·slack_threads에 쓰는 SQL만 흉내 낸다."""

    def __init__(self, rows=()):
        self.rows = {i: list(r) for i, r in enumerate(rows, 1)}  # id → [url, payload, label]
        self.threads = {}

    def execute(self, sql, params=(), fetch=False):
        if "FROM slack_threads" in sql:
            return [], [self.threads[params[0]]] if params[0] in self.threads else []
        if "INTO slack_threads" in sql:
            self.threads[params[0]] = params[1:]
        elif "UPDATE slack_threads" in sql:
            self.threads[params[1]] = (self.threads[params[1]][0], params[0])
        elif sql.startswith("DELETE"):
            del self.rows[params[0]]
        elif "RETURNING" in sql:
            for rid in sorted(self.rows):
                if rid not in params[1]:
                    return [], [(rid, *self.rows[rid])]
            return [], []
        return [], []


def card():
    return notifier._build_message(
        {"tfidf": pd.DataFrame([{"keyword": "수분<광>", "tfidf_score": 0.5}])}, brand_label="A&B")


def slack_ok(ts="1.0"):
    return MagicMock(json=lambda: {"ok": True, "ts": ts})


class SlackThreadTests(unittest.TestCase):
    def flush(self, fake, post):
        with patch.object(db, "execute", fake.execute), patch.object(notifier.requests, "post", post), \
                patch.object(notifier.time, "sleep"):
            return notifier.flush_pending_teams()

    def test_one_parent_then_replies(self):
        fake = FakeDb([(CH, json.dumps(card()), "a"), (CH, json.dumps(card()), "b")])
        post = MagicMock(return_value=slack_ok("9.9"))
        self.assertEqual(self.flush(fake, post), 2)
        bodies = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual([b.get("thread_ts") for b in bodies], [None, "9.9", "9.9"])
        self.assertEqual({b["channel"] for b in bodies}, {"C1"})

    def test_parent_is_reused_on_later_runs(self):
        fake = FakeDb([(CH, json.dumps(card()), "a")])
        self.flush(fake, MagicMock(return_value=slack_ok("9.9")))
        fake.rows = {5: [CH, json.dumps(card()), "late"]}
        post = MagicMock(return_value=slack_ok("10.0"))
        self.flush(fake, post)
        self.assertEqual([c.kwargs["json"]["thread_ts"] for c in post.call_args_list], ["9.9"])

    def test_next_day_broadcasts_one_short_notice(self):
        fake = FakeDb([(CH, json.dumps(card()), "a"), (CH, json.dumps(card()), "b")])
        fake.threads["C1"] = ("9.9", "1/1 이전")
        post = MagicMock(return_value=slack_ok("10.0"))
        self.assertEqual(self.flush(fake, post), 2)
        bodies = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual({b["thread_ts"] for b in bodies}, {"9.9"})
        self.assertEqual([b.get("reply_broadcast", False) for b in bodies], [True, False, False])

    def test_failing_slack_row_does_not_block_teams_rows(self):
        fake = FakeDb([(CH, json.dumps(card()), "a"), ("https://teams.test/x", "{}", "b")])

        def post(url, **kw):
            if "slack.com" in url:
                return MagicMock(json=lambda: {"ok": False, "error": "not_in_channel"})
            return MagicMock(status_code=202)
        self.assertEqual(self.flush(fake, post), 1)
        self.assertEqual(list(fake.rows), [1])  # 다음 flush가 다시 보낸다

    def test_review_card_keeps_expressions_and_one_keyword_line(self):
        full = notifier._build_message({
            "tfidf": pd.DataFrame([{"keyword": "피부", "tfidf_score": 0.5}]),
            "unusual_keywords": pd.DataFrame([{"keyword": k, "idf": 17223.01} for k in ("GOOD", "세모")]),
            "llm_expressions": [{"expression": f"표현{i}"} for i in range(10)],
            "novel_expressions": [{"phrase": "신규"}],
        }, brand_label="A&B")
        title, blocks = notifier._slack_blocks(full, "12/29")
        self.assertEqual(title, "📊 12/29 리뷰")
        self.assertEqual([b["type"] for b in blocks], ["header", "rich_text", "rich_text"])
        bullets = blocks[1]["elements"][1]["elements"]
        self.assertEqual([b["elements"][0]["text"] for b in bullets], [f"표현{i}" for i in range(5)])
        self.assertEqual([e["text"] for e in blocks[2]["elements"][0]["elements"]],
                         ["📈 오늘의 트렌드 키워드", "\nGOOD · 세모"])

    def test_instagram_card_keeps_reasons(self):
        full = notifier.build_instagram_daily_insights_card(None, {
            "keywords": pd.DataFrame([{"keyword": k, "like_sum": 41, "comment_sum": 8, "doc_count": 1}
                                      for k in ("연말", "피곤", "일본")]),
            "trend_expressions": [{"expression": "냅다", "reason": "바로 행동할 때"}],
        }, title_override="📱 A 인스타그램 일일 인사이트")
        title, blocks = notifier._slack_blocks(full, "12/29")
        self.assertEqual(title, "📱 12/29 인스타그램")
        item = blocks[1]["elements"][1]["elements"][0]["elements"]
        self.assertEqual([e["text"] for e in item], ["냅다", "\n바로 행동할 때"])
        self.assertEqual(blocks[2]["elements"][0]["elements"][1]["text"], "\n연말 · 피곤 · 일본")


if __name__ == "__main__":
    unittest.main()
