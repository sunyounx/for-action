"""Linux subprocess supervision: deadlines apply even with silent or partial output."""
import os
import selectors
import signal
import subprocess
import time


# 직계 자식이 끝난 뒤 손자 프로세스(ffmpeg 등)가 stdout을 쥐고 있어도 이 시간만 기다리고 반환한다.
# (EOF를 무한정 기다리면 main.py가 끝났는데도 전체 타임아웃까지 '실행 중'으로 남는다.)
EXIT_DRAIN_GRACE_SEC = 5


def run_logged_process(cmd, *, env, timeout, on_line, on_heartbeat=None):
    proc = subprocess.Popen(
        cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    started = time.monotonic()
    next_heartbeat = started + 60
    pending = b""
    exited_at = None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                now = time.monotonic()
                if now - started >= timeout:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                if on_heartbeat and now >= next_heartbeat:
                    on_heartbeat(int(now - started))
                    next_heartbeat = now + 60
                for key, _ in selector.select(min(0.2, timeout - (now - started))):
                    chunk = os.read(key.fileobj.fileno(), 16384)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    pending += chunk
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        on_line(line.decode("utf-8", errors="replace"))
                    # Bound memory even when a child never emits a newline.
                    if len(pending) >= 16384:
                        on_line(pending.decode("utf-8", errors="replace"))
                        pending = b""
                if proc.poll() is not None:
                    if exited_at is None:
                        exited_at = time.monotonic()
                    if not selector.get_map() or time.monotonic() - exited_at >= EXIT_DRAIN_GRACE_SEC:
                        if pending:
                            on_line(pending.decode("utf-8", errors="replace"))
                        return proc.returncode
    finally:
        # Also reap descendants holding stdout open after the direct child exits.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=10)
        proc.stdout.close()