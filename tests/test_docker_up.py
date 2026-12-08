"""farm.docker_up: stale-socket cleanup, crash reading and the start logic, without touching the real Docker."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from farm import docker_up


def by_name(entry):  # stand-in for the AF_UNIX reparse-tag test, which needs real Windows socket files
    return entry.name.endswith(".sock")


def quiet(*_):
    pass


class ClearStaleSocketsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.run = self.root / "Docker" / "run"
        self.run.mkdir(parents=True)
        (self.run / "a.sock").write_text("")
        (self.run / "notes.txt").write_text("keep")

    def tearDown(self):
        self.tmp.cleanup()

    def test_deletes_sockets_it_can_and_keeps_other_files(self):
        actions = docker_up.clear_stale_sockets([self.run], socket_test=by_name)
        self.assertEqual(actions, ["deleted run/a.sock"])
        self.assertEqual(sorted(p.name for p in self.run.iterdir()), ["notes.txt"])

    def test_moves_the_folder_aside_when_windows_refuses(self):
        def refuse(path):
            raise OSError(1920, "The file cannot be accessed by the system")
        actions = docker_up.clear_stale_sockets([self.run], remove=refuse, socket_test=by_name, stamp="20260101-000000")
        moved = self.root / "Docker" / "run.stale-20260101-000000"
        self.assertFalse(self.run.exists())
        self.assertTrue((moved / "a.sock").exists() and (moved / "notes.txt").exists())
        self.assertIn("moved run aside as run.stale-20260101-000000", actions[0])

    def test_missing_and_clean_folders_are_left_alone(self):
        (self.run / "a.sock").unlink()
        actions = docker_up.clear_stale_sockets([self.run, self.root / "docker-secrets-engine"], socket_test=by_name)
        self.assertEqual(actions, [])
        self.assertTrue(self.run.is_dir())

    def test_plain_files_are_not_sockets(self):
        with os.scandir(self.run) as it:
            self.assertFalse(any(docker_up.is_socket(e) for e in it))


class CrashTests(unittest.TestCase):
    ERROR = {"type": "*fmt.wrapError", "message": "starting services", "error": {
        "type": "*errors.withStack", "message": "initializing Secrets Engine", "error": {
            "type": "*errordef.dockerDesktopError", "component": "services", "originalError": {
                "type": "*errors.fundamental",
                "description": "listening on unix://C:\\x\\engine.sock: remove C:\\x\\engine.sock: "
                               "The file cannot be accessed by the system."}}}}

    def test_reads_the_cause_of_a_fresh_crash_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "Docker" / "backend.error.json"
            f.parent.mkdir()
            f.write_text(json.dumps(self.ERROR), encoding="utf-8")
            self.assertIn("cannot be accessed by the system", docker_up.last_crash(0, local=tmp))
            self.assertIsNone(docker_up.last_crash(time.time() + 60, local=tmp))  # older than this start
            self.assertIsNone(docker_up.last_crash(0, local=Path(tmp) / "nowhere"))


class EnsureTests(unittest.TestCase):
    def test_does_nothing_when_the_engine_is_up(self):
        with mock.patch.object(docker_up, "engine_up", return_value=True), \
             mock.patch.object(docker_up, "clear_stale_sockets") as clear:
            self.assertTrue(docker_up.ensure(log=quiet, windows=True))
        clear.assert_not_called()

    def test_never_touches_sockets_while_docker_desktop_runs(self):
        with mock.patch.object(docker_up, "engine_up", return_value=False), \
             mock.patch.object(docker_up, "desktop_running", return_value=True), \
             mock.patch.object(docker_up, "last_crash", return_value=None), \
             mock.patch.object(docker_up, "clear_stale_sockets") as clear:
            self.assertFalse(docker_up.ensure(wait=0, log=quiet, windows=True))
        clear.assert_not_called()

    def test_clears_sockets_then_starts_docker_desktop(self):
        calls = []
        with mock.patch.object(docker_up, "engine_up", side_effect=[False, True]), \
             mock.patch.object(docker_up, "desktop_running", return_value=False), \
             mock.patch.object(docker_up, "clear_stale_sockets", side_effect=lambda dirs: calls.append("clear") or []), \
             mock.patch.object(docker_up, "desktop_exe", return_value=Path("Docker Desktop.exe")), \
             mock.patch.object(docker_up.os, "startfile", create=True, side_effect=lambda p: calls.append("start")):
            self.assertTrue(docker_up.ensure(log=quiet, windows=True, local="nowhere"))
        self.assertEqual(calls, ["clear", "start"])

    def test_off_windows_it_only_reports(self):
        lines = []
        with mock.patch.object(docker_up, "engine_up", return_value=False), \
             mock.patch.object(docker_up, "desktop_running") as running:
            self.assertFalse(docker_up.ensure(log=lines.append, windows=False))
        running.assert_not_called()
        self.assertIn("not running", lines[0])


if __name__ == "__main__":
    unittest.main()
