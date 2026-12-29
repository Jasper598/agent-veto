"""Is there a newer veto? One `git ls-remote` to the published address and nothing else (handbook 4.8)."""

import contextlib
import os
import re
import subprocess

import vetolib
from vetolib import proc

TIMEOUT = 10  # seconds
_RELEASE = re.compile(r"refs/tags/v([0-9]+)\.([0-9]+)\.([0-9]+)$", re.MULTILINE)  # no pre-releases


def advice():
    """What to tell the owner about updates, in whole sentences. Never raises.

    Asks the published address, if there is one, and waits for TIMEOUT seconds at most. The address is
    vetolib.RELEASES_URL, or AGENT_VETO_RELEASES_URL where that is set: set to nothing, there is none.
    """
    mine, url = vetolib.VERSION, os.environ.get("AGENT_VETO_RELEASES_URL", vetolib.RELEASES_URL).strip()
    if not url:
        return "There is no published place to look for updates yet. This is veto %s." % mine
    releases = _releases(url)
    if releases is None:
        return ("veto could not check for updates: %s did not answer within %d seconds or could not be "
                "read. This is veto %s." % (url, TIMEOUT, mine))
    newest = max(releases, default=())
    if newest > tuple(map(int, mine.split("."))):
        return ("There is an update: veto %d.%d.%d is out and this is veto %s. Updating first is "
                "recommended, because the fault may be fixed already. It is at %s." % (*newest, mine, url))
    return "veto %s is the newest version; there is no update." % mine


def _releases(url):
    """(major, minor, patch) of every release tag at `url`, or None if it could not be asked.

    No settings of Git are read, of the repository, the user or the system: they may hold
    credentials or send the question elsewhere. Nothing asks for a login.
    """
    env = {name: value for name, value in os.environ.items()
           if name == "GIT_EXEC_PATH" or not (name.startswith("GIT_") or name == "SSH_ASKPASS")}
    # GIT_DIR: no repository, wherever we are. HOME: no ~/.gitconfig and no ~/.netrc.
    env.update(GIT_DIR=os.devnull, HOME=os.devnull, XDG_CONFIG_HOME=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https:file")  # ssh would log in with a key
    # credential.helper=: some builds of Git, Apple's among them, bring one of their own.
    command = ["git", "-c", "credential.helper=", "ls-remote", "--tags", "--refs", url]
    try:
        # A group of its own: no terminal to ask on, and its helpers can be stopped with it.
        process = proc.popen(proc.command_line(command, env), contained=True, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    try:
        out, _ = process.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None
    finally:
        unfinished = process.returncode is None
        proc.kill_group(process)  # also a helper that Git left running, after it ended well too
        if unfinished:
            with contextlib.suppress(OSError, ValueError, subprocess.TimeoutExpired):
                process.communicate(timeout=TIMEOUT)  # what is left in the pipe, which is closed then
    if process.returncode:
        return None
    text = out.decode(errors="replace").replace("\r", "")  # a Windows Git, or what stands for one, ends CR LF
    return [tuple(map(int, found)) for found in _RELEASE.findall(text)]
