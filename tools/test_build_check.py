#!/usr/bin/env python3
"""Runs build_check.sh against a fake docker, so it needs no engine and touches no server."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("build_check.sh")
FAKE = r"""#!/bin/bash
echo "${*//$'\n'/ }" >> "$LOG"
case "$1" in
  info) [ "$INFO" = down ] && exit 1; [ "${2:-}" = -f ] && echo /; exit 0 ;;
  manifest) [[ "$0" = *podman && "$*" = *docker://* ]] && { echo 'unsupported transport "docker"'; exit 1; }
    [ "$REGISTRY" = down ] && { echo "dial tcp: no route"; exit 1; }; exit 0 ;;
  images) printf 'one:1\ntwo:2\n' ;;
  run) [[ "$*" = *--network=host* ]] && exit "${HOST_RUN:-1}"; [ "$RUN" = stuck ] && sleep 60; echo started; [ "$RUN" = hang ] && { trap '' ALRM TERM; sleep 60; }; exit "${RUN:-0}" ;;
esac
"""


class BuildCheck(unittest.TestCase):
    def check(self, *args, script=None, piped=False, engine="docker", **env):
        with tempfile.TemporaryDirectory() as folder:
            fake, log = Path(folder, engine), Path(folder, "log")
            fake.write_text(FAKE)
            fake.chmod(0o755)
            log.touch()
            env = {**os.environ, "PATH": f"{folder}:/usr/bin:/bin:/usr/sbin:/sbin", "LOG": str(log), **env}
            args = ("--engine", engine, "--min-ram-gb", "0", "--min-disk-gb", "0", *args)
            text = script or SCRIPT.read_text()
            command = ["/bin/bash", "-s", "--", *args] if piped or script else ["/bin/bash", str(SCRIPT), *args]
            run = subprocess.run(command, input=text if piped or script else None, env=env, capture_output=True, text=True)
            self.calls = log.read_text()
            return run.returncode, run.stdout + run.stderr

    def test_all_pass_directly_and_over_a_pipe(self):
        for piped in (False, True):
            code, out = self.check("--need", "awk", piped=piped)
            self.assertEqual(code, 0, out)
            self.assertIn("RESULT: ready to build", out)
            self.assertIn("free disk", out)

    def test_never_pulls_builds_or_keeps_a_container(self):
        self.check()
        verbs = {line.split()[0] for line in self.calls.splitlines()}
        self.assertLessEqual(verbs, {"info", "manifest", "images", "run", "rm"})
        for line in self.calls.splitlines():
            if line.startswith("run"):
                self.assertIn("--rm --pull=never", line)
            if line.startswith("rm"):
                self.assertIn("build-check-", line)

    def test_failures(self):
        for env, args, text in [
            ({"INFO": "down"}, (), "does not answer"),
            ({"REGISTRY": "down"}, (), "FAIL         image pull"),
            ({"RUN": "91"}, (), "FAIL         internet inside a container"),
            ({}, ("--need", "no-such-program"), "no-such-program is missing"),
            ({}, ("--min-ram-gb", "99999"), "FAIL         free memory"),
            ({}, ("--min-disk-gb", "9999999"), "FAIL         free disk"),
        ]:
            with self.subTest(text):
                code, out = self.check(*args, **env)
                self.assertEqual(code, 1, out)
                self.assertIn(text, out)

    def test_says_when_host_network_is_the_way_out(self):
        self.assertIn("--network=host", self.check(RUN="91", HOST_RUN="0")[1])
        self.assertNotIn("FIX", self.check(RUN="91", HOST_RUN="91")[1])

    def test_unknown_is_not_a_pass(self):
        for env, args in [({"RUN": "90"}, ()), ({"RUN": "125"}, ()), ({}, ("--no-container",))]:
            code, out = self.check(*args, **env)
            self.assertEqual(code, 2, out)
            self.assertIn("CAN'T CHECK  internet inside a container", out)

    def test_podman_image_name(self):
        code, out = self.check(engine="podman")
        self.assertEqual(code, 0, out)

    def test_hanging_container_is_killed(self):
        for mode, code, text in [("hang", 1, "FAIL         internet inside a container: started, but no answer"),
                                 ("stuck", 2, "CAN'T CHECK  internet inside a container: the test container did not start")]:
            with self.subTest(mode):
                start = time.time()
                got, out = self.check(script=SCRIPT.read_text().replace("limit 40", "limit 2"), RUN=mode)
                self.assertEqual(got, code, out)
                self.assertIn(text, out)
                self.assertLess(time.time() - start, 15)

    def test_bad_options(self):
        for args in [("--nope",), ("--image",), ("--min-ram-gb", "x")]:
            self.assertEqual(self.check(*args)[0], 64)


if __name__ == "__main__":
    unittest.main()
