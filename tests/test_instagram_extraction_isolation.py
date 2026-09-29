import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pandas as pd

from src import instagram_insights
from src import instagram_media_worker
from src import tfidf_corpus
from src.notifier import build_instagram_daily_insights_card


class InstagramExtractionIsolationTests(unittest.TestCase):
    def setUp(self):
        self._old_worker_module = instagram_insights.MEDIA_WORKER_MODULE
        self._old_data_dir = instagram_insights.DATA_DIR
        self._old_timeout = os.environ.get("INSTAGRAM_TEXT_EXTRACT_TIMEOUT_SEC")
        instagram_insights.MEDIA_WORKER_MODULE = "tests.stub_media_worker"
        self.temp_dir = tempfile.TemporaryDirectory()
        instagram_insights.DATA_DIR = Path(self.temp_dir.name)
        os.environ["INSTAGRAM_TEXT_EXTRACT_TIMEOUT_SEC"] = "1"

    def tearDown(self):
        instagram_insights.MEDIA_WORKER_MODULE = self._old_worker_module
        instagram_insights.DATA_DIR = self._old_data_dir
        if self._old_timeout is None:
            os.environ.pop("INSTAGRAM_TEXT_EXTRACT_TIMEOUT_SEC", None)
        else:
            os.environ["INSTAGRAM_TEXT_EXTRACT_TIMEOUT_SEC"] = self._old_timeout
        self.temp_dir.cleanup()

    def _post(self, name, caption="caption"):
        path = Path(self.temp_dir.name) / name
        path.write_bytes(b"stub media")
        return {"caption": caption, "local_path": name, "media_type": "VIDEO"}

    def test_timed_out_worker_is_killed_and_next_post_continues(self):
        posts = pd.DataFrame(
            [self._post("hang-video.mp4", "kept caption"), self._post("next-video.mp4", "next caption")]
        )
        started = time.monotonic()
        result = instagram_insights.extract_content_for_all_posts(posts)
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 8)
        self.assertEqual(result.loc[0, "content_text"], "kept caption")
        self.assertEqual(result.loc[0, "content_extraction_status"], "degraded_timeout")
        self.assertEqual(result.loc[1, "content_text"], "next caption\nstub text next-video.mp4")
        self.assertEqual(result.loc[1, "content_extraction_status"], "ok")

    def test_timeout_kills_descendant_process_group(self):
        with tempfile.NamedTemporaryFile(delete=False) as pid_file:
            pid_path = pid_file.name
        try:
            os.environ["STUB_CHILD_PID_FILE"] = pid_path
            posts = pd.DataFrame([self._post("hang-child-video.mp4")])
            result = instagram_insights.extract_content_for_all_posts(posts)
            self.assertEqual(result.loc[0, "content_extraction_status"], "degraded_timeout")
            deadline = time.monotonic() + 2
            child_pid = int(Path(pid_path).read_text(encoding="utf-8"))
            while time.monotonic() < deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                self.fail("timed-out worker descendant is still alive")
        finally:
            os.environ.pop("STUB_CHILD_PID_FILE", None)
            Path(pid_path).unlink(missing_ok=True)

    def test_worker_crash_keeps_caption_and_marks_degraded(self):
        result = instagram_insights.extract_content_for_all_posts(
            pd.DataFrame([self._post("crash-video.mp4", "available caption")])
        )
        self.assertEqual(result.loc[0, "content_text"], "available caption")
        self.assertEqual(result.loc[0, "content_extraction_status"], "degraded_worker_error")

    def test_caption_only_post_does_not_start_worker(self):
        called = False

        def fail_if_called(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("caption-only post started a worker")

        old_runner = instagram_insights._run_media_worker
        instagram_insights._run_media_worker = fail_if_called
        try:
            result = instagram_insights.extract_content_for_all_posts(
                pd.DataFrame([{"caption": "caption only", "local_path": "", "media_type": "VIDEO"}])
            )
        finally:
            instagram_insights._run_media_worker = old_runner
        self.assertFalse(called)
        self.assertEqual(result.loc[0, "content_text"], "caption only")
        self.assertEqual(result.loc[0, "content_extraction_status"], "caption_only")

    def test_default_concurrency_is_one(self):
        self.assertEqual(
            instagram_insights.extract_content_for_all_posts.__defaults__,
            (1,),
        )
        active = 0
        peak = 0
        lock = threading.Lock()
        old_runner = instagram_insights._run_media_worker

        def fake_runner(*args):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            return "worker text", "ok", ""

        instagram_insights._run_media_worker = fake_runner
        try:
            result = instagram_insights.extract_content_for_all_posts(
                pd.DataFrame([self._post(f"item-{i}.mp4") for i in range(3)])
            )
        finally:
            instagram_insights._run_media_worker = old_runner
        self.assertEqual(peak, 1)
        self.assertTrue((result["content_extraction_status"] == "ok").all())

    def test_active_false_is_not_used(self):
        class FailedState:
            name = "FAILED"

        class FailedFile:
            state = FailedState()

        class FakeGenai:
            def get_file(self, _name):
                return FailedFile()

        uploaded = type("Uploaded", (), {"name": "safe-test-name"})()
        self.assertFalse(
            instagram_media_worker._wait_file_active(
                FakeGenai(), uploaded, timeout_s=1, poll_s=0
            )
        )

    def test_aggregate_warning_reaches_insights_and_card(self):
        original_extractor = instagram_insights.extract_content_for_all_posts
        original_keywords = instagram_insights.compute_tfidf_keywords
        original_notable = instagram_insights.pick_notable_posts
        original_trends = instagram_insights.extract_trend_expressions
        original_corpus = tfidf_corpus.update_instagram_idf_corpus
        instagram_insights.extract_content_for_all_posts = lambda _df: pd.DataFrame(
            [
                {
                    "media_id": "one",
                    "caption": "kept caption",
                    "content_text": "kept caption",
                    "content_extraction_status": "degraded_timeout",
                    "like_count": 1,
                    "comments_count": 0,
                }
            ]
        )
        instagram_insights.compute_tfidf_keywords = lambda *_args, **_kwargs: (
            pd.DataFrame(),
            {},
        )
        instagram_insights.pick_notable_posts = lambda *_args, **_kwargs: pd.DataFrame()
        instagram_insights.extract_trend_expressions = lambda *_args, **_kwargs: []
        tfidf_corpus.update_instagram_idf_corpus = lambda _df: (
            Path(self.temp_dir.name) / "stub.parquet"
        )
        try:
            insights = instagram_insights.extract_insights_for_posts(
                pd.DataFrame([{"media_id": "one"}])
            )
        finally:
            instagram_insights.extract_content_for_all_posts = original_extractor
            instagram_insights.compute_tfidf_keywords = original_keywords
            instagram_insights.pick_notable_posts = original_notable
            instagram_insights.extract_trend_expressions = original_trends
            tfidf_corpus.update_instagram_idf_corpus = original_corpus

        self.assertIn("extraction_warning", insights)
        self.assertIn("일부 실패", insights["extraction_warning"])
        card = build_instagram_daily_insights_card(pd.DataFrame(), insights)
        card_text = str(card)
        self.assertNotIn("텍스트 추출 일부 실패", card_text)


if __name__ == "__main__":
    unittest.main()