#!/usr/bin/env python3
"""PreToolUse hook (Bash): blocks two commands that hang sessions.

1. Whole-disk searches (find /, grep -r x /, rg x /, ls -R /).
2. Container image builds that run in the foreground or have no time limit.

Both are also found inside ssh, sh -c, docker exec and local shell scripts that the command runs.

A command it cannot parse is allowed. Tests: test_waste_guard.py
shortcut: does not follow variables (except $engine), `cd / && find .`, make, npm or scripts that an earlier command
copied to a server; add those if the logs show them.
"""
import json
import os
import re
import shlex
import sys

DISK = ("Blocked: this searches the whole disk, which can hang for minutes. Search the project folder instead. "
        "If you do not know the folder, use `mdfind -name X` (Mac) or `locate X` (Linux), or list a few levels "
        "with `find / -maxdepth 4 -name X`.")
BUILD = ("Blocked: image builds must run in the background with a time limit. Put `timeout 900` before the build "
         "command and set run_in_background to true. Check the machine first with ~/.claude/scripts/build_check.sh.")

ROOTS = {"/", "//", "/.", "/*", "/System/Volumes/Data", "/System/Volumes/Data/"}
SHELLS = {"sh", "bash", "zsh", "dash", "ash"}
ENGINES = {"docker", "podman", "nerdctl", "buildah", "docker-compose", "podman-compose"}
WRAPPERS = {"sudo", "env", "nohup", "nice", "ionice", "time", "command", "exec", "rtk", "xargs", "stdbuf", "timeout",
            "gtimeout", "do", "then", "else", "if", "while", "until", "{", "!", "$"}
SSH_VALUE_FLAGS = set("BbcDEeFIiJLlmOopQRSWw")
SEPARATORS = set(";|&()\n")
MAX_SCRIPT_BYTES = 200_000


def split_heredocs(text):
    """Remove heredoc bodies; return the ones a shell or ssh will run, and the ones written to a file."""
    run, written = [], {}

    def cut(match):
        line, body = match.group("line"), match.group("body")
        before, after = line[:match.start("op") - match.start()], line[match.end("op") - match.start():]
        head = strip_wrappers(re.split(r"[;|&(\n]", before)[-1].replace("'", " ").replace('"', " ").split())[0]
        if (head and base(head[0]) in SHELLS | {"ssh"}) or re.search(r"\|\s*(?:sudo\s+)?(?:ssh|bash|sh|zsh)\b", after):
            run.append(body)
        target = re.search(r"(?:>\s*|\btee\s+)(['\"]?)([^\s'\"<>|;&]+)\1", before + " " + after)
        if target:
            written[target.group(2)] = body
        return before + " " + after + "\n"

    pattern = r"(?P<line>[^\n]*?(?P<op><<-?\s*(['\"]?)(?P<tag>\w+)\3)[^\n]*)\n(?P<body>.*?)(?:^[ \t]*(?P=tag)[ \t]*$|\Z)"
    return re.sub(pattern, cut, text, flags=re.S | re.M), run, written


def base(word):
    return word.rsplit("/", 1)[-1]


def strip_wrappers(words):
    """Drop sudo, timeout, VAR=x and similar; return (command words, has a time limit)."""
    words, limited = list(words), False
    while words:
        word = words[0].lstrip("`")
        if base(word) in WRAPPERS:
            limited = limited or base(word) in {"timeout", "gtimeout"}
            words.pop(0)
            while words and (words[0].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?", words[0])):
                flag = words.pop(0)
                if flag in {"-u", "-g", "-k", "-s", "-n", "-I", "-P"} and words:
                    words.pop(0)
        elif re.match(r"\w+=", word):
            words.pop(0)
        else:
            words[0] = word
            break
    return words, limited


def searches_disk(words):
    name, args = base(words[0]), words[1:]
    if name == "find":
        depth = args[args.index("-maxdepth") + 1:][:1] if "-maxdepth" in args else []
        if depth and depth[0].isdigit() and int(depth[0]) <= 4:
            return False
        while args and args[0] in {"-H", "-L", "-P", "-E", "-x", "-X", "-s"}:
            args = args[1:]
        for arg in args:
            if arg.startswith("-") or arg in {"(", "!"}:
                return False
            if arg in ROOTS:
                return True
        return False
    plain = [arg for arg in args if not arg.startswith("-")]
    short = "".join(arg[1:] for arg in args if re.fullmatch(r"-[A-Za-z]+", arg))
    if name == "ls":
        return "R" in short and bool(ROOTS & set(plain))
    recursive = name in {"rg", "ag", "fd"} or ("grep" in name and (
        "r" in short.lower() or {"--recursive", "--dereference-recursive"} & set(args)))
    if not recursive:
        return False
    if not ("--files" in args or "e" in short or any(arg.startswith("--regexp") for arg in args)):
        plain = plain[1:]
    return bool(ROOTS & set(plain))


def builds_image(words):
    engine = base(words[0]) in ENGINES or re.fullmatch(r"\$\{?\w*(engine|docker|podman)\w*\}?", words[0], re.I)
    if not engine or "--help" in words:
        return False
    args = words[1:]
    for index, arg in enumerate(args):
        if arg in {"build", "bud"}:
            return True
        if arg == "bake":
            return "buildx" in args[:index]
        if arg == "up":
            return "--build" in args[index:]
        if arg in {"run", "exec", "logs", "ps", "images", "builder", "pull", "push", "tag", "rm", "rmi", "inspect", "cp",
                   "start", "stop", "restart", "down", "network", "volume", "system", "info", "version", "manifest"}:
            return False
    return False


def nested(words):
    """Commands that this command hands to another shell."""
    name, args = base(words[0]), words[1:]
    if name == "eval":
        return [" ".join(args)]
    if name in SHELLS:
        for index, arg in enumerate(args[:-1]):
            if re.fullmatch(r"-[a-z]*c", arg):
                return [args[index + 1]]
    if name == "ssh":
        while args and args[0].startswith("-"):
            args = args[2:] if len(args[0]) == 2 and args[0][1] in SSH_VALUE_FLAGS else args[1:]
        return [" ".join(args[1:])]
    if name in ENGINES and {"exec", "run"} & set(args):
        for index, arg in enumerate(args):
            if base(arg) in SHELLS | {"find", "grep"}:
                return [" ".join(map(shlex.quote, args[index:]))]
    return []


def locate(word, cwd):
    """Full path of a local file, or "server:path" on another machine. A path with an unknown variable stays
    as written, so it still matches a file that the same command wrote."""
    if cwd is None:
        return "server:" + word
    path = os.path.expanduser(os.path.expandvars(word))
    if "$" in path:
        return path
    return os.path.normpath(os.path.join(cwd, path))


def script_path(words, cwd):
    """The local file that this command runs as a shell script, if any."""
    name, args = base(words[0]), words[1:]
    if name in SHELLS | {"ssh"} and "<" in args[:-1]:
        return locate(args[args.index("<") + 1], cwd)
    if name in SHELLS | {"source", "."}:
        plain = [arg for arg in args if not arg.startswith("-")]
        has_command = any(re.fullmatch(r"-[a-z]*[cs]", arg) for arg in args)
        return locate(plain[0], cwd) if plain and not has_command else None
    return locate(words[0], cwd) if "/" in words[0] else None


def copied_file(words, cwd):
    """(from, to) for cp, mv and scp of one file, so that running the copy is still seen."""
    plain = [arg for arg in words[1:] if not arg.startswith("-")]
    if base(words[0]) not in {"cp", "mv", "scp"} or cwd is None or len(plain) != 2 or ":" in plain[0]:
        return None
    source, target = plain
    if target.endswith("/") or os.path.isdir(locate(target, cwd)):
        target = os.path.join(target, base(source))
    host, colon, path = target.partition(":")
    return locate(source, cwd), locate(path, None) if colon else locate(target, cwd)


def read_script(path, written, any_text):
    text = written.get(path)
    if text is None:
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > MAX_SCRIPT_BYTES:
                return ""
            with open(path, encoding="utf-8") as file:
                text = file.read()
        except (OSError, ValueError):
            return ""
    first = text.split("\n", 1)[0]
    is_shell = re.match(r"#!.*\b(sh|bash|zsh|dash|ash)\b", first) or (path.endswith(".sh") and not first.startswith("#!"))
    return text if any_text or is_shell else ""


def check(text, background=False, limited=False, depth=0, cwd=None, written=None, seen=None):
    """Return why the command is blocked, or None. cwd is None when the command runs on another machine."""
    if depth > 5:
        return None
    written, seen = {} if written is None else written, set() if seen is None else seen
    text, bodies, new_files = split_heredocs(text)
    text = re.sub(r"\\\n", " ", text)
    text = re.sub(r"\d*>&\d|&>", " ", text)
    text = re.sub(r"^\s*#.*$", "", text, flags=re.M)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";|&()\n")
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None

    # A pipeline that ends in a single & runs in the background.
    commands, pipeline, words = [], [], []
    for token in tokens + ["\n"]:
        if not token or set(token) - SEPARATORS:
            words.append(token)
            continue
        if words:
            pipeline.append(words)
            words = []
        if token != "|":
            commands += [(item, background or token.strip("\n") == "&") for item in pipeline]
            pipeline = []

    def look_inside(inner, in_background, has_limit, folder):
        return check(inner, in_background, has_limit, depth + 1, folder, written, seen)

    for words, in_background in commands:
        for word in words:
            for inner in re.findall(r"\$\((.*)\)", word, re.S) + re.findall(r"`([^`]+)`", word):
                reason = look_inside(inner, in_background, limited, cwd)
                if reason:
                    return reason
        words, own_limit = strip_wrappers(words)
        if not words:
            continue
        has_limit = limited or own_limit
        if words[0] == "cd" and len(words) > 1:
            cwd = cwd and locate(words[1], cwd)
            continue
        written.update({locate(name, cwd): body for name, body in new_files.items()})
        if searches_disk(words):
            return DISK
        if builds_image(words) and not (in_background and has_limit):
            return BUILD
        local = base(words[0]) in SHELLS | {"eval"}
        for inner in nested(words):
            reason = look_inside(inner, in_background, has_limit, cwd if local else None)
            if reason:
                return reason
        copy = copied_file(words, cwd)
        if copy:
            written[copy[1]] = read_script(copy[0], written, any_text=True)
        path = script_path(words, cwd)
        if path and (path, in_background, has_limit) not in seen:
            seen.add((path, in_background, has_limit))
            on_server = base(words[0]) == "ssh"
            script = read_script(path, written, any_text=local or on_server or words[0] in {"source", "."})
            reason = look_inside(script, in_background, has_limit, None if on_server else cwd)
            if reason:
                return reason
    for body in bodies:
        reason = look_inside(body, background, limited, None)
        if reason:
            return reason
    return None


def main():
    event = json.load(sys.stdin)
    tool_input = event.get("tool_input") or {}
    if event.get("tool_name") != "Bash":
        return
    reason = check(str(tool_input.get("command") or ""), background=tool_input.get("run_in_background") is True,
                   cwd=event.get("cwd") or os.getcwd())
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}))


if __name__ == "__main__":
    main()
