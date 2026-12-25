#!/usr/bin/env python3
"""Runs waste_guard.py the way Claude Code does: JSON on stdin, decision on stdout."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("waste_guard.py")


def denied(command, background=False, cwd="/tmp"):
    event = {"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command, "run_in_background": background}}
    run = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True)
    assert run.returncode == 0 and not run.stderr, run
    return bool(run.stdout) and json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


class WholeDisk(unittest.TestCase):
    def test_blocked(self):
        for command in [
            "find / -name x",
            "cd /tmp && find / -xdev -path '*docs/a.md' 2>/dev/null | head -1",
            "sudo find / -name x",
            "rtk find / -name x",
            "timeout 60 find / -name x",
            "F=$(find / -name x | head -1); echo $F",
            'F="$(find / -name x | head -1)"',
            "find / -maxdepth 7 -name chrome",
            "find /System/Volumes/Data -name x",
            "ssh -o ConnectTimeout=10 host \"find / -xdev -name x 2>/dev/null | head -3\"",
            "ssh host 'docker exec app sh -c \"ls; find / -name x\"'",
            "ssh host 'bash -s' <<'EOF'\necho hi\nfind / -name x\nEOF",
            "for c in $(find / -name Cookies); do echo $c; done",
            "grep -rln cdp_url / --include=*.py",
            "rg cdp_url /",
            "ls -laR /",
            "cd / && find . -name x",
            "cd / && find -name x",
            "cd /; grep -rn foo .",
            "cd / && grep -r foo",
            "cd / && rg foo",
            "cd / && ls -R",
            "ssh host 'cd / && find . -name x'",
            "cd / && bash -c 'find . -name x'",
            "(cd /tmp; ls); cd /; find . -name x",
            "grep -rn -e foo /",
        ]:
            with self.subTest(command):
                self.assertTrue(denied(command))

    def test_allowed(self):
        for command in [
            "ls -la /",
            "find . -name x",
            "find ~/Projects -name x",
            "find /etc /opt -name x",
            "find / -maxdepth 2 -name x",
            "cd / && find . -maxdepth 2 -name x",
            "cd / && find etc -name x",
            "cd / && ls",
            "cd / && ps aux | grep foo",
            "cd / && cd /tmp && find . -name x",
            "(cd / && ls); find . -name x",
            "ssh host 'cd / && ls'; find . -name x",
            "cd / && cat a | rg foo",
            "grep -rn -e / src",
            "grep -rne / src",
            "rg -e / src",
            "grep -rn '/' src",
            "grep -rn 'find / ' .",
            "pkill -f \"find / -xdev -path\"",
            "git commit -m 'stop find / searches'",
            "echo 'never run find / -name x'",
            "cat > note.sh <<'EOF'\nfind / -name x\nEOF",
            "python3 - <<'P'\nprint('find / -name x')\nP",
            "# don't\nls",
            "echo 'unbalanced",
        ]:
            with self.subTest(command):
                self.assertFalse(denied(command))


class ImageBuild(unittest.TestCase):
    BUILDS = [
        "docker build -t x .",
        "cd app && docker buildx build . 2>&1 | tail -5",
        "podman build --build-arg A=b .",
        "docker compose build",
        "docker compose -f a.yml up -d --build",
        "docker-compose build",
        "docker --context prod build .",
        "docker image build .",
        "docker -H tcp://x:1 buildx bake",
        "docker-compose -f a.yml build web",
        "ssh brain 'cd /opt/x && podman build -t x .'",
        'printf "FROM a\\n" | docker build -q -t x -',
    ]

    def test_foreground_blocked(self):
        for command in self.BUILDS + ["timeout 900 docker build ."]:
            with self.subTest(command):
                self.assertTrue(denied(command))

    def test_background_without_limit_blocked(self):
        for command in self.BUILDS:
            with self.subTest(command):
                self.assertTrue(denied(command, background=True))

    def test_background_with_limit_allowed(self):
        for command in ["timeout 900 docker build .", "timeout -k 10 15m docker build . 2>&1 | tail",
                        "ssh h 'cd x && timeout 900 podman build .'", "timeout 900 ssh h 'podman build .'"]:
            with self.subTest(command):
                self.assertFalse(denied(command, background=True))
        self.assertFalse(denied("ssh h 'nohup timeout 900 podman build . > log 2>&1 &'"))

    def test_other_container_commands_allowed(self):
        for command in ["docker ps", "docker images | grep build", "docker compose up -d", "docker logs build",
                        "docker build --help", "npm run build", "cat docs/docker build notes.md",
                        "docker run --rm img build", "docker builder ls", "docker image ls build", "docker compose logs build",
                        "docker compose run build", "docker compose -f build ps", "podman image exists build"]:
            with self.subTest(command):
                self.assertFalse(denied(command))


class InsideScripts(unittest.TestCase):
    """The ten-minute hang ran `$engine build` inside a script that the same command had just written."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = folder.name
        Path(self.cwd, "sub").mkdir()
        for name, text in {
            "deploy.sh": '#!/bin/bash\nengine=$2\ntar -cf - . | ssh "$1" "\nset -e\n$engine build -t x . > log\n"\n',
            "limited.sh": "#!/bin/bash\ntimeout 900 docker build .\n",
            "search.sh": "#!/bin/bash\nfind / -name x\n",
            "sub/inner.sh": "docker build .\n",
            "plain.sh": "#!/bin/bash\n# docker build .\necho docker build\nfind . -name x\n",
            "tool.py": "#!/usr/bin/env python3\n'''\ndocker build .\n'''\n",
            "loop.sh": "#!/bin/bash\n./loop.sh\n",
        }.items():
            Path(self.cwd, name).write_text(text)

    def test_blocked(self):
        for command in ["./deploy.sh host podman", "bash deploy.sh host podman", "source ./search.sh", "./search.sh",
                        "(./deploy.sh a docker > log 2>&1; echo $?) & wait", "./limited.sh",
                        "cd sub && bash inner.sh", "ssh host 'bash -s' < search.sh",
                        "scp -q search.sh host:/tmp/s.sh && ssh host bash /tmp/s.sh",
                        "scp search.sh me@host:/tmp/ && ssh host 'cd /opt; bash /tmp/search.sh'",
                        "cat > a.new <<'E'\ndocker build .\nE\nmv a.new a.sh; bash a.sh",
                        "L=/opt/x; cat > $L/look.sh <<'E'\nfind / -name x\nE\nssh host 'bash -s' < $L/look.sh",
                        "cat > new.sh <<'E'\n#!/bin/bash\n$engine build .\nE\nchmod +x new.sh\n./new.sh"]:
            with self.subTest(command):
                self.assertTrue(denied(command, cwd=self.cwd))

    def test_allowed(self):
        for command in ["./plain.sh", "bash plain.sh", "cat deploy.sh", "chmod +x deploy.sh", "python3 tool.py", "./tool.py",
                        "./missing.sh", "ssh host ./deploy.sh", "scp search.sh host:/tmp/s.sh", "scp host:/tmp/a.sh .", "cp plain.sh b.sh; bash b.sh", "./loop.sh", "bash sub", "cat > new.sh <<'E'\ndocker build .\nE"]:
            with self.subTest(command):
                self.assertFalse(denied(command, cwd=self.cwd))
        self.assertFalse(denied("./limited.sh", background=True, cwd=self.cwd))
        self.assertFalse(denied("timeout 900 ./deploy.sh host podman", background=True, cwd=self.cwd))


if __name__ == "__main__":
    unittest.main()
