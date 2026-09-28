import os
import sys
import unittest
from datetime import datetime
from unittest.mock import patch

from src import process_runner
from src.process_runner import run_logged_process

with patch.dict(os.environ, {"START_SCHEDULER": "0"}):
    import server


def kst(hour, minute=0):
    return datetime(2026, 9, 28, hour, minute, tzinfo=server.KST)


class DescendantDrainTests(unittest.TestCase):
    def test_exited_child_returns_even_if_descendant_holds_pipe(self):
        code = ("import subprocess,sys; print('done', flush=True); "
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])")
        lines = []
        with patch.object(process_runner, "EXIT_DRAIN_GRACE_SEC", 0.3):
            rc = run_logged_process([sys.executable, "-u", "-c", code], env=os.environ.copy(),
                                    timeout=10, on_line=lines.append)
        self.assertEqual((rc, lines), (0, ["done"]))


class DeferDeadlineTests(unittest.TestCase):
    def test_1am_run_may_continue_until_1045(self):
        with patch.object(server, "_now_kst", return_value=kst(1)):
            self.assertEqual(server._defer_timeout_sec(), 9 * 3600 + 45 * 60)

    def test_late_start_still_gets_base_timeout(self):
        with patch.object(server, "_now_kst", return_value=kst(9)):
            self.assertEqual(server._defer_timeout_sec(), server.PIPELINE_TIMEOUT_SEC)


class LateSendTests(unittest.TestCase):
    def run_job(self, hour, **kw):
        server.last_run["status"] = "idle"
        with patch.object(server, "_now_kst", return_value=kst(hour)), \
                patch.object(server, "run_logged_process", return_value=0), \
                patch.object(server, "_send_job") as send:
            server._daily_job(**kw).join(3)
        return send

    def test_calc_finishing_after_11_flushes_immediately(self):
        self.run_job(12, defer=True).assert_called_once()

    def test_calc_finishing_before_11_waits_for_scheduled_send(self):
        self.run_job(7, defer=True).assert_not_called()

    def test_manual_immediate_run_never_flushes(self):
        self.run_job(12, defer=False).assert_not_called()


class BootCatchupTests(unittest.TestCase):
    def run_catchup(self, hour, pending, today):
        server.last_run["status"] = "idle"
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://test", "CATCHUP_ON_BOOT": "1"}), \
                patch.object(server, "_now_kst", return_value=kst(hour)), \
                patch.object(server, "_pending_counts", return_value=(pending, today)), \
                patch.object(server, "_send_job") as send, \
                patch.object(server, "_daily_job") as calc:
            server._boot_catchup()
        return send, calc

    def test_restart_after_11_sends_leftover_queue(self):
        send, calc = self.run_catchup(13, pending=3, today=3)
        send.assert_called_once()
        calc.assert_not_called()

    def test_restart_during_night_with_empty_queue_recomputes(self):
        send, calc = self.run_catchup(4, pending=0, today=0)
        calc.assert_called_once_with(defer=True)
        send.assert_not_called()

    def test_restart_during_night_after_queueing_does_nothing(self):
        send, calc = self.run_catchup(4, pending=2, today=2)
        send.assert_not_called()
        calc.assert_not_called()

    def test_restart_after_11_with_empty_queue_does_nothing(self):
        send, calc = self.run_catchup(15, pending=0, today=0)
        send.assert_not_called()
        calc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
