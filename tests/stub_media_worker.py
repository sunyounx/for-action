"""No-network worker used by extraction isolation tests."""

import json
import os
import sys
import time
import subprocess
from pathlib import Path


def main() -> int:
    input_path = Path(sys.argv[sys.argv.index("--input") + 1])
    output_path = Path(sys.argv[sys.argv.index("--output") + 1])
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    media_path = Path(payload["media_path"])
    if media_path.name.startswith("crash"):
        os._exit(7)
    if media_path.name.startswith("hang-child"):
        pid_file = os.environ.get("STUB_CHILD_PID_FILE")
        child = subprocess.Popen(["sleep", "60"])
        if pid_file:
            Path(pid_file).write_text(str(child.pid), encoding="utf-8")
        time.sleep(60)
    if media_path.name.startswith("hang"):
        time.sleep(60)
    output_path.write_text(
        json.dumps({"ok": True, "text": f"stub text {media_path.name}"}),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())