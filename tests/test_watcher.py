"""The watcher must pick up what voice_issue.py writes while it is running."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))
import voice_issue  # noqa: E402


class WatcherTest(unittest.TestCase):
    def test_transcript_written_while_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox, processed = Path(tmp) / "outbox", Path(tmp) / "processed"
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "local_backend" / "watcher.py"), "--dry-run", "--outbox", str(outbox),
                 "--config", str(ROOT / "config" / "repos.example.json")],
                stdout=subprocess.DEVNULL, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            try:
                time.sleep(2)
                voice_issue.write_transcript(outbox, "sunward", "the login button does nothing", "en", "small")
                deadline = time.time() + 8
                while time.time() < deadline and not list(processed.glob("*.json")):
                    time.sleep(0.2)
                self.assertEqual(len(list(processed.glob("*.json"))), 1)
                self.assertEqual(list(outbox.glob("*.json")), [])
            finally:
                proc.terminate()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
