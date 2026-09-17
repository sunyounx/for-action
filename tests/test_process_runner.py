import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from src.process_runner import run_logged_process


class ProcessRunnerTests(unittest.TestCase):
    def run_code(self, code, timeout=2):
        lines = []
        rc = run_logged_process(
            [sys.executable, "-u", "-c", code], env=os.environ.copy(),
            timeout=timeout, on_line=lines.append,
        )
        return rc, lines

    def test_normal_output_and_exit_status(self):
        rc, lines = self.run_code("print('one'); print('two',end=''); raise SystemExit(3)")
        self.assertEqual((rc, lines), (3, ["one", "two"]))

    def test_silent_and_partial_output_deadlines(self):
        for code in ["import time; time.sleep(60)",
                     "import time; print('partial',end='',flush=True); time.sleep(60)"]:
            start = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                self.run_code(code, timeout=.3)
            self.assertLess(time.monotonic() - start, 3)

    def test_descendant_holding_pipe_cannot_hang_runner(self):
        code = ("import subprocess,sys; "
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])")
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_code(code, timeout=.3)

    def test_large_unterminated_output_is_bounded(self):
        rc, lines = self.run_code("import sys;sys.stdout.write('x'*100000)")
        self.assertEqual(rc, 0)
        self.assertEqual(sum(map(len, lines)), 100000)
        self.assertLessEqual(max(map(len, lines)), 32768)

    def test_timeout_clears_running_state_and_next_run_succeeds(self):
        with patch.dict(os.environ, {"START_SCHEDULER": "0"}):
            import server
        with patch.object(server, "run_logged_process",
                          side_effect=subprocess.TimeoutExpired("test", 1)):
            thread = server._daily_job(defer=True)
            thread.join(3)
            self.assertEqual(server.last_run["status"], "error")
        with patch.object(server, "run_logged_process", return_value=0) as run:
            thread = server._daily_job(defer=True)
            thread.join(3)
            self.assertEqual(server.last_run["status"], "success")
            self.assertEqual(run.call_args.kwargs["env"]["TEAMS_DEFER"], "1")


if __name__ == "__main__":
    unittest.main()