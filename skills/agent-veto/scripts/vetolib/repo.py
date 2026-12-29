"""Every call to Git, and the few facts about a repository that all commands share."""

import contextlib
import functools
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

from vetolib import osutil, proc

MINIMUM_GIT = (2, 29)
LIST_PAUSES = (0.01, 0.02, 0.05, 0.1, 0.2)  # seconds before each new try of `git worktree list`


# For Git's work in our temporary checkouts. The project's own hooks expect installed dependencies and
# would mostly fail there; the main branch does not move in them, so they need no door. And all files
# have to be there, also when the owner checks out only some folders.
IN_TEMPORARY = ("-c", "core.hooksPath=/dev/null", "-c", "core.sparseCheckout=false")


class Attention(Exception):
    """Somebody has to act and no change is to blame. veto.py prints it and exits 2."""


class Unforeseen(Exception):
    """Something that cannot happen did: Git said it succeeded and the result is not there.

    Not an Attention: nobody can be told what to do about it.
    """


class GitError(Attention):
    """A Git command failed. `returncode` and `stderr` are what Git gave back."""

    def __init__(self, args, returncode, stderr, stdout=""):
        self.returncode = returncode
        self.stderr = stderr
        said = "\n".join(part.strip() for part in (stderr, stdout) if part.strip())
        super().__init__("git %s failed (exit %d):\n%s" % (" ".join(args), returncode, said))


class Worktree(NamedTuple):
    """One entry of `git worktree list`: its path, HEAD commit and branch (short name or None)."""

    path: Path
    head: "str | None"
    branch: "str | None"
    bare: bool = False

    @property
    def exists(self):
        """False when the folder is gone, for example because its disk is not attached."""
        return (self.path / ".git").exists()


def _environment():
    """A copy of the environment in which Git sees the repository we name and nothing else.

    veto may be started from a Git alias or hook, which passes GIT_DIR and friends on.
    """
    env = dict(os.environ)
    try:
        listed = subprocess.run(proc.command_line(["git", "rev-parse", "--local-env-vars"], env), env=env,
                                stdin=subprocess.DEVNULL, capture_output=True)
    except FileNotFoundError:
        raise Attention("git is not installed or not on PATH") from None
    for name in osutil.decode(listed.stdout).split():
        env.pop(name, None)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_EDITOR="true", LC_ALL="C", GIT_NO_REPLACE_OBJECTS="1")
    return env


class Repo:
    """A repository, found from any folder inside its main or a linked worktree.

    Attributes:
        root: Path of the main worktree.
        common: Path of the common Git directory, shared by all worktrees.
        base: name of the protected branch ("main"), or None when veto is not installed.
    """

    def __init__(self, path="."):
        """Raises Attention when `path` is not in a usable repository or Git is older than 2.29."""
        path = Path(path).resolve()
        if not path.is_dir():
            raise Attention("%s is not a directory" % path)
        self.root = path
        self.env = _environment()
        self._check_version()
        git_dir, common = (Path(os.path.realpath(path / line)) for line in
                           self.git("rev-parse", "--git-dir", "--git-common-dir").split("\n"))
        self.common = common
        first = self._list_worktrees()[0]
        if first.bare:
            raise Attention("%s is a bare repository; veto needs a main worktree" % common)
        self.root = first.path
        if git_dir == common:
            # Right also for submodules, where the list names the Git directory instead.
            top = self.git("rev-parse", "--show-toplevel", cwd=path, ok=False)
            if top.returncode == 0:
                self.root = Path(top.stdout.rstrip("\n"))
        configured = self.git("config", "--get", "agent-veto.base", ok=False)
        if configured.returncode not in (0, 1):
            raise GitError(("config", "--get", "agent-veto.base"), configured.returncode, configured.stderr)
        self.base = configured.stdout.rstrip("\n") or None
        # Neither Git's hooks nor anything they run is to see the keys of the advisers.
        from vetolib import config  # imported here: config imports this module
        self.env = osutil.without(self.env, config.named_key_variables(self))

    def _check_version(self):
        found = self.git("version")
        number = re.search(r"(\d+)\.(\d+)", found)
        if not number or (int(number[1]), int(number[2])) < MINIMUM_GIT:
            raise Attention("veto needs Git %d.%d or newer, found: %s" % (MINIMUM_GIT + (found,)))

    def git(self, *args, cwd=None, ok=True, input=None, env=None):
        """Run Git without a terminal and without the caller's GIT_DIR and the like.

        Args:
            args: the arguments after "git".
            cwd: folder to run in; the main worktree by default.
            ok: True means the command must succeed.
            input: text for standard input, which is closed otherwise.
            env: extra environment variables.

        Returns:
            With ok=True, standard output without its final newlines. With ok=False, a
            subprocess.CompletedProcess whose stdout and stderr are str, whatever the exit code.
            File names that are not UTF-8 survive the round trip (surrogateescape).

        Raises:
            GitError: the command failed and ok is True.
        """
        options = {"input": osutil.encode(input)} if input is not None else {"stdin": subprocess.DEVNULL}
        env = {**self.env, **(env or {})}
        done = subprocess.run(proc.command_line(["git", *args], env, cwd or self.root, self.root),
                              cwd=cwd or self.root, capture_output=True, env=env, **options)
        done.stdout, done.stderr = osutil.decode(done.stdout), osutil.decode(done.stderr)
        if not ok:
            return done
        if done.returncode:
            raise GitError(args, done.returncode, done.stderr, done.stdout)
        return done.stdout.rstrip("\n")

    @contextlib.contextmanager
    def stream(self, *args):
        """Context manager giving Git's standard output as a binary file, for long output.

        Read it to the end inside the block. Raises GitError on leaving the block if Git failed.
        """
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(proc.command_line(["git", *args], self.env, self.root), cwd=self.root,
                                       env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
            try:
                yield process.stdout
            except BaseException:
                process.kill()
                raise
            finally:
                process.stdout.close()
                process.wait()
            if process.returncode:
                errors.seek(0)
                raise GitError(args, process.returncode, osutil.decode(errors.read()))

    def rev(self, name):
        """The full id of the commit `name` points to, or None if there is no such commit.

        `name` is read as Git reads it ("x~1", a tag). For a branch name use branch_tip().
        """
        found = self.git("rev-parse", "-q", "--verify", name + "^{commit}", ok=False)
        return found.stdout.rstrip("\n") if found.returncode == 0 else None

    @functools.cached_property
    def ignorecase(self):
        """True where names that differ only in the case of their letters are one file, also a branch: on
        Windows, and where core.ignorecase says so, as Git sets it on such a file system."""
        found = self.git("config", "--bool", "core.ignorecase", ok=False)
        return osutil.WINDOWS or found.stdout.rstrip("\n") == "true"

    def branch_tip(self, name):
        """The commit of the local branch called exactly `name` ("login"), or None if there is none.

        Nothing else stands in for a branch: not "x~1", not a tag, not "refs/heads/x", and where the case of
        letters does not count not "Login" either. Only the base branch is found however it is spelled.
        """
        ref = "refs/heads/" + name
        found = self.git("show-ref", "--verify", "--hash", ref, ok=False)
        if found.returncode:
            return None
        if name != self.base and self.ignorecase and \
                ref not in self.git("for-each-ref", "--format=%(refname)", ref).split("\n"):
            return None  # found through the file of a branch that is spelled otherwise
        return found.stdout.rstrip("\n")

    def same_branch(self, spelled, branch):
        """True if a worktree whose HEAD names `spelled` (or None) has `branch` checked out. Where the case of
        letters does not count, "git checkout Login" leaves HEAD naming "Login" while the branch is "login"."""
        if spelled == branch:
            return spelled is not None
        return (spelled is not None and branch is not None and self.ignorecase
                and osutil.fold(spelled) == osutil.fold(branch) and self.branch_tip(spelled) is None)

    def is_ancestor(self, a, b):
        """True if commit `a` is `b` or one of its ancestors. Raises GitError if either is unknown."""
        done = self.git("merge-base", "--is-ancestor", a, b, ok=False)
        if done.returncode not in (0, 1):
            raise GitError(("merge-base", "--is-ancestor", a, b), done.returncode, done.stderr)
        return done.returncode == 0

    def _list_worktrees(self):
        listing = ("worktree", "list", "--porcelain")
        # It fails for a moment while another veto is removing its temporary checkout.
        for pause in LIST_PAUSES:
            done = self.git(*listing, ok=False)
            if done.returncode == 0:
                out = done.stdout.rstrip("\n")
                break
            time.sleep(pause)
        else:
            out = self.git(*listing)  # the last try: a failure that stays is reported
        found = []
        for block in out.split("\n\n"):
            fields = dict(line.partition(" ")[::2] for line in block.split("\n"))
            if "worktree" in fields:
                branch = fields.get("branch")
                found.append(Worktree(Path(fields["worktree"]), fields.get("HEAD"),
                                      branch[len("refs/heads/"):] if branch else None, "bare" in fields))
        return found

    def worktrees(self):
        """All worktrees as Worktree tuples, the main one first, including ones that are missing."""
        found = self._list_worktrees()
        found[0] = found[0]._replace(path=self.root)
        return found

    def home(self):
        """The path of the worktree that has the base branch checked out, or None.

        The path is given even if that folder is missing at the moment.
        """
        if self.base is None:
            return None
        worktrees = self.worktrees()
        found = (next((w for w in worktrees if w.branch == self.base), None)
                 or next((w for w in worktrees if self.same_branch(w.branch, self.base)), None))
        return found and found.path

    def fast_forward(self, old, new):
        """Move the base branch from commit `old` forward to commit `new`.

        In the worktree that has it checked out this is a fast-forward merge that refuses to
        overwrite anything of the owner's: edited, untracked or ignored files. When it is checked
        out nowhere, only the ref moves. The door (hooks/reference-transaction) still applies.

        Raises:
            Attention: the branch is no longer at `old`, `new` does not follow it, its worktree is
                missing, or Git refuses; the message carries the files Git names.
        """
        ref = "refs/heads/%s" % self.base
        if self.branch_tip(self.base) != old or not self.is_ancestor(old, new):
            raise Attention("cannot move %s: it is not at %s any more, or %s does not follow it"
                            % (self.base, old, new))
        home = self.home()
        if home is None:
            self.git("update-ref", "-m", "agent-veto", ref, new, old)
            return
        if not (home / ".git").exists():
            raise Attention("%s is checked out at %s, which is not there. Reconnect it, or remove "
                            "that worktree" % (self.base, home))
        head = self.git("symbolic-ref", "-q", "HEAD", cwd=home, ok=False).stdout.rstrip("\n")
        if head != ref and head.startswith("refs/heads/") and self.same_branch(head[11:], self.base):
            self.git("symbolic-ref", "HEAD", ref, cwd=home)  # or the merge would write the branch as HEAD spells it
        self.git("-c", "core.quotePath=false", "merge", "--quiet", "--no-stat", "--ff-only", "--no-squash",
                 "--no-overwrite-ignore", "--no-autostash", new, cwd=home)

    def left_by_merge(self, home):
        """Find the branch whose files a refused merge left in the checkout of the base branch.

        When the door refuses a fast-forward, Git has written the files and the index already, so
        they look like uncommitted work of the owner's. Changes nothing.

        Args:
            home: the worktree that has the base branch checked out, as home() gives it.

        Returns:
            (name, commit) of a local or remote-tracking branch ("login", "origin/login") whose
            commit is not in the base branch and whose files are exactly what the index holds. None
            if there is no such branch, if the index holds what HEAD does, while files are
            unmerged, or if `home` is None or missing.
        """
        if self.base is None or home is None or not (home / ".git").exists():
            return None
        base = self.branch_tip(self.base)
        if base is None or self.git("ls-files", "--unmerged", "-z", cwd=home):
            return None

        def index_holds(commit):
            args = ("diff-index", "--cached", "--quiet", "--ignore-submodules=none", commit, "--")
            done = self.git(*args, cwd=home, ok=False)
            if done.returncode not in (0, 1):
                raise GitError(args, done.returncode, done.stderr)
            return done.returncode == 0

        if index_holds("HEAD"):
            return None
        listed = self.git("for-each-ref", "--no-merged=" + base,
                          "--format=%(objectname)%00%(symref)%00%(refname)", "refs/heads", "refs/remotes")
        for line in filter(None, listed.split("\n")):
            commit, symref, ref = line.split("\0")
            if not symref and index_holds(commit):
                return ref.split("/", 2)[2], commit
        return None

    def combine(self, checkout, branch, commit):
        """Merge `commit` of `branch` into the detached HEAD of the temporary `checkout`.

        The merge commit is titled "<title of commit> (<branch>)". HEAD stays where it was if the
        commit is already in it.

        Returns:
            [] when merged. Otherwise the names of the conflicting files; the merge is undone.

        Raises:
            Attention: Git could not merge and there is no conflicting file, which is a matter
                of this computer (a broken setting, a hook, no identity), not of the change.
        """
        subject = self.git("log", "-1", "--no-show-signature", "--format=%s", commit)
        args = (*IN_TEMPORARY, "-c", "rerere.enabled=false", "merge", "--quiet", "--no-ff", "--no-verify",
                "--no-log", "-m", "%s (%s)" % (subject, branch), commit)
        done = self.git(*args, cwd=checkout, ok=False)
        if done.returncode == 0:
            return []
        unmerged = self.git(*IN_TEMPORARY, "diff", "--name-only", "--diff-filter=U", "-z", cwd=checkout)
        files = [name for name in unmerged.split("\0") if name]
        if not files:
            raise GitError(args, done.returncode, done.stderr, done.stdout)
        self.git(*IN_TEMPORARY, "merge", "--abort", cwd=checkout)
        return files
