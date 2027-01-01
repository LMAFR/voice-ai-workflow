"""Who can give Claude work, and what /retry does. Run: python -m unittest discover tests"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vps_backend"))
import issue_api  # noqa: E402
import issue_poller as poller  # noqa: E402

REPO = "me/app"


class PollerTest(unittest.TestCase):
    def setUp(self):
        self.login, self.access, self.session_up, self.comments, self.sent = "Me", True, True, [], []
        self.issue = {"number": 7, "title": "t", "url": "u", "labels": [], "updatedAt": "1", "author": {"login": "me"}}
        self.cfg = {"repos": poller.normalize_repos([REPO]), "workdir": tempfile.mkdtemp(), "tmux_session": "s"}
        self.state = {"repos": {}}

        def dispatch(_session, _repo, number, _url, _clone, _token=None, resume=False):
            if self.session_up:
                self.sent.append((number, resume))
            return self.session_up

        def comments(*_):
            if self.comments is None:
                raise RuntimeError("network")
            return self.comments

        for name, fake in {
            "login_for": lambda _t: self.login,
            "list_open_issues": lambda *_: [self.issue],
            "list_comments": comments,
            "repo_access": lambda *_: {"read": self.access, "write": self.access, "error": None},
            "ensure_clone": lambda *_: Path("/clone"),
            "add_label": lambda *_: None, "send_alert": lambda *_: None, "save_state": lambda _s: None,
            "dispatch_to_claude": dispatch, "log": lambda _m: None,
        }.items():
            p = mock.patch.object(poller, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def poll(self):
        poller.poll_once(self.cfg, self.state)

    def comment(self, login, body="/retry"):
        self.comments = (self.comments or []) + [{"id": len(self.comments or []) + 1, "login": login, "body": body}]
        self.issue["updatedAt"] += "1"

    def test_own_issue_is_dispatched_once(self):
        self.poll(); self.poll()
        self.assertEqual(self.sent, [(7, False)])

    def test_strangers_issue_waits_for_a_trusted_retry(self):
        self.issue["author"] = {"login": "stranger"}
        self.poll(); self.poll()
        self.comment("stranger"); self.poll()
        self.assertEqual(self.sent, [])
        self.comment("ME"); self.poll(); self.poll()
        self.assertEqual(len(self.sent), 1)

    def test_approved_issue_survives_a_closed_session(self):
        self.issue["author"] = {"login": "stranger"}
        self.poll()
        self.session_up = False
        self.comment("me"); self.poll()
        self.session_up = True
        self.poll()
        self.assertEqual(len(self.sent), 1)

    def test_strangers_issue_left_pending_by_an_older_version_is_not_sent(self):
        self.issue["author"] = {"login": "stranger"}
        poller.set_issue_state(self.state, REPO, 7, status="pending_session")
        self.poll()
        self.assertEqual(self.sent, [])

    def test_allowed_authors(self):
        self.issue["author"] = {"login": "Teammate"}
        self.cfg["allowed_authors"] = ["teammate"]
        self.poll()
        self.assertEqual(len(self.sent), 1)

    def test_nothing_is_sent_when_nobody_can_be_trusted(self):
        self.login, self.issue["author"] = "", None
        self.poll()
        self.assertEqual(self.sent, [])

    def test_retry_continues_a_dispatched_issue_once(self):
        self.poll()
        self.comment("me", "looks good"); self.poll()
        self.comment("stranger"); self.poll()
        self.assertEqual(len(self.sent), 1)
        self.comment("me"); self.poll(); self.poll()
        self.assertEqual(self.sent, [(7, False), (7, True)])

    def test_upgrade_does_not_repeat_an_old_retry(self):
        self.comment("me")
        poller.set_issue_state(self.state, REPO, 7, status="dispatched")
        self.poll()
        self.assertEqual(self.sent, [])
        self.comment("me"); self.poll()
        self.assertEqual(self.sent, [(7, True)])

    def test_retry_is_not_lost_when_comments_cannot_be_read(self):
        self.poll()
        self.comment("me")
        kept, self.comments = self.comments, None
        self.poll()
        self.comments = kept
        self.poll()
        self.assertEqual(self.sent, [(7, False), (7, True)])

    def test_retry_after_access_is_granted(self):
        self.access = False
        self.poll()
        self.access = True
        self.poll()
        self.assertEqual(self.sent, [])
        self.comment("me"); self.poll()
        self.assertEqual(len(self.sent), 1)

    def test_allowed_authors_must_be_a_list(self):
        path = Path(self.cfg["workdir"]) / "c.json"
        path.write_text(json.dumps({"repos": [REPO], "allowed_authors": "me"}))
        with self.assertRaises(SystemExit):
            poller.load_cfg(path)


class ApiSecretTest(unittest.TestCase):
    def post(self, secret):
        body = json.dumps({"secret": secret}).encode()
        h = issue_api.Handler.__new__(issue_api.Handler)
        h.path, h.headers, h.rfile = "/issue", {"Content-Length": str(len(body))}, io.BytesIO(body)
        h.secret, h.cfg, out = "contraseña", {"repos": {}}, []
        h._send = lambda status, _body: out.append(status)
        with contextlib.redirect_stderr(io.StringIO()):
            h.do_POST()
        return out

    def test_secrets_with_accents(self):
        self.assertEqual(self.post("contrasena"), [401])
        self.assertEqual(self.post("contraseña"), [400])  # accepted, then refused for being empty


if __name__ == "__main__":
    unittest.main()
