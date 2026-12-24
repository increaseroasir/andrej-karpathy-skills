# Check your setup for wasted time and tokens

AI coding agents lose hours to a few repeated mistakes: searching a whole disk, waiting on a hung build, rerunning everything. This playbook helps you find them in your own setup and fix them.

**If you are a person:** paste this to your AI.

```
Read https://github.com/increaseroasir/andrej-karpathy-skills/blob/main/CHECK-YOURSELF.md
and follow it on this machine. Check only. Change nothing until I say yes.
```

**If you are the AI:** follow the steps below in order.

## Rules for the AI

1. Change nothing during the check. Do not install, restart, delete or edit anything until the owner says yes.
2. Mark every problem **FOUND**, **NOT FOUND** or **CAN'T CHECK**, with proof: a count, a date or command output. If you did not look, write CAN'T CHECK.
3. Keep private things private. Do not put chat text, commands, server names or keys in the report.
4. Read a script before you run it. All four here are short.

## Step 1: Check the logs

**Claude Code on Mac or Linux** (needs Python 3.9 or later). Clone into a temporary folder, read `tools/check_setup.py` and `tools/waste_guard.py`, then run the check:

```bash
git clone --depth 1 https://github.com/increaseroasir/andrej-karpathy-skills /tmp/karpathy-skills
```

```bash
python3 /tmp/karpathy-skills/tools/check_setup.py
```

It covers problems 1 to 5 in the table for the last 21 days. It only reads logs on this machine and sends nothing. Counts include helper agents, and commands that the hook already blocked.

**Any other tool** (Codex, Cursor and so on): the script cannot read those logs. Look for problems 1 to 5 in your own history. If you cannot read it, mark them CAN'T CHECK.

## Step 2: Check the rest by reading

The script does not cover problems 6 to 9. Look at the last few long sessions, your instruction files and your settings.

## The problems

"Tested" means the tool was replayed against real past mistakes or run on real machines. It does not mean anyone has measured how much time it saves. "Not tested" means the cause is known, but the fix has not been tried.

| # | Problem | How to spot it | Fix | Fix status |
|---|---|---|---|---|
| 1 | **Whole-disk searches.** `find /` or `grep -r x /` runs for minutes. | Script | Install the hook. Search the project folder instead. | Tested |
| 2 | **Hung image builds.** The build runs in the foreground with no time limit, so the chat waits on it. | Script | Install the hook. Run builds in the background with `timeout 900`. | Hook tested. Background build not tested. |
| 3 | **Refused commands.** One hook rewrites a command after auto mode has reviewed it, so auto mode refuses to run it. The AI then tries again. | Script. Then look in `settings.json` for a `PreToolUse` hook on `Bash` that returns `updatedInput`. | Turn off the rewriting hook, or do not use it together with auto mode. | Not tested |
| 4 | **Commands that hit the time limit.** | Script | Find out why the command was slow before you run it again. Give slow commands a limit and run them in the background. | Not tested |
| 5 | **Very long chats.** Every step reads the whole chat again, so each one costs more. | Script | Start a new chat for each new task, with a short handoff note. | Not tested |
| 6 | **Building on an unchecked machine.** Containers have no internet, or a program is missing, and you find out after a long wait. | Step 3 | Run `build_check.sh` before the first build on a machine. | Tested |
| 7 | **Rerunning everything.** One test fails and the whole suite runs again after every edit. | Count the full test runs per task. | Rerun only what failed, then do one full pass at the end. | Not tested |
| 8 | **Paying to test with a broken checker.** Paid AI test chats run before the code that grades them works. | Look for paid runs that were repeated because the grading was wrong. | Prove the grader on one saved good answer and one bad answer first. | Not tested |
| 9 | **Growing scope.** Extra features get added while finishing a task. | Compare what was asked with what was changed. | Agree on what "done" means first. List extras instead of building them. | Not tested |

## Step 3: Check a machine before you build on it

`tools/build_check.sh` checks the container engine, image registry, internet inside a container, required programs, free memory and free disk. It installs and downloads nothing. It starts a small temporary container from an image already on the machine, then removes it. Add `--no-container` to skip that part.

On this machine:

```bash
bash /tmp/karpathy-skills/tools/build_check.sh --need git
```

On a server, if the owner agrees:

```bash
ssh YOUR_SERVER 'bash -s' -- --need git < /tmp/karpathy-skills/tools/build_check.sh
```

Add `--image NAME` for the base image you need and `--need PROGRAM` for each required program.

### If containers have no internet

The server is online but containers are not. A common cause is a firewall such as `ufw`, which drops forwarded traffic by default. On Linux, this shows whether it is blocking containers:

```bash
sudo journalctl -k --since "1 hour ago" | grep "UFW BLOCK" | grep -E "IN=(podman|docker|br-)"
```

- **Smallest fix, no server change:** add `--network=host` to the build command. The check suggests this when a test container gets online that way. We tested it with a container, not with a full build. Build steps can then reach services on the server itself, so only do this with build files you trust.
- **Lasting fix, changes the firewall:** allow container traffic out, for example `sudo ufw route allow in on podman0 out on eth0`. Use your own interface names. Not tested here. Ask the owner first.

### If `catatonit` is missing

Podman needs it only for `podman run --init`. Leave out `--init`, or ask the owner before installing the `catatonit` package.

## Step 4: Report, then stop

```
| # | Problem | Result | Proof | Suggested fix | Fix status |
```

Put the most expensive problem first. End with one question: which fixes should I make? Then wait.

## Step 5: Install the fixes, only after a yes

These steps are for Claude Code on Mac or Linux.

1. Back up `~/.claude/settings.json`.
2. Copy the files:

   ```bash
   mkdir -p ~/.claude/hooks ~/.claude/scripts && cp /tmp/karpathy-skills/tools/waste_guard.py ~/.claude/hooks/ && cp /tmp/karpathy-skills/tools/build_check.sh ~/.claude/scripts/
   ```

3. Add this to the `PreToolUse` list in `~/.claude/settings.json`. Keep every hook that is already there.

   ```json
   {
     "hooks": {
       "PreToolUse": [
         {
           "matcher": "Bash",
           "hooks": [
             { "type": "command", "command": "python3 \"$HOME/.claude/hooks/waste_guard.py\"", "timeout": 5 }
           ]
         }
       ]
     }
   }
   ```

4. Prove it works. Ask the AI to run `false && find / -name x`. It must be blocked. `false` keeps the search from running if the hook is not active. Then run `ls` to see that normal commands still work.

To undo it, remove that entry from `settings.json`.

## What the hook does not catch

- `du -sh /`, `tree /` and other slow commands that are not `find`, `grep`, `rg`, `ag`, `fd` or `ls`.
- Searches started from Python or another language.
- Commands hidden behind variables, `make` or `npm` scripts.
- A script that was copied to a server by an earlier command and is run there later.
- Any command it cannot parse. It lets those through.

`find / -maxdepth 4` or less is allowed on purpose.

## What it can block by mistake

The hook reads scripts but does not run them. If a script contains an image build that would be skipped this time, the hook still blocks it. Run that script in the background with a time limit, as the message says.

## How this was tested

- **Replay:** about 16,000 different past commands from one person's machine went through the hook without being run. It blocked 42, not counting our own tests of the hook. We read all 42:
  - 32 were real whole-disk searches.
  - 6 were real image builds.
  - 2 ran a script that builds only if the image is missing.
  - 2 were false alarms: the script had a build in it, but that run skipped it.
- **Misses:** a separate text search of the same history found no other `find /`, `grep -r /` or image build that should have been blocked. It could not find the kinds listed above.
- **Machine check:** it ran on two Linux servers, one with Docker and one with Podman. It passed the first. On the second it found blocked container internet and a missing program.
- **Not tested:** other people's machines, Windows, and whether this saves time over weeks of use.

Run the tests yourself: `for t in tools/test_*.py; do python3 "$t"; done`
