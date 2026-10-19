import os
import unittest
from unittest.mock import patch

import pandas as pd

with patch.dict(os.environ, {"START_SCHEDULER": "0"}):
    import run_instagram_daily as rid
from src import config

CHANNEL = "https://example.test/channel"
CHAT = "https://example.test/chat"
EXPRS = [{"expression": "촉촉해요", "reason": "r"}]


class CardWebhooksTests(unittest.TestCase):
    def test_channel_and_chat(self):
        self.assertEqual(rid._card_webhooks(CHANNEL, CHAT), [CHANNEL, CHAT])

    def test_same_url_sent_once(self):
        self.assertEqual(rid._card_webhooks(CHANNEL, CHANNEL), [CHANNEL])

    def test_no_chat_keeps_single_destination(self):
        self.assertEqual(rid._card_webhooks(CHANNEL, None), [CHANNEL])


class DualSendTests(unittest.TestCase):
    def test_review_only_card_goes_to_both_rooms(self):
        with patch.object(rid, "send_instagram_daily_insights", return_value=True) as send:
            self.assertTrue(rid.send_review_only_card(EXPRS, CHANNEL, "t", None, chat_webhook_url=CHAT))
        self.assertEqual([c.kwargs["webhook_url"] for c in send.call_args_list], [CHANNEL, CHAT])

    def test_one_room_failing_still_counts_as_sent(self):
        with patch.object(rid, "send_instagram_daily_insights", side_effect=[False, True]):
            self.assertTrue(rid.send_review_only_card(EXPRS, CHANNEL, "t", None, chat_webhook_url=CHAT))

    def test_empty_instagram_day_sends_review_card_to_both_rooms(self):
        with patch.object(rid, "send_instagram_daily_insights", return_value=True) as send:
            ok = rid._run_insights_and_send(
                pd.DataFrame(), [], None, False, CHANNEL, "t", None, "menokin", 0.0,
                review_expressions=EXPRS, chat_webhook_url=CHAT,
            )
        self.assertTrue(ok)
        self.assertEqual([c.kwargs["webhook_url"] for c in send.call_args_list], [CHANNEL, CHAT])


class ConfigTests(unittest.TestCase):
    def test_chat_webhook_url_is_parsed(self):
        raw = ('[{"id":"menokin","name":"메노킨","instagram_targets":"a",'
               f'"teams_webhook_url":"{CHANNEL}","chat_webhook_url":"{CHAT}",'
               '"review_expressions_in_instagram":true}]')
        with patch.dict(os.environ, {"PIPELINE_BRANDS_JSON": raw}):
            brand = config.load_pipeline_brands()[0]
        self.assertEqual((brand["teams_webhook_url"], brand["chat_webhook_url"]), (CHANNEL, CHAT))


class NormalBrandHookTests(unittest.TestCase):
    """일반 모드 브랜드(labs): 채널방에 가는 모든 카드를 chat_webhook_url에도 보낸다."""

    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"START_SCHEDULER": "0"}):
            import main
        cls.main = main

    def args(self, no_chat=False):
        return type("Args", (), {"no_chat": no_chat})()

    def test_unique_hooks_keeps_order_and_drops_blanks(self):
        self.assertEqual(self.main._unique_hooks(CHANNEL, "", CHAT, CHANNEL, None), [CHANNEL, CHAT])

    def test_chat_hook_from_brand(self):
        self.assertEqual(self.main._brand_chat_hook(self.args(), {"chat_webhook_url": CHAT}), CHAT)

    def test_no_chat_flag_drops_chat_hook(self):
        self.assertEqual(self.main._brand_chat_hook(self.args(no_chat=True), {"chat_webhook_url": CHAT}), "")

    def test_expressions_webhook_is_chat_fallback(self):
        brand = {"teams_webhook_url": CHANNEL, "expressions_webhook_url": CHAT}
        self.assertEqual(self.main._brand_chat_hook(self.args(), brand), CHAT)

    def test_brand_without_chat_hook(self):
        self.assertEqual(self.main._brand_chat_hook(self.args(), {"teams_webhook_url": CHANNEL}), "")


if __name__ == "__main__":
    unittest.main()
