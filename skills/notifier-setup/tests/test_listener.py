"""Unit tests for the local partner listener (48-42464). Run: python3 -m unittest discover skills/notifier-setup/tests

No network: DevJock is a fake transport; the session registry is a temp folder."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import listener as L  # noqa: E402


class FakeDJ:
    """Stands in for listener.DevJock: a list of blogs on the task, and the posts made."""

    def __init__(self):
        self.blogs, self.posts, self.fail = [], [], False
        self.post_tasks = []
        self.next_id = 900

    def add(self, content, author=None):
        self.next_id += 1
        self.blogs.insert(0, {"blog_id": self.next_id, "content": content, "created_on": "2026-12-12 10:00:00",
                              "created_by": {"userid": 7, "user": "Cloud Head"} if author is None else author})
        return f"blog:{self.next_id}"

    def handoff_blogs(self, task, since=None):
        self.since = since
        return [x for x in self.blogs if not isinstance(x, dict) or x.get("task", "48-1") == task]

    def post(self, task, text, summary):
        if self.fail:
            raise L.DevJockError("down")
        self.posts.append(text)
        self.post_tasks.append(task)
        k = self.add(text)
        self.blogs[0]["task"] = task
        return k.split(":")[1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.reg = t / "sessions"
        self.reg.mkdir()
        self.env = mock.patch.dict(os.environ, {"DEVJOCK_LISTENER_HOME": str(t / "home"),
                                                "CLAUDE_SESSIONS_DIR": str(self.reg)})
        self.env.start()
        self.cfg = dict(L.DEFAULTS, handoff_task="48-1", default_session="dj_main",
                        sessions={"foodie": "dj_food"}, my_handles=["rohi"],
                        allowed_senders=[7])
        L.save_json(L.home() / "config.json", self.cfg)
        self.dj = FakeDJ()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def live(self, name, sid, pid=None):
        pid = pid or os.getpid()
        (self.reg / f"{pid}-{sid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid, "name": name}))

    def items(self):
        return L.read_state()["items"]


class TestParse(Base):
    def test_plain_default(self):
        self.assertEqual(L.parse_handoff("<p>TO-LOCAL: check the build</p>"), (None, "check the build"))

    def test_handle(self):
        self.assertEqual(L.parse_handoff("<p><strong>TO-LOCAL @foodie:</strong> plan dinner</p>"),
                         ("foodie", "plan dinner"))

    def test_markup_and_heading(self):
        self.assertEqual(L.parse_handoff("# TO-LOCAL: x<br>second line"), (None, "x\nsecond line"))

    def test_not_handoff(self):
        self.assertIsNone(L.parse_handoff("<p>FROM-LOCAL: Got it</p>"))
        self.assertIsNone(L.parse_handoff("<p>About TO-LOCAL: in the middle</p>"))

    def test_route(self):
        live = {"devjock_48-9_2026-12-12_x_builder": {}}
        self.assertEqual(L.route(self.cfg, None), "dj_main")
        self.assertEqual(L.route(self.cfg, "rohi"), "dj_main")
        self.assertEqual(L.route(self.cfg, "Foodie"), "dj_food")
        self.assertIsNone(L.route(self.cfg, "builder", live))   # no live-name fallback: hooks would never claim it
        self.assertIsNone(L.route(self.cfg, "someone-else", live))


class TestLifecycle(Base):
    def test_first_poll_seeds_without_replay(self):
        self.dj.add("<p>TO-LOCAL: old one</p>")
        self.assertEqual(L.poll(self.cfg, self.dj), 0)
        self.assertEqual([v["state"] for v in self.items().values()], ["seeded"])
        self.assertEqual(L.claim("dj_main", "s1"), [])

    def test_received_delivered_acked_done_once(self):
        L.poll(self.cfg, self.dj)                                   # seed (empty)
        key = self.dj.add("<p>TO-LOCAL: run the tests https://x.slack.com/archives/D1/p1765500000123456</p>")
        self.assertEqual(L.poll(self.cfg, self.dj), 1)
        self.assertEqual(self.items()[key]["state"], "received")
        self.assertEqual(L.poll(self.cfg, self.dj), 0)              # seen: not received twice
        got = L.claim("dj_main", "s1")
        self.assertEqual([k for k, _ in got], [key])
        self.assertEqual(L.claim("dj_main", "s1"), [])               # never claimed twice
        L.flush(self.cfg, self.dj)
        self.assertEqual(self.items()[key]["state"], "acked")
        self.assertEqual(len(self.dj.posts), 1)
        self.assertTrue(self.dj.posts[0].startswith("FROM-LOCAL: Got it, working on: run the tests"))
        self.assertIn("slack.com/archives/D1/p1765500000123456", self.dj.posts[0])
        L.flush(self.cfg, self.dj)
        self.assertEqual(len(self.dj.posts), 1)                     # ack posted exactly once
        L.poll(self.cfg, self.dj)                                    # our own FROM-LOCAL blogs are not hand-offs
        L.done(key, "All 40 tests pass.", self.cfg, self.dj)
        self.assertEqual(self.items()[key]["state"], "done")
        self.assertEqual(len(self.dj.posts), 2)
        self.assertTrue(self.dj.posts[1].startswith("FROM-LOCAL: All 40 tests pass."))
        with self.assertRaises(SystemExit):
            L.done(key, "again", self.cfg, self.dj)
        L.flush(self.cfg, self.dj)
        L.poll(self.cfg, self.dj)
        self.assertEqual(len(self.dj.posts), 2)
        self.assertEqual(L.claim("dj_main", "s1"), [])

    def test_ignored_handle_is_not_delivered(self):
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL @kjellyn: not mine</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[key]["state"], "ignored")
        self.assertEqual(L.claim("dj_main", "s"), [])

    def test_routing_to_handle_session(self):
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL @foodie: dinner</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(L.claim("dj_main", "s"), [])
        self.assertEqual([k for k, _ in L.claim("dj_food", "s2")], [key])

    def test_failed_ack_is_retried_not_duplicated(self):
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL: x</p>")
        L.poll(self.cfg, self.dj)
        L.claim("dj_main", "s")
        self.dj.fail = True
        L.flush(self.cfg, self.dj)
        self.assertEqual(self.items()[key]["state"], "delivered")
        self.dj.fail = False
        L.flush(self.cfg, self.dj, now=L.time.time() + 120)
        self.assertEqual(self.items()[key]["state"], "acked")
        self.assertEqual(len(self.dj.posts), 1)

    def test_result_waits_for_ack(self):
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL: x</p>")
        L.poll(self.cfg, self.dj)
        L.claim("dj_main", "s")
        self.dj.fail = True
        L.done(key, "finished", self.cfg, self.dj)
        self.assertEqual(self.items()[key]["state"], "delivered")
        self.dj.fail = False
        L.flush(self.cfg, self.dj, now=L.time.time() + 120)
        self.assertEqual(self.items()[key]["state"], "done")
        self.assertEqual([p.split(":")[1].strip()[:6] for p in self.dj.posts], ["Got it", "finish"])

    def test_undelivered_notice_once(self):
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL: x</p>")
        L.poll(self.cfg, self.dj)
        later = L.time.time() + 11 * 60
        L.flush(self.cfg, self.dj, now=later)
        L.flush(self.cfg, self.dj, now=later + 60)
        self.assertEqual(len(self.dj.posts), 1)
        self.assertIn("Not delivered yet", self.dj.posts[0])
        self.assertEqual(self.items()[key]["state"], "received")    # still delivered when the session starts


class TestHooks(Base):
    def run_wait(self, sid, max_seconds=3):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err), mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            code = L.hook_wait({"session_id": sid}, sleep=lambda s: L.time.sleep(0.01), max_seconds=max_seconds)
        return code, err.getvalue()

    def test_not_configured_is_noop(self):
        os.remove(L.home() / "config.json")
        self.assertEqual(L.hook_wait({"session_id": "s"}), 0)

    def test_non_target_session_exits_at_once(self):
        self.live("some_other_session", "s9")
        self.assertEqual(self.run_wait("s9")[0], 0)

    def test_wait_wakes_with_handoff_and_acks(self):
        self.live("dj_main", "s1")
        L.poll(self.cfg, self.dj)
        key = self.dj.add("<p>TO-LOCAL: summarize my day</p>")
        L.poll(self.cfg, self.dj)
        code, err = self.run_wait("s1")
        self.assertEqual(code, 2)
        self.assertIn("summarize my day", err)
        self.assertIn(f"done {key} --result", err)
        self.assertEqual(self.items()[key]["state"], "delivered")         # the hook posts nothing
        L.flush(self.cfg, self.dj)                                          # the daemon's next pass acks
        self.assertEqual(self.items()[key]["state"], "acked")
        self.assertEqual(self.run_wait("s1", max_seconds=0.2)[0], 0)   # re-armed wait: no re-fire

    def test_one_waiter_per_session(self):
        self.live("dj_main", "s1")
        run = L.home() / "run"
        run.mkdir(parents=True, exist_ok=True)
        with open(run / "s1.lock", "a+") as lk:
            L.fcntl.flock(lk, L.fcntl.LOCK_EX | L.fcntl.LOCK_NB)
            self.assertEqual(L.hook_wait({"session_id": "s1"}, max_seconds=1), 0)

    def test_session_gone_ends_wait(self):
        self.live("dj_main", "s1", pid=99999999)
        self.assertEqual(self.run_wait("s1", max_seconds=5)[0], 0)

    def test_prompt_hook_delivers_and_reminds(self):
        self.live("dj_main", "s1")
        L.poll(self.cfg, self.dj)
        k1 = self.dj.add("<p>TO-LOCAL: first</p>")
        L.poll(self.cfg, self.dj)
        net = mock.Mock(side_effect=AssertionError("a hook must not touch the network"))
        with redirect_stdout(io.StringIO()), mock.patch.object(L, "DevJock", net):
            out = L.hook_prompt({"session_id": "s1"})
            self.assertIn("first", out["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(self.items()[k1]["state"], "delivered")          # the daemon posts the ack
            out2 = L.hook_prompt({"session_id": "s1"})
        ctx2 = out2["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Still open", ctx2)
        self.assertIn("<<<", ctx2)                  # re-offered in full: a lost wake is recovered
        self.assertIn(f"done {k1}", ctx2)
        with redirect_stdout(io.StringIO()), mock.patch.object(L, "DevJock", net):
            out3 = L.hook_prompt({"session_id": "s1"})
        ctx3 = out3["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Reminder", ctx3)             # full text once, then one line
        self.assertNotIn("<<<", ctx3)
        self.assertIn(f"[{k1}]", ctx3)
        self.assertIn("continue", ctx3)
        L.flush(self.cfg, self.dj)
        self.assertEqual(self.items()[k1]["state"], "acked")
        L.dismiss(k1)
        with redirect_stdout(io.StringIO()), mock.patch.object(L, "DevJock", net):
            self.assertIsNone(L.hook_prompt({"session_id": "s1"}))       # dismissed: no more reminders


class TestStartAndInstall(Base):
    def test_start_missing_guarded(self):
        self.cfg["start_missing"] = "terminal"
        L.poll(self.cfg, self.dj)
        self.dj.add("<p>TO-LOCAL: x</p>")
        self.dj.add("<p>TO-LOCAL: y</p>")
        L.poll(self.cfg, self.dj)
        opened = []
        self.assertEqual(L.start_missing(self.cfg, launcher=lambda n, c: opened.append(n)), "dj_main")
        self.assertIsNone(L.start_missing(self.cfg, launcher=lambda n, c: opened.append(n)))   # cooldown
        self.live("dj_main", "s1")
        self.assertIsNone(L.start_missing(self.cfg, now=L.time.time() + 3600,
                                          launcher=lambda n, c: opened.append(n)))          # live: no window
        self.assertEqual(opened, ["dj_main"])

    def test_start_missing_off_by_default(self):
        L.poll(self.cfg, self.dj)
        self.dj.add("<p>TO-LOCAL: x</p>")
        L.poll(self.cfg, self.dj)
        self.assertIsNone(L.start_missing(self.cfg, launcher=lambda n, c: self.fail("opened")))

    def test_install_writes_plist_and_bin(self):
        with mock.patch.object(L, "plist_path", lambda label=L.LABEL: Path(self.tmp.name) / f"{label}.plist"):
            p = L.install(label="ai.devjock.local-listener.unittest", load=False)
            xml = p.read_text()
            self.assertIn("<string>daemon</string>", xml)
            self.assertIn(str(L.home() / "bin" / "listener.py"), xml)
            self.assertTrue((L.home() / "bin" / "authorize_devjock_api.py").exists())
            with mock.patch.object(L.subprocess, "run"):
                self.assertTrue(L.uninstall("ai.devjock.local-listener.unittest"))
            self.assertFalse(p.exists())
            self.assertTrue((L.home() / "config.json").exists())

    def test_setup_cli(self):
        os.remove(L.home() / "config.json")
        with redirect_stdout(io.StringIO()):
            L.main(["setup", "--task", "48-42505", "--default-session", "dj_x", "--session", "@iris=dj_iris",
                    "--handle", "@me"])
        c = L.load_config()
        self.assertEqual((c["handoff_task"], c["workspace_id"], c["sessions"], c["my_handles"]),
                         ("48-42505", 48, {"iris": "dj_iris"}, ["me"]))
        with self.assertRaises(SystemExit):
            L.main(["setup", "--task", "51-150; rm"])


if __name__ == "__main__":
    unittest.main()


class TestReviewFixes(Base):
    """Sam's review of PR 18: sender allowlist, shared tasks, Windows hooks, malformed authors."""

    def seed(self):
        L.poll(self.cfg, self.dj)                  # first pass only seeds

    def test_unknown_sender_is_ignored(self):
        self.seed()
        k = self.dj.add("<p>TO-LOCAL: rm -rf something</p>", author={"userid": 666, "user": "Stranger"})
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "ignored")

    def test_empty_allowlist_accepts_nobody(self):
        self.cfg["allowed_senders"] = []
        self.seed()
        k = self.dj.add("<p>TO-LOCAL: hi</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "ignored")

    def test_allowed_sender_is_received(self):
        self.seed()
        k = self.dj.add("<p>TO-LOCAL: hi</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "received")

    def test_malformed_author_does_not_break_the_pass(self):
        self.seed()
        bad = self.dj.add("<p>TO-LOCAL: a</p>", author="just a string")
        good = self.dj.add("<p>TO-LOCAL: b</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[bad]["state"], "ignored")
        self.assertEqual(self.items()[good]["state"], "received")

    def test_shared_task_needs_my_handle(self):
        self.cfg["shared_task"] = True
        self.assertIsNone(L.route(self.cfg, None))
        self.assertEqual(L.route(self.cfg, "rohi"), "dj_main")
        self.assertEqual(L.route(self.cfg, "foodie"), "dj_food")
        self.assertIsNone(L.route(self.cfg, "someone-else"))

    def test_private_task_default_still_routes(self):
        self.assertEqual(L.route(self.cfg, None), "dj_main")

    def test_hooks_exit_zero_without_fcntl(self):
        with mock.patch.object(L, "fcntl", None):
            with self.assertRaises(SystemExit) as e:
                L.main(["hook-wait"])
            self.assertEqual(e.exception.code, 0)
            L.main(["hook-prompt"])            # returns, no exception

    def test_hook_wait_swallows_errors(self):
        with mock.patch.object(L, "hook_wait", side_effect=RuntimeError("boom")):
            with self.assertRaises(SystemExit) as e:
                L.main(["hook-wait"])
            self.assertEqual(e.exception.code, 0)

    def test_hooks_as_subprocess_without_config(self):
        import subprocess
        script = Path(L.__file__)
        empty = Path(self.tmp.name) / "empty-home"
        env = dict(os.environ, DEVJOCK_LISTENER_HOME=str(empty))
        for cmd in ("hook-wait", "hook-prompt"):
            r = subprocess.run([sys.executable, str(script), cmd], input='{"session_id": "x"}', text=True,
                               capture_output=True, env=env, timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stderr, "")
        self.assertFalse(empty.exists())

    def test_setup_flags(self):
        a = mock.Mock(task=None, default_session=None, session=None, handle=None, poll=None, start_missing=None,
                      api_key_keychain_service=None, also_task=None, allow_sender=[42], shared=True)
        with mock.patch.object(L, "my_user_id", side_effect=AssertionError("not needed: allowlist set")):
            cfg = L.setup(a)
        self.assertEqual(cfg["allowed_senders"], [7, 42])
        self.assertTrue(cfg["shared_task"])

    def test_setup_adds_me_when_allowlist_empty(self):
        self.cfg["allowed_senders"] = []
        L.save_json(L.home() / "config.json", self.cfg)
        a = mock.Mock(task=None, default_session=None, session=None, handle=None, poll=None, start_missing=None,
                      api_key_keychain_service=None, also_task=None, allow_sender=None, shared=None)
        with mock.patch.object(L, "my_user_id", return_value=2359):
            cfg = L.setup(a)
        self.assertEqual(cfg["allowed_senders"], [2359])
        self.assertEqual(L.load_config()["allowed_senders"], [2359])

    def test_allowlist_must_be_a_list(self):
        self.assertFalse(L.sender_allowed({"allowed_senders": "78"}, 7))
        self.assertFalse(L.sender_allowed({"allowed_senders": [7]}, None))
        self.assertTrue(L.sender_allowed({"allowed_senders": ["7"]}, 7))

    def test_non_dict_blog_item_is_skipped(self):
        self.seed()
        good = self.dj.add("<p>TO-LOCAL: b</p>")
        self.dj.blogs.insert(0, "garbage")
        self.dj.blogs.insert(0, None)
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[good]["state"], "received")

    def test_my_user_id_reads_ensure_context(self):
        # shape returned by the live API (checked 2026-12-13): {"context": {"user_id": 2359, ...}}
        for reply, want in (({"context": {"user_id": 2359, "user_name": "x"}}, 2359), ({"user_id": "12"}, 12),
                            ({"context": {}}, None), ("not json", None)):
            with mock.patch.object(L.DevJock, "call", return_value=reply):
                self.assertEqual(L.my_user_id(self.cfg), want)
        with mock.patch.object(L.DevJock, "call", side_effect=L.DevJockError("down")):
            self.assertIsNone(L.my_user_id(self.cfg))


class TestFollowups(Base):
    """CodeRabbit on PR 18 and Sam's findings 4, 5, 8."""

    def test_watermark_is_passed_and_advanced(self):
        L.poll(self.cfg, self.dj)
        self.assertIsNone(self.dj.since)
        first = L.read_state()["last_ok_poll"]
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.dj.since, first)

    def test_failed_poll_keeps_watermark(self):
        L.poll(self.cfg, self.dj)
        mark = L.read_state()["last_ok_poll"]
        self.dj.handoff_blogs = mock.Mock(side_effect=L.DevJockError("down"))
        with self.assertRaises(L.DevJockError):
            L.poll(self.cfg, self.dj)
        self.assertEqual(L.read_state()["last_ok_poll"], mark)

    def test_real_handoff_blogs_paginates_from_watermark(self):
        pages = {1: {"items": [{"blog_id": 1}], "has_more": True}, 2: {"items": [{"blog_id": 2}], "has_more": False}}
        dj = L.DevJock.__new__(L.DevJock)
        calls = []
        dj.call = lambda tool, args: calls.append(args) or pages[args["page"]]
        since = L.time.time() - 10 * 86400
        got = dj.handoff_blogs("48-1", since=since)
        self.assertEqual([b["blog_id"] for b in got], [1, 2])
        self.assertEqual(calls[0]["date_from"], L.time.strftime("%Y-%m-%d", L.time.localtime(since - 86400)))

    def test_wait_hook_does_not_touch_network(self):
        self.live("dj_main", "s9")
        L.poll(self.cfg, self.dj)
        k = self.dj.add("<p>TO-LOCAL: wake</p>")
        L.poll(self.cfg, self.dj)
        net = mock.Mock(side_effect=AssertionError("a hook must not touch the network"))
        with mock.patch.object(L, "DevJock", net), mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = L._wait_loop(self.cfg, "s9", L.time.time, lambda s: None, 5)
        self.assertEqual(code, 2)
        self.assertIn("wake", err.getvalue())
        self.assertEqual(self.items()[k]["state"], "delivered")

    def test_reoffer_stops_after_window(self):
        self.live("dj_main", "s1")
        L.poll(self.cfg, self.dj)
        k = self.dj.add("<p>TO-LOCAL: old</p>")
        L.poll(self.cfg, self.dj)
        L.claim("dj_main", "s1", now=L.time.time() - (L.REOFFER_HOURS + 1) * 3600)
        with redirect_stdout(io.StringIO()):
            self.assertIsNone(L.hook_prompt({"session_id": "s1"}))


class TestExtraTasks(Base):
    """A second hand-off task with its own default session (retires the separate local notifier session)."""

    def setUp(self):
        super().setUp()
        self.cfg["extra_tasks"] = {"51-150": "dj_iris"}
        L.save_json(L.home() / "config.json", self.cfg)

    def add_on(self, task, content):
        k = self.dj.add(content)
        self.dj.blogs[0]["task"] = task
        return k

    def test_extra_task_routes_to_its_own_default_and_answers_there(self):
        old = self.add_on("51-150", "<p>TO-LOCAL: backlog</p>")
        L.poll(self.cfg, self.dj)                               # seeds both tasks
        self.assertEqual(self.items()[old]["state"], "seeded")
        k1 = self.add_on("51-150", "<p>TO-LOCAL: for iris</p>")
        k2 = self.dj.add("<p>TO-LOCAL: for main</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[k1]["target"], "dj_iris")
        self.assertEqual(self.items()[k2]["target"], "dj_main")
        self.assertIn("dj_iris", L.targets(self.cfg))
        self.live("dj_iris", "s7")
        L.claim("dj_iris", "s7")
        L.flush(self.cfg, self.dj)
        self.assertEqual(self.dj.post_tasks, ["51-150"])         # the ack goes on the task the hand-off came from

    def test_task_added_later_is_seeded_not_replayed(self):
        self.cfg["extra_tasks"] = {}
        L.poll(self.cfg, self.dj)
        self.cfg["extra_tasks"] = {"51-150": "dj_iris"}
        old = self.add_on("51-150", "<p>TO-LOCAL: old</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[old]["state"], "seeded")
        new = self.add_on("51-150", "<p>TO-LOCAL: new</p>")
        L.poll(self.cfg, self.dj)
        self.assertEqual(self.items()[new]["state"], "received")


class TestFyi(Base):
    """An FYI hand-off is told once and answered with nothing, so a relay of it cannot echo back (2026-12-14)."""

    def test_fyi_posts_nothing_and_has_no_done(self):
        self.live("dj_main", "s1")
        L.poll(self.cfg, self.dj)
        k = self.dj.add("<p>TO-LOCAL: FYI: Nate sent a brief</p>")
        L.poll(self.cfg, self.dj)
        self.assertTrue(self.items()[k]["fyi"])
        self.assertEqual(self.items()[k]["text"], "Nate sent a brief")
        got = L.claim("dj_main", "s1")
        msg = L.wake_message(got)
        self.assertIn("Nate sent a brief", msg)
        self.assertIn("no reply is wanted", msg)
        self.assertNotIn("--result", msg)
        self.assertNotIn("Got it", msg)
        self.assertEqual(self.items()[k]["state"], "done")
        L.flush(self.cfg, self.dj, now=L.time.time() + 3600)
        self.assertEqual(self.dj.posts, [])                    # no ack, no result, no notice

    def test_undelivered_fyi_posts_no_notice(self):
        L.poll(self.cfg, self.dj)
        self.dj.add("<p>TO-LOCAL: FYI: x</p>")
        L.poll(self.cfg, self.dj)
        L.flush(self.cfg, self.dj, now=L.time.time() + 3600)
        self.assertEqual(self.dj.posts, [])
