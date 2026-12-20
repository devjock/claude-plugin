"""Unit tests for the local partner listener (48-42464). Run: python3 -m unittest discover skills/notifier-setup/tests

No network: DevJock is a fake transport; the session registry is a temp folder."""
import io
import contextlib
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
        self.flags, self.replies, self.cleared = [], [], []
        self.next_id = 900

    def add(self, content, author=None):
        self.next_id += 1
        self.blogs.insert(0, {"blog_id": self.next_id, "content": content, "created_on": "2026-12-12 10:00:00",
                              "created_by": {"userid": 7, "user": "Cloud Head"} if author is None else author})
        return f"blog:{self.next_id}"

    def handoff_blogs(self, task, since=None):
        self.since = since
        return [x for x in self.blogs if not isinstance(x, dict) or x.get("task", "48-1") == task]

    def flagged_chats(self, user_id):
        return list(self.flags)

    def reply_chat(self, chat_id, workspace_id, text, timeout=600):
        if self.fail:
            raise L.DevJockError("down")
        self.replies.append((str(chat_id), text))
        self.flags = [f for f in self.flags if str(f["id"]) != str(chat_id)]     # posting as the user clears it

    def clear_flag(self, chat_id, flagged_on=None):
        if flagged_on and any(str(f["id"]) == str(chat_id) and f["action_required_on"] != flagged_on for f in self.flags):
            return
        self.cleared.append(str(chat_id))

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
                                                "CLAUDE_SESSIONS_DIR": str(self.reg),
                                                "CLAUDE_PROJECTS_DIR": str(t / "projects")})
        self.env.start()
        self.cfg = dict(L.DEFAULTS, handoff_task="48-1", default_session="dj_main",
                        sessions={"foodie": "dj_food"}, my_handles=["rohi"],
                        allowed_senders=[7], claims_dir=str(t / "claims"), host="macbook")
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
                      api_key_keychain_service=None, also_task=None, flag_default_session=None, blog_handoffs=None, allow_sender=[42], shared=True)
        with mock.patch.object(L, "my_user_id", return_value=7):
            cfg = L.setup(a)
        self.assertEqual(cfg["allowed_senders"], [7, 42])
        self.assertTrue(cfg["shared_task"])

    def test_setup_adds_me_when_allowlist_empty(self):
        self.cfg["allowed_senders"] = []
        L.save_json(L.home() / "config.json", self.cfg)
        a = mock.Mock(task=None, default_session=None, session=None, handle=None, poll=None, start_missing=None,
                      api_key_keychain_service=None, also_task=None, flag_default_session=None, blog_handoffs=None, allow_sender=None, shared=None)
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
        self.assertIn("nothing is posted back", msg)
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


class TestFlagHandoffs(Base):
    """The standard hand-off: a chat flagged action_required (Rohi, 2026-12-14). No hand-off blog posts."""

    def flag(self, cid, task, msg, on="2026-12-14 18:00:00"):
        self.dj.flags.append({"id": cid, "chat_name": f"chat {cid}", "action_required": 7, "action_required_on": on,
                              "workspace_id": 48, "task_context": {"task_id": task, "workspace_id": 48},
                              "last_agent_message": {"message": msg, "truncated": "False"}})
        return f"chat:{cid}@{on.replace(' ', 'T')}"

    def setUp(self):
        super().setUp()
        self.cfg["extra_tasks"] = {"51-150": "dj_iris"}

    def test_flag_delivered_answered_in_chat_and_no_blog(self):
        k = self.flag(500, "48-1", "Please run the report and tell me the total.")
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["target"], "dj_main")
        self.live("dj_main", "s1")
        got = L.claim("dj_main", "s1")
        msg = L.wake_message(got)
        self.assertIn("run the report", msg)
        self.assertIn("https://www.devjock.ai/chat/500", msg)
        self.assertIn(f"done {k}", msg)
        self.assertNotIn(" ", k)                               # the key is typed in a shell command
        L.flush(self.cfg, self.dj, now=L.time.time() + 3600)
        self.assertEqual(self.dj.posts, [])                    # no ack, no notice, nothing on any task
        L.done(k, "The total is 42.", self.cfg, self.dj)
        self.assertEqual(self.dj.replies, [("500", "Answer from the local Claude Code session dj_main: The total is 42.")])
        self.assertEqual(self.items()[k]["state"], "done")
        self.assertEqual(self.dj.posts, [])
        L.poll_flags(self.cfg, self.dj)                        # the flag is gone: nothing new
        self.assertEqual(len(self.items()), 1)

    def test_routing_by_task_and_default(self):
        k1 = self.flag(501, "51-150", "for iris")
        k2 = self.flag(502, "99-9", "no session for this task")
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k1]["target"], "dj_iris")
        self.assertEqual(self.items()[k2]["state"], "ignored")
        self.cfg["flag_default_session"] = "dj_iris"
        k3 = self.flag(503, "99-9", "now the EA is told")
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k3]["target"], "dj_iris")

    def test_reflag_is_a_new_handoff_and_cleared_flag_is_withdrawn(self):
        k1 = self.flag(504, "48-1", "first")
        L.poll_flags(self.cfg, self.dj)
        self.dj.flags = []                                     # the user answered in DevJock before delivery
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k1]["state"], "dismissed")
        self.assertEqual(L.claim("dj_main", "s1"), [])
        k2 = self.flag(504, "48-1", "second", on="2026-12-14 19:00:00")
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k2]["state"], "received")

    def test_failed_answer_is_retried_not_lost(self):
        k = self.flag(505, "48-1", "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        self.dj.fail = True
        L.done(k, "answer", self.cfg, self.dj)
        self.assertNotEqual(self.items()[k]["state"], "done")
        self.dj.fail = False
        L.flush(self.cfg, self.dj, now=L.time.time() + 600)
        self.assertEqual(len(self.dj.replies), 1)
        self.assertEqual(self.items()[k]["state"], "done")

    def test_dismiss_keeps_the_flag_unless_asked(self):
        k = self.flag(506, "48-1", "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        self.assertEqual(self.dj.cleared, [])                  # 48-42579: the person still needs to see it
        self.assertEqual(self.items()[k]["state"], "dismissed")
        k2 = self.flag(507, "48-1", "ask", on="2026-12-14 18:05:00")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k2, close_flag=True)
        self.assertEqual(self.dj.cleared, ["507"])

    def test_blog_path_is_off_by_default(self):
        self.assertFalse(L.DEFAULTS["blog_handoffs"])
        self.assertTrue(L.DEFAULTS["flag_handoffs"])
        calls = []
        dj = mock.Mock(flagged_chats=lambda u: [], handoff_blogs=lambda *a, **k: calls.append(a) or [])
        L.daemon(dict(self.cfg), dj, once=True)
        self.assertEqual(calls, [])

    def test_tell_is_local_and_posts_nothing(self):
        k = L.tell("dj_main", "Nate sent a brief")
        self.live("dj_main", "s1")
        msg = L.wake_message(L.claim("dj_main", "s1"))
        self.assertIn("Nate sent a brief", msg)
        self.assertNotIn("--result", msg)
        self.assertEqual(self.items()[k]["state"], "done")
        L.flush(self.cfg, self.dj, now=L.time.time() + 3600)
        self.assertEqual(self.dj.posts + self.dj.replies, [])


class TestPartnerRouting(Base):
    """Rohi, 2026-12-15: cloud agents must reach THEIR local partner, and a session with no registry entry must wake."""

    def flag(self, cid, task):
        self.dj.flags.append({"id": cid, "chat_name": "c", "action_required": 7, "action_required_on": "2026-12-15 08:00:00",
                              "workspace_id": 48, "task_context": {"task_id": task},
                              "last_agent_message": {"message": "ask", "truncated": "False"}})
        return f"chat:{cid}@2026-12-15T08:00:00"

    def test_task_of(self):
        self.assertEqual(L.task_of("dj_48-41000_baq.barbie/local"), "48-41000")
        self.assertEqual(L.task_of("devjock_51-150_notifications-iris"), "51-150")
        self.assertIsNone(L.task_of("my session 2026-12-15"))

    def test_goes_to_partner_when_running_else_to_the_ea(self):
        self.cfg["flag_default_session"] = "dj_iris"
        L.register("dj_48-41000_baq.barbie/local", "s-b", os.getpid())
        L.register("dj_48-7_gone/local", "s-g", 999999)
        k1, k2 = self.flag(1, "48-41000"), self.flag(2, "48-7")
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k1]["target"], "dj_48-41000_baq.barbie/local")
        self.assertEqual(self.items()[k2]["target"], "dj_iris")

    def test_session_without_registry_entry_is_named_from_transcript_and_woken(self):
        d = Path(self.tmp.name) / "projects" / "p"
        d.mkdir(parents=True)
        (d / "s-x.jsonl").write_text('{"type":"user"}\n{"type":"agent-name","agentName":"dj_48-9_x/local","sessionId":"s-x"}\n')
        L.register("dj_48-9_x/local", "s-x", os.getpid())
        k = self.flag(3, "48-9")
        L.poll_flags(self.cfg, self.dj)
        with mock.patch("sys.stderr", new=io.StringIO()) as err, mock.patch.object(L, "claude_pid", lambda: os.getpid()):
            self.assertEqual(L._wait_loop(self.cfg, "s-x", L.time.time, lambda s: None, 5), 2)
        self.assertIn(k, err.getvalue())

    def test_unnamed_or_taskless_session_is_not_a_target(self):
        self.assertFalse(L.is_target(self.cfg, None))
        self.assertFalse(L.is_target(self.cfg, "scratch"))

    def test_waits_for_the_ask_that_follows_the_flag(self):
        k = self.flag(9, "48-1")
        at = L._epoch("2026-12-15 08:00:00")
        lm = self.dj.flags[-1]["last_agent_message"]
        lm.update(created_on="2026-12-15 07:50:00", message="previous message")
        L.poll_flags(self.cfg, self.dj, now=at + 6)
        self.assertNotIn(k, self.items())                       # the turn is still running
        lm.update(created_on="2026-12-15 08:00:20", message="the real ask")
        L.poll_flags(self.cfg, self.dj, now=at + 36)
        self.assertEqual(self.items()[k]["text"], "the real ask")

    def test_ask_wait_is_bounded(self):
        k = self.flag(10, "48-1")
        self.dj.flags[-1]["last_agent_message"]["created_on"] = "2026-12-15 07:50:00"
        L.poll_flags(self.cfg, self.dj, now=L._epoch("2026-12-15 08:00:00") + L.ASK_WAIT + 1)
        self.assertEqual(self.items()[k]["state"], "received")


class TestReviewFixes20(Base):
    """CodeRabbit on PR 20."""

    def flag(self, cid, on):
        self.dj.flags.append({"id": cid, "chat_name": "c", "action_required": 7, "action_required_on": on,
                              "workspace_id": 48, "task_context": {"task_id": "48-1"},
                              "last_agent_message": {"message": "ask", "truncated": "False", "created_on": on}})
        return f"chat:{cid}@{on.replace(' ', 'T')}"

    def test_recipient_is_me_not_first_allowed_sender(self):
        self.cfg["me"] = 9
        seen = []
        self.dj.flagged_chats = lambda u: seen.append(u) or []
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(seen, [9])

    def test_dismiss_leaves_a_newer_flag(self):
        k = self.flag(700, "2026-12-15 08:00:00")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        self.dj.flags[0]["action_required_on"] = "2026-12-15 09:00:00"      # flagged again since
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        self.assertEqual(self.dj.cleared, [])

    def test_dismissed_answer_is_never_posted(self):
        k = self.flag(701, "2026-12-15 08:00:00")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with L.locked_state() as st:
            st["items"][k].update(result="x", state="dismissed")
        L.flush(self.cfg, self.dj, now=L.time.time() + 600)
        self.assertEqual(self.dj.replies, [])

    def test_tell_keys_are_unique(self):
        self.assertNotEqual(L.tell("dj_main", "a"), L.tell("dj_main", "b"))


class MultiBase(Base):
    """48-42257: two computers. This one is the MacBook (fallback Iris); the other's claim file is written by hand."""

    def setUp(self):
        super().setUp()
        self.cfg["flag_default_session"] = "dj_iris"
        self.now = L.time.time()

    def flag(self, cid, task, on=None, msg="ask"):
        on = on or L.time.strftime("%Y-%m-%d %H:%M:%S", L.time.localtime(self.now - 3600))
        self.dj.flags.append({"id": cid, "chat_name": "c", "action_required": 7, "action_required_on": on,
                              "workspace_id": 48, "task_context": {"task_id": task},
                              "last_agent_message": {"message": msg, "truncated": "False", "created_on": on}})
        return f"chat:{cid}@{on.replace(' ', 'T')}"

    def peer(self, tasks, at=None, host="mini", user=7, probes=(), name=None):
        d = Path(self.cfg["claims_dir"])
        d.mkdir(parents=True, exist_ok=True)
        (d / (name or f"{host}.json")).write_text(json.dumps({
            "kind": "devjock-local-listener-claims", "v": 1, "host": host, "user": user, "probes": list(probes),
            "at": int(at or self.now), "stale_after_s": 1800, "tasks": tasks}))


class TestNoDuplicatesAcrossComputers(MultiBase):
    def test_fallback_skips_a_task_another_computer_owns(self):
        self.peer({"48-41000": self.now - 100})
        k1, k2 = self.flag(1, "48-41000"), self.flag(2, "48-7")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k1]["state"], "ignored")
        self.assertIn("mini", self.items()[k1]["why"])
        self.assertEqual(self.items()[k2]["target"], "dj_iris")
        self.assertEqual(L.claim("dj_iris", "s1")[0][0], k2)            # Iris gets only the unowned one

    def test_stale_foreign_or_conflict_claims_do_not_count(self):
        self.peer({"48-41000": 1}, at=self.now - 3 * 3600)               # the mini went away hours ago
        self.peer({"48-41001": 1}, host="stranger", user=99)              # not this user's computer
        self.peer({"48-41002": 1}, name="mini.sync-conflict-20261218-1.json")
        ks = [self.flag(10 + i, t) for i, t in enumerate(("48-41000", "48-41001", "48-41002"))]
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual([self.items()[k]["target"] for k in ks], ["dj_iris"] * 3)

    def test_newest_session_wins_when_both_computers_run_one(self):
        L.register("dj_48-5_a/local", "s-a", os.getpid())
        mine = L.read_state()["sessions_seen"]["dj_48-5_a/local"]["at"]
        self.peer({"48-5": mine + 60})
        k = self.flag(20, "48-5")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["state"], "ignored")
        self.peer({"48-5": mine - 60})
        k2 = self.flag(21, "48-5")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k2]["target"], "dj_48-5_a/local")

    def test_undelivered_item_is_released_when_its_session_closed(self):
        """2026-12-19, c31698: offered to a session here that closed at once; the mini then delivered it."""
        self.cfg["flag_default_session"] = None
        self.live("dj_48-5_a/local", "s-a")
        L.register("dj_48-5_a/local", "s-a", os.getpid(), self.cfg)
        k = self.flag(22, "48-5")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["state"], "received")
        with L.locked_state() as st:
            st["sessions_seen"].clear()                                      # it closed before taking the item
        self.peer({"48-5": self.now})
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["state"], "ignored")
        self.assertEqual(L.claim("dj_48-5_a/local", "s-b"), [])              # never a second delivery
        (Path(self.cfg["claims_dir"]) / "mini.json").unlink()                # nothing is lost: it comes back
        L.register("dj_48-5_a/local", "s-b", os.getpid(), self.cfg)
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(L.claim("dj_48-5_a/local", "s-b")[0][0], k)

    def test_undelivered_item_moves_to_the_fallback_when_its_session_closed(self):
        self.live("dj_48-5_a/local", "s-a")
        L.register("dj_48-5_a/local", "s-a", os.getpid(), self.cfg)
        k = self.flag(23, "48-5")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["target"], "dj_48-5_a/local")
        with L.locked_state() as st:
            st["sessions_seen"].clear()
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(L.claim("dj_iris", "s-i")[0][0], k)
        self.assertEqual(L.claim("dj_48-5_a/local", "s-b"), [])

    def test_new_flag_waits_for_the_other_computer_before_the_fallback(self):
        self.peer({"48-1000": 1})
        on = L.time.strftime("%Y-%m-%d %H:%M:%S", L.time.localtime(self.now - 10))
        self.dj.flags.append({"id": 30, "chat_name": "c", "action_required": 7, "action_required_on": on,
                              "task_context": {"task_id": "48-7"},
                              "last_agent_message": {"message": "x", "created_on": on}})
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items(), {})                                  # within the grace: not yet
        L.poll_flags(self.cfg, self.dj, now=self.now + 120)
        self.assertEqual(list(self.items().values())[0]["target"], "dj_iris")

    def test_alone_there_is_no_grace(self):
        on = L.time.strftime("%Y-%m-%d %H:%M:%S", L.time.localtime(self.now - 10))
        self.dj.flags.append({"id": 31, "chat_name": "c", "action_required": 7, "action_required_on": on,
                              "task_context": {"task_id": "48-7"},
                              "last_agent_message": {"message": "x", "created_on": on}})
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(list(self.items().values())[0]["target"], "dj_iris")

    def test_owner_going_away_hands_the_flag_to_the_fallback(self):
        self.peer({"48-41000": 1})
        k = self.flag(40, "48-41000")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["state"], "ignored")
        self.peer({})                                                       # its session ended there
        L.poll_flags(self.cfg, self.dj, now=self.now + 30)
        self.assertEqual(self.items()[k]["target"], "dj_iris")
        self.assertEqual(self.items()[k]["state"], "received")


class TestClaimFile(MultiBase):
    def path(self):
        return Path(self.cfg["claims_dir"]) / "macbook.json"

    def test_written_on_change_only_and_never_while_idle(self):
        self.assertIsNone(L.publish_claims(self.cfg, now=self.now))        # no live sessions: nothing written
        self.assertFalse(self.path().exists())
        L.register("dj_48-5_a/local", "s-a", os.getpid())
        L.register("dj_48-6_gone/local", "s-g", 999999)
        b = L.publish_claims(self.cfg, now=self.now)
        self.assertEqual(sorted(json.loads(self.path().read_text())["tasks"]), ["48-5"])
        self.assertEqual(b["host"], "macbook")
        self.assertIsNone(L.publish_claims(self.cfg, now=self.now + 60))   # unchanged: no write
        self.assertIsNotNone(L.publish_claims(self.cfg, now=self.now + 601))   # re-stamped after 10 min

    def test_daemon_pass_writes_nothing_to_devjock(self):
        calls = []
        dj = L.DevJock(self.cfg, transport=lambda tool, args: calls.append(tool) or {"items": []})
        L.register("dj_48-5_a/local", "s-a", os.getpid())
        for i in range(3):
            L.daemon(self.cfg, dj, once=True)
        self.assertEqual(set(calls), {"list_agent_sessions"})              # only the read of flagged chats
        self.assertTrue(self.path().exists())

    def test_my_own_file_is_not_a_peer(self):
        L.register("dj_48-5_a/local", "s-a", os.getpid())
        L.publish_claims(self.cfg, now=self.now)
        self.assertEqual(L.read_peers(self.cfg, now=self.now), {})


class TestReofferIgnored(MultiBase):
    """Problem 3: a flag ignored because no session had registered is offered once one does."""

    def setUp(self):
        super().setUp()
        self.cfg["flag_default_session"] = None                             # the mini's config

    def test_session_registering_gets_the_still_flagged_chat(self):
        k = self.flag(50, "48-9")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.assertEqual(self.items()[k]["state"], "ignored")
        self.live("dj_48-9_x/local", "s-x")
        L.register("dj_48-9_x/local", "s-x", os.getpid(), self.cfg)       # what the session's hook does
        self.assertEqual(self.items()[k]["state"], "received")
        self.assertEqual([g[0] for g in L.claim("dj_48-9_x/local", "s-x")], [k])

    def test_daemon_pass_reoffers_too(self):
        k = self.flag(51, "48-9")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        L.register("dj_48-9_x/local", "s-x", os.getpid())                 # no cfg: the hook path skipped
        L.poll_flags(self.cfg, self.dj, now=self.now + 30)
        self.assertEqual(self.items()[k]["target"], "dj_48-9_x/local")

    def test_cleared_flag_is_not_reoffered(self):
        k = self.flag(52, "48-9")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        self.dj.flags = []                                                  # answered in DevJock meanwhile
        L.poll_flags(self.cfg, self.dj, now=self.now + 30)
        L.register("dj_48-9_x/local", "s-x", os.getpid(), self.cfg)
        self.assertEqual(self.items()[k]["state"], "ignored")

    def test_other_session_does_not_take_it(self):
        k = self.flag(53, "48-9")
        L.poll_flags(self.cfg, self.dj, now=self.now)
        L.register("dj_48-10_y/local", "s-y", os.getpid(), self.cfg)
        self.assertEqual(self.items()[k]["state"], "ignored")


class ProbeDJ(FakeDJ):
    def __init__(self):
        super().__init__()
        self.meta, self.set_calls = {}, []

    def head_chat(self, task, user_id=None):
        return 41773

    def chat_meta(self, chat_id):
        f = next((f for f in self.flags if str(f["id"]) == str(chat_id)), None)
        return dict(self.meta, action_required=f["action_required"] if f else None,
                    action_required_on=f["action_required_on"] if f else None)

    def set_flag(self, chat_id, user_id):
        on = L.time.strftime("%Y-%m-%d %H:%M:%S")
        self.set_calls.append(chat_id)
        self.flags.append({"id": int(chat_id), "chat_name": "head", "action_required": user_id,
                           "action_required_on": on, "task_context": {"task_id": "48-9"},
                           "last_agent_message": {"message": "an old answer", "created_on": "2026-12-01 10:00:00"}})

    def clear_flag(self, chat_id, flagged_on=None):
        super().clear_flag(chat_id, flagged_on)
        self.flags = [f for f in self.flags if str(f["id"]) != str(chat_id)]


class CheckBase(MultiBase):
    def setUp(self):
        super().setUp()
        self.dj = ProbeDJ()
        self.name = "dj_48-9_x/local"
        self.live(self.name, "s-x")
        L.register(self.name, "s-x", os.getpid(), self.cfg)
        with L.locked_state() as st:
            st["daemon_seen"] = L.time.time()

    def tick(self, _s):                                     # one daemon pass, then this session's waiter
        L.poll_flags(self.cfg, self.dj)
        L.claim(self.name, "s-x")


class TestCheck(CheckBase):
    """Item 2, on demand only (Rohi, 2026-12-18): is the listener up, and does this session get its head's messages."""

    def test_local_only_touches_nothing(self):
        r = L.check(self.cfg, self.name, probe=False, dj=self.dj)
        self.assertTrue(r["ok"] and r["daemon_running"] and r["routes_here"])
        self.assertEqual(self.dj.set_calls, [])

    def test_daemon_down_is_reported(self):
        with L.locked_state() as st:
            st["daemon_seen"] = L.time.time() - 3600
        r = L.check(self.cfg, self.name, dj=self.dj)
        self.assertFalse(r["ok"])
        self.assertFalse(r["daemon_running"])
        self.assertEqual(self.dj.set_calls, [])

    def test_round_trip_cleans_up_and_never_wakes_the_model(self):
        r = L.check(self.cfg, self.name, dj=self.dj, wait=20, sleep=self.tick)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["daemon_picked_up"] and r["session_received"])
        self.assertEqual(r["routed_to"], self.name)
        self.assertEqual(self.dj.flags, [])                                 # the flag is cleared again
        self.assertEqual(self.dj.cleared, ["41773"])
        self.assertEqual(self.dj.replies + self.dj.posts, [])               # nothing posted in the chat
        self.assertEqual(L.live_probes(L.read_state(), L.time.time()),
                         [f"41773@{L.read_state()['probes']['41773']['on']}"])   # only that one flag stays marked
        self.assertEqual(L.claim(self.name, "s-x"), [])
        L.flush(self.cfg, self.dj, now=L.time.time() + 3600)
        self.assertEqual(self.dj.replies, [])
        self.assertNotIn("41773", json.loads((Path(self.cfg["claims_dir"]) / "macbook.json").read_text())["probes"])

    def test_failed_read_never_clears_a_flag_it_cannot_confirm(self):
        real, n = self.dj.chat_meta, []

        def meta(chat):                                                      # the read right after set_flag fails
            n.append(1)
            if len(n) == 2:
                raise OSError("down")
            return real(chat)
        self.dj.chat_meta = meta
        with contextlib.suppress(OSError):
            L.check(self.cfg, self.name, dj=self.dj, wait=4, sleep=self.tick)
        self.assertEqual(self.dj.cleared, [])

    def test_no_waiter_is_reported_and_flag_still_cleared(self):
        r = L.check(self.cfg, self.name, dj=self.dj, wait=6, sleep=lambda s: L.poll_flags(self.cfg, self.dj))
        self.assertFalse(r["ok"])
        self.assertTrue(r["daemon_picked_up"])
        self.assertIn("waiter", r["why"])
        self.assertEqual(self.dj.flags, [])
        self.assertTrue(all(it["state"] != "received" for it in self.items().values()))

    def test_already_flagged_or_busy_chat_is_not_probed(self):
        self.dj.flags.append({"id": 41773, "action_required": 7, "action_required_on": "2026-12-18 09:00:00"})
        r = L.check(self.cfg, self.name, dj=self.dj)
        self.assertIn("already flagged", r["why"])
        self.dj.flags = []
        self.dj.meta = {"running_turn": 123}
        r = L.check(self.cfg, self.name, dj=self.dj)
        self.assertIn("middle of a turn", r["why"])
        self.assertEqual(self.dj.set_calls, [])

    def test_the_other_computer_skips_the_probe(self):
        self.peer({"48-9": 1}, probes=["41773"])                           # the mini is setting a probe on 41773
        self.cfg["flag_default_session"] = "dj_iris"
        self.dj.set_flag(41773, 7)
        L.poll_flags(self.cfg, self.dj, now=L.time.time() + L.ASK_WAIT + 60)   # even after the ask wait
        self.assertEqual([it for it in self.items().values() if it.get("chat_id") == "41773"], [])

    def test_session_not_routed_here_is_reported(self):
        r = L.check(self.cfg, "scratch", dj=self.dj)
        self.assertFalse(r["routes_here"])
        self.assertEqual(self.dj.set_calls, [])


class TestProbeSafety(CheckBase):
    """Lindy's mini test of PR 22: a probe reached a model through 1.10.0 hooks, and a delivery was not seen."""

    def old_claim(self, name, sid):
        """The 1.10.0 claim(): takes `received` items for the session; a flag item becomes `acked`."""
        got = []
        with L.locked_state() as st:
            for k, it in st["items"].items():
                if it.get("state") == "received" and it.get("target") == name:
                    it.update(state="acked", delivered_to=sid)
                    got.append(k)
        return got

    def test_old_hooks_are_refused_before_any_flag(self):
        with L.locked_state() as st:                                        # 1.10.0 register(): no "hooks"
            st["sessions_seen"][self.name] = {"sid": "s-x", "pid": os.getpid(), "at": L.time.time()}
        r = L.check(self.cfg, self.name, dj=self.dj)
        self.assertFalse(r["ok"])
        self.assertIn("older than 1.11.0", r["why"])
        self.assertEqual(self.dj.set_calls, [])
        self.assertTrue(L.check(self.cfg, self.name, probe=False, dj=self.dj)["ok"])
        L.register(self.name, "s-x", os.getpid(), self.cfg)                # the new hooks re-register it
        self.assertEqual(L.read_state()["sessions_seen"][self.name]["hooks"], L.HOOKS_PROTOCOL)

    def test_no_hook_version_can_take_a_probe_as_a_hand_off(self):
        seen = []

        def tick(_s):
            L.poll_flags(self.cfg, self.dj)
            seen.extend(self.old_claim(self.name, "s-x"))                   # a 1.10.0 waiter on the same state
            with mock.patch("sys.stdout", new=io.StringIO()) as out:
                L.pending()
            seen.extend(out.getvalue().splitlines())
        r = L.check(self.cfg, self.name, dj=self.dj, wait=6, sleep=tick)
        self.assertEqual(seen, [])                                          # never claimable, never pending
        self.assertTrue(r["daemon_picked_up"])
        probe = [it for it in self.items().values() if it.get("probe")]
        self.assertEqual([it["text"] for it in probe], [L.PROBE_TEXT])     # not the chat's real last message
        self.assertNotIn("an old answer", json.dumps(self.items()))

    def test_delivery_seen_whatever_state_the_waiter_sets(self):
        def tick(_s):
            L.poll_flags(self.cfg, self.dj)
            with L.locked_state() as st:
                for it in st["items"].values():
                    if it.get("state") == "probe":
                        it.update(state="acked", delivered_to="s-x")
        self.assertTrue(L.check(self.cfg, self.name, dj=self.dj, wait=6, sleep=tick)["session_received"])

    def test_real_flag_after_a_probe_on_the_same_chat_is_a_hand_off(self):
        L.check(self.cfg, self.name, dj=self.dj, wait=6, sleep=self.tick)
        self.dj.flags.append({"id": 41773, "chat_name": "head", "action_required": 7,
                              "action_required_on": "2030-01-01 10:00:00", "task_context": {"task_id": "48-9"},
                              "last_agent_message": {"message": "real ask", "created_on": "2030-01-01 10:00:05"}})
        L.poll_flags(self.cfg, self.dj)
        real = [it for it in self.items().values() if it.get("text") == "real ask"]
        self.assertEqual([it["state"] for it in real], ["received"])
        self.assertFalse(real[0].get("probe"))



def msg(role, text, hidden=0):
    return {"role": {"type": role}, "message": text, "is_hidden": hidden}


class TestReceivingSide(Base):
    """48-42579: what reaches the receiving session, and when a hand-off is withdrawn, kept or closed."""

    def flag(self, cid, msg_text, on="2026-12-14 18:00:00", said=None):
        self.dj.flags.append({"id": cid, "chat_name": f"chat {cid}", "action_required": 7, "action_required_on": on,
                              "workspace_id": 48, "task_context": {"task_id": "48-1", "workspace_id": 48},
                              "last_agent_message": {"message": msg_text, "truncated": "False",
                                                     **({"created_on": said} if said else {})}})
        return f"chat:{cid}@{on.replace(' ', 'T')}"

    def test_whole_turn_is_delivered_not_just_the_last_line(self):
        k = self.flag(600, "Flagged Rohi; waiting.")
        turn = [msg("ai", "Flagged Rohi; waiting."), msg("tool_result", "{...}"), msg("tool_use", "x"),
                msg("ai", "Rohi, should I renew the domain for $20? Yes or no."), msg("user", "CYCLE check the domains"),
                msg("ai", "an older turn")]
        self.dj.recent_exchange = lambda cid: L.exchange_from(turn)
        L.poll_flags(self.cfg, self.dj)
        text = self.items()[k]["text"]
        self.assertIn("should I renew the domain for $20", text)
        self.assertIn("Flagged Rohi; waiting.", text)
        self.assertIn("CYCLE check the domains", text)
        self.assertNotIn("an older turn", text)
        self.assertNotIn("{...}", text)
        self.assertLess(text.index("renew the domain"), text.index("Flagged Rohi"))   # oldest first

    def test_single_agent_message_is_sent_as_is(self):
        k = self.flag(601, "Approve the invoice?")
        self.dj.recent_exchange = lambda cid: L.exchange_from([msg("ai", "Approve the invoice?"), msg("user", "go")])
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["text"], "Approve the invoice?")

    def test_unreadable_turn_falls_back_to_last_message(self):
        k = self.flag(602, "the ask")
        self.dj.recent_exchange = mock.Mock(side_effect=L.DevJockError("busy"))
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["text"], "the ask")

    def test_ask_older_than_the_flag_is_labelled_after_the_wait(self):
        k = self.flag(603, "old text", on="2026-12-14 18:00:00", said="2026-12-14 17:00:00")
        L.poll_flags(self.cfg, self.dj, now=L._epoch("2026-12-14 18:00:00") + L.ASK_WAIT + 5)
        self.assertIn("older than the flag", self.items()[k]["text"])

    def test_missing_from_the_list_but_still_flagged_is_kept(self):
        k = self.flag(604, "ask")
        L.poll_flags(self.cfg, self.dj)
        self.dj.flags = []                                     # a cut-off or failed list
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 7, "action_required_on": "2026-12-14 18:00:00"}
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "received")
        self.dj.chat_meta = mock.Mock(side_effect=L.DevJockError("busy"))     # cannot check: keep it
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "received")
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 0, "action_required_on": None}
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "dismissed")

    def test_answered_elsewhere_closes_the_open_handoff(self):
        k = self.flag(605, "ask")
        L.poll_flags(self.cfg, self.dj)
        self.live("dj_main", "s1")
        L.claim("dj_main", "s1")
        self.dj.flags = []                                     # Rohi answered in the chat himself
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 0}
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "closed")
        with mock.patch.object(L, "session_name", return_value="dj_main"):
            self.assertIsNone(L.hook_prompt({"session_id": "s1"}))   # no more reminders

    def test_open_handoff_still_flagged_stays_open(self):
        k = self.flag(606, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        self.dj.flags = []
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 7, "action_required_on": "2026-12-14 18:00:00"}
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "acked")

    def test_wake_message_says_answer_only_with_done(self):
        self.flag(607, "ask")
        L.poll_flags(self.cfg, self.dj)
        m = L.wake_message(L.claim("dj_main", "s1"))
        self.assertIn("Answer ONLY with the `done` command", m)
        self.assertIn("--close-flag", m)

    def test_flagged_chats_reads_every_page_and_rejects_garbage(self):
        pages = {1: {"items": [{"id": 1, "action_required": 7}], "has_more_pages": True},
                 2: {"items": [{"id": 2, "action_required": 7}, {"id": 3, "action_required": 9}],
                     "has_more_pages": False}}
        d = L.DevJock({}, transport=lambda tool, args: pages[args["page"]])
        self.assertEqual([c["id"] for c in d.flagged_chats(7)], [1, 2])
        bad = L.DevJock({}, transport=lambda tool, args: "Error: something")
        with self.assertRaises(L.DevJockError):
            bad.flagged_chats(7)

    def test_exchange_from_skips_tools_and_hidden(self):
        got = L.exchange_from([msg("ai", "last"), msg("ai", "secret", hidden=1), msg("tool_use", "t"),
                               msg("ai", "<p>first</p>"), msg("user", "start"), msg("ai", "older")])
        self.assertEqual(got, [("user", "start"), ("agent", "first"), ("agent", "last")])

    def test_long_turn_is_cut_with_a_pointer_to_the_chat(self):
        text = L.exchange_text([("agent", "A" * 3000), ("agent", "B" * 3000)], "last", 77)
        self.assertIn("whole turn is in chat c77", text)
        self.assertIn("A" * 400, text)                         # earlier messages keep their start
        self.assertIn("B" * 3000, text)                        # the last message is kept whole
        mid = L.exchange_text([("agent", "N" * 2000), ("agent", "ASK? " * 80), ("agent", "S" * 3000)], "x", 1)
        self.assertIn("ASK? " * 80, mid)                       # an ask in the middle survives

    def test_done_on_a_closed_handoff_posts_nothing(self):
        k = self.flag(610, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        self.dj.flags, self.dj.chat_meta = [], (lambda cid: {"id": 1, "action_required": 0})
        L.poll_flags(self.cfg, self.dj)
        with self.assertRaises(SystemExit):
            L.done(k, "late answer", self.cfg, self.dj)
        L.flush(self.cfg, self.dj, now=L.time.time() + 600)
        self.assertEqual(self.dj.replies, [])

    def test_empty_list_replies_are_no_flags_not_errors(self):
        for reply in ({"items": None, "has_more": False}, {}, "No agent sessions found"):
            self.assertEqual(L.DevJock({}, transport=lambda t, a, r=reply: r).flagged_chats(7), [])

    def test_dismissed_flag_still_on_is_not_pruned_and_not_redelivered(self):
        k = self.flag(611, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        L.poll_flags(self.cfg, self.dj)
        with L.locked_state() as st:
            L.prune(st, L.time.time() + 30 * 86400)
        self.assertIn(k, self.items())
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "dismissed")
        with L.locked_state() as st:                           # still flagged after 90 days: let go anyway
            L.prune(st, L.time.time() + 91 * 86400)
        self.assertNotIn(k, self.items())

    def test_still_flagged_reads_the_chat_carefully(self):
        it = {"chat_id": "1", "created_on": "2026-12-14 18:00:00"}
        dj = mock.Mock(spec=["chat_meta"])
        for meta, want in (({"id": 1, "action_required": 7, "action_required_on": "2026-12-14T18:00:00"}, True),
                           ({"id": 1, "action_required": 7}, True),
                           ({"id": 1, "action_required": 7, "action_required_on": "2026-12-14 19:00:00"}, False),
                           ({"id": 1, "action_required": None}, False), ({"success": False, "message": "busy"}, True),
                           ({"error": "chat not found"}, False), ({}, True), ("Chat not found", False),
                           ("Error: tool not found", True), ("HTTP 404", True)):
            dj.chat_meta = lambda cid, m=meta: m
            self.assertEqual(L.still_flagged(dj, it, 7), want, meta)
        dj.chat_meta = mock.Mock(side_effect=L.DevJockError("busy"))
        self.assertTrue(L.still_flagged(dj, it, 7))

    def test_kept_received_handoff_is_still_released_when_its_session_goes(self):
        self.live("dj_main", "s1")
        k = self.flag(612, "ask")
        L.poll_flags(self.cfg, self.dj)
        self.dj.flags = []
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 7, "action_required_on": "2026-12-14 18:00:00"}
        with mock.patch.object(L, "decide", return_value=(None, "no session for the task")):
            L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "ignored")

    def test_hidden_user_message_starts_the_turn(self):
        got = L.exchange_from([msg("ai", "answer"), msg("user", "from another agent", hidden=1),
                               msg("ai", "an older turn")])
        self.assertEqual(got, [("user", "from another agent"), ("agent", "answer")])

    def test_plain_text_metadata_reply(self):
        it = {"chat_id": "1", "created_on": "2026-12-14 18:00:00"}
        for text, want in (("Chat not found", False), ("Service notice: try later", True)):
            self.assertEqual(L.still_flagged(mock.Mock(chat_flag=lambda c, t=text: t), it, 7), want)

    def test_bad_flag_list_does_not_stop_answers(self):
        flushed = []
        dj = mock.Mock(flagged_chats=mock.Mock(side_effect=L.DevJockError("odd reply")))
        with mock.patch.object(L, "flush", side_effect=lambda c, d: flushed.append(1)), \
                mock.patch.object(L, "log"):
            L.daemon(dict(self.cfg), dj, once=True, sleep=lambda s: None)
        self.assertEqual(flushed, [1])

    def test_dismissed_still_flagged_missing_from_one_list_is_kept(self):
        k = self.flag(613, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        self.dj.flags = []
        self.dj.chat_meta = lambda cid: {"id": 1, "action_required": 7, "action_required_on": "2026-12-14 18:00:00"}
        L.poll_flags(self.cfg, self.dj)
        self.assertTrue(self.items()[k]["still_flagged"])

    def test_close_flag_failure_is_reported(self):
        k = self.flag(614, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        self.dj.clear_flag = mock.Mock(side_effect=L.DevJockError("unreachable"))
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            self.assertIn("NOT cleared", L.dismiss(k, close_flag=True)["flag"])

    def test_deleted_chat_closes_and_busy_keeps(self):
        it = {"chat_id": "1", "created_on": "2026-12-14 18:00:00"}
        gone = mock.Mock(spec=["chat_meta"], chat_meta=mock.Mock(side_effect=L.DevJockError("Error: chat not found")))
        for text in ("Chat 123 not found", "read_agent_session_metadata: Error: agent session 9 was deleted",
                     "read_agent_session_metadata: [404] Agent session not found", "No agent session found"):
            g2 = mock.Mock(spec=["chat_meta"], chat_meta=mock.Mock(side_effect=L.DevJockError(text)))
            self.assertFalse(L.still_flagged(g2, it, 7), text)
        for text in ("read_agent_session_metadata: HTTP 404", "Error: tool not found", "method not found",
                     "Error: chat's workspace was not found", "Session not found"):
            down = mock.Mock(spec=["chat_meta"], chat_meta=mock.Mock(side_effect=L.DevJockError(text)))
            self.assertTrue(L.still_flagged(down, it, 7), text)
        busy = mock.Mock(spec=["chat_meta"], chat_meta=mock.Mock(side_effect=L.DevJockError("Too Many Attempts")))
        self.assertFalse(L.still_flagged(gone, it, 7))
        self.assertTrue(L.still_flagged(busy, it, 7))

    def test_flag_checks_are_capped_and_skip_closed_items(self):
        keys = [self.flag(700 + i, "ask", on=f"2026-12-14 18:{i:02d}:00") for i in range(12)]
        L.poll_flags(self.cfg, self.dj)
        with L.locked_state() as st:                           # a withdrawn one: never checked again
            st["items"][keys[0]].update(state="dismissed", withdrawn=True, still_flagged=False)
        self.dj.flags = []
        calls = []
        self.dj.chat_meta = lambda cid: calls.append(cid) or {"id": 1, "action_required": 0}
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(len(calls), L.FLAG_CHECKS_PER_PASS)
        self.assertNotIn("700", calls)
        states = [self.items()[k]["state"] for k in keys[1:]]
        self.assertEqual(states.count("dismissed"), L.FLAG_CHECKS_PER_PASS)   # the rest wait for a later pass
        self.assertEqual(states.count("received"), 11 - L.FLAG_CHECKS_PER_PASS)

    def test_very_long_turn_stays_near_the_cap(self):
        text = L.exchange_text([("agent", f"m{i} " + "x" * 2000) for i in range(30)], "last", 5)
        self.assertLess(len(text), L.EXCHANGE_MAX + 2004 + 1200)   # the cap, plus the whole last message
        self.assertIn("m0 ", text)
        self.assertIn("m29 ", text)
        self.assertIn("left out; see chat c5", text)

    def test_ask_at_the_end_of_a_long_last_message_survives(self):
        text = L.exchange_text([("agent", "e" * 600), ("agent", "w" * 2960 + " Should I renew the domain for $20?")],
                               "x", 9)
        self.assertIn("Should I renew the domain for $20?", text)
        self.assertIn("e" * 400, text)

    def test_a_single_message_cut_in_the_preview_is_sent_whole(self):
        """CodeRabbit on PR 24: one agent message whose preview was cut keeps its ask."""
        full = "w" * 900 + " Should I renew the domain for $20?"
        self.assertEqual(L.exchange_text([("agent", full)], full[:300] + "…", 4), full)
        self.assertEqual(L.exchange_text([("agent", "short ask?")], "short ask?", 4), "short ask?")

    def test_a_huge_single_message_keeps_its_start_and_its_end(self):
        text = L.exchange_text([("agent", "REPORT " + "r" * 39000 + " Should I renew?")], "REPORT r", 6)
        self.assertLess(len(text), L.EXCHANGE_MAX + 200)
        self.assertIn("REPORT", text)
        self.assertIn("Should I renew?", text)
        self.assertIn("middle cut; see chat c6", text)

    def test_a_huge_last_message_keeps_its_start_and_its_end(self):
        text = L.exchange_text([("agent", "e" * 600), ("agent", "REPORT " + "r" * 39000 + " Should I renew?")], "x", 3)
        self.assertLess(len(text), 2 * L.EXCHANGE_MAX + 800)
        self.assertIn("REPORT", text)
        self.assertIn("Should I renew?", text)
        self.assertIn("middle cut; see chat c3", text)

    def test_failed_turn_reads_count_toward_the_cap(self):
        keys = [self.flag(960 + i, "ask", on=f"2026-12-14 16:{i:02d}:00") for i in range(L.TURN_READS_PER_PASS + 4)]
        self.dj.recent_exchange = mock.Mock(side_effect=L.DevJockError("500"))
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.dj.recent_exchange.call_count, L.TURN_READS_PER_PASS)
        self.assertEqual(sum(k in self.items() for k in keys), L.TURN_READS_PER_PASS)

    def test_unreadable_older_page_marks_the_turn_as_starting_earlier(self):
        dj = L.DevJock.__new__(L.DevJock)
        dj.call = lambda tool, args, **kw: ({"messages": [msg("ai", "a")] + [msg("tool_use", "t")] * 49,
                                             "has_more_pages": True} if args["page"] == 1 else "error")
        self.assertEqual(dj.recent_exchange(5)[0], ("earlier", ""))

    def test_tool_heavy_turn_reads_older_pages_until_its_start(self):
        rows = ([msg("ai", "final words")] + [msg("tool_use", "t")] * 60 + [msg("ai", "ASK: renew for $20?")]
                + [msg("tool_result", "r")] * 30 + [msg("user", "CYCLE start"), msg("ai", "older turn")])
        calls = []

        def call(tool, args, **kw):
            calls.append(args["page"])
            n, p = args["page_size"], args["page"]
            return {"messages": rows[(p - 1) * n:p * n], "has_more_pages": p * n < len(rows)}
        dj = L.DevJock.__new__(L.DevJock)
        dj.call = call
        ex = dj.recent_exchange(5)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(ex, [("user", "CYCLE start"), ("agent", "ASK: renew for $20?"), ("agent", "final words")])

    def test_turn_that_never_starts_in_reach_says_so(self):
        dj = L.DevJock.__new__(L.DevJock)
        dj.call = lambda tool, args, **kw: {"messages": [msg("ai", f"a{args['page']}")] + [msg("tool_use", "t")] * 49,
                                            "has_more_pages": True}
        ex = dj.recent_exchange(5, max_pages=2)
        self.assertEqual(ex[0], ("earlier", ""))
        text = L.exchange_text(ex, "x", 5)
        self.assertIn("starts earlier than shown, see chat c5", text)
        self.assertIn("a1", text)

    def test_turn_reads_are_capped_per_pass_and_the_rest_wait(self):
        keys = [self.flag(900 + i, "ask", on=f"2026-12-14 17:{i:02d}:00") for i in range(L.TURN_READS_PER_PASS + 3)]
        reads = []
        self.dj.recent_exchange = lambda cid: reads.append(cid) or L.exchange_from([msg("ai", "a"), msg("ai", "b"),
                                                                                  msg("user", "go")])
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(len(reads), L.TURN_READS_PER_PASS)
        self.assertEqual(sum(k in self.items() for k in keys), L.TURN_READS_PER_PASS)   # the rest are not sent bare
        L.poll_flags(self.cfg, self.dj)
        self.assertTrue(all(k in self.items() and "b" in self.items()[k]["text"] for k in keys))

    def test_done_refuses_a_dismissed_blog_handoff(self):
        """CodeRabbit on PR 24: a dismissed blog hand-off has no acknowledgement to answer under."""
        with L.locked_state() as st:
            st["items"]["blog:4242"] = {"state": "dismissed", "source": "blog", "kept_flag": True,
                                        "still_flagged": True, "dismissed_at": L.time.time()}
        with self.assertRaises(SystemExit) as c:
            L.done("blog:4242", "answer", self.cfg, self.dj)
        self.assertIn("dismissed", str(c.exception))
        self.assertEqual(L.read_state()["items"]["blog:4242"]["state"], "dismissed")

    def test_done_refuses_a_dismissal_from_an_older_version(self):
        k = self.flag(950, "ask")
        L.poll_flags(self.cfg, self.dj)
        with L.locked_state() as st:                           # 1.11.0 dismissed it and cleared the flag in DevJock
            st["items"][k].update(state="dismissed", still_flagged=True)
            st["items"][k].pop("kept_flag", None)
        with self.assertRaises(SystemExit):
            L.done(k, "answer", self.cfg, self.dj)
        with L.locked_state() as st:
            self.assertNotIn(k, L.local_dismissals(st))

    def test_flag_checks_rotate_so_none_is_starved(self):
        keys = [self.flag(800 + i, "ask", on=f"2026-12-14 18:{i:02d}:00") for i in range(10)]
        L.poll_flags(self.cfg, self.dj)
        self.dj.flags = []
        seen = []
        self.dj.chat_meta = mock.Mock(side_effect=lambda cid: seen.append(cid) or (_ for _ in ()).throw(
            L.DevJockError("403 forbidden")))                  # unreadable: kept, re-checked later
        L.poll_flags(self.cfg, self.dj, now=L.time.time() + 1)
        L.poll_flags(self.cfg, self.dj, now=L.time.time() + 2)
        self.assertEqual(set(seen), {str(800 + i) for i in range(10)})

    def test_dismissal_on_another_computer_is_respected_here(self):
        k = self.flag(820, "ask")
        os.makedirs(self.cfg["claims_dir"], exist_ok=True)
        L.save_json(L.Path(self.cfg["claims_dir"]) / "other-mac.json",
                    {"kind": "devjock-local-listener-claims", "v": 1, "host": "other-mac", "user": 7, "at": 1,
                     "stale_after_s": 1, "probes": [], "tasks": {}, "dismissed": [k]})
        L.poll_flags(self.cfg, self.dj)
        self.assertEqual(self.items()[k]["state"], "dismissed")
        self.assertEqual(self.items()[k]["dismissed_by"], "other-mac")
        with L.locked_state() as st:
            st["items"][k].update(state="ignored", still_flagged=True)   # the window before poll_flags converts it
            self.assertEqual(L.reoffer_ignored(self.cfg, st, L.time.time()), 0)

    def test_local_dismissal_is_published_for_other_computers(self):
        k = self.flag(821, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        L.poll_flags(self.cfg, self.dj)
        body = L.publish_claims(self.cfg, force=True)
        self.assertEqual(body["dismissed"], [k])

    def test_dismissed_but_flagged_can_still_be_answered(self):
        k = self.flag(830, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k)
        L.done(k, "yes after all", self.cfg, self.dj)
        self.assertEqual(self.dj.replies[-1][0], "830")
        self.assertIn("yes after all", self.dj.replies[-1][1])

    def test_done_after_close_flag_posts_nothing(self):
        k = self.flag(831, "ask")
        L.poll_flags(self.cfg, self.dj)
        L.claim("dj_main", "s1")
        with mock.patch.object(L, "DevJock", lambda cfg: self.dj):
            L.dismiss(k, close_flag=True)
        with self.assertRaises(SystemExit):
            L.done(k, "late", self.cfg, self.dj)
        self.assertEqual(self.dj.replies, [])

if __name__ == "__main__":
    unittest.main()
