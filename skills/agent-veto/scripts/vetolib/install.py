"""veto init and veto uninstall (handbook 4.6).

Every change is written down in installed.json before it is made, and every step looks at what
is there first, so that a run that was cut off is finished by running it again.
"""

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from vetolib import config, door
from vetolib.repo import Attention, Repo
from vetolib.state import State, remove_temporary_files, replace_file

EXCLUDED = (".shared_agent/", ".worktrees/")
BEFORE = ".before-veto"


def run(repo, args):
    return (_init if args.command == "init" else _uninstall)(repo, args.yes)


# --- small helpers for the owner's files


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path, data):
    """Replace the owner's file `path` as a whole, through a symbolic link, keeping its mode."""
    path = Path(os.path.realpath(path))
    replace_file(path, data, path.stat().st_mode & 0o7777 if path.exists() else None)


def _local_base(repo):
    found = repo.git("config", "--local", "--get", "agent-veto.base", ok=False)
    return found.stdout.rstrip("\n") if found.returncode == 0 else None


def _before(place):
    return place.with_name(place.name + BEFORE)


def _exclude_file(repo):
    return repo.common / "info" / "exclude"


# --- what init finds


def _base_branch(repo):
    """The branch to protect: the one already chosen, or the most likely one."""
    if repo.base is not None:
        name = repo.base
    elif (repo.root / config.PATH).exists():
        name = config.load(repo).base
    else:
        remote = repo.git("symbolic-ref", "-q", "refs/remotes/origin/HEAD", ok=False).stdout.strip()
        current = repo.git("symbolic-ref", "-q", "--short", "HEAD", ok=False).stdout.strip()
        candidates = (remote.removeprefix("refs/remotes/origin/"), "main", "master", current)
        name = next((c for c in candidates if c and repo.rev("refs/heads/" + c)), None)
    if name is not None and repo.rev("refs/heads/" + name):
        return name
    if not repo.git("rev-list", "--max-count=1", "--all"):
        raise Attention("this repository has no commit yet. Make a first commit, then run veto init again.")
    if name is None:
        raise Attention("veto cannot tell which branch to protect. Check it out in %s, then run veto init "
                        "again." % repo.root)
    raise Attention("there is no branch %s, which is set as the main branch. Create it, or correct the "
                    "setting, then run veto init again." % name)


def _uses_pytest(root):
    if any((root / name).is_file() for name in ("pytest.ini", "conftest.py", "tests/conftest.py")):
        return True
    for name, mark in (("pyproject.toml", rb"\[tool\.pytest|[\"']pytest\b"), ("setup.cfg", rb"\[tool:pytest\]"),
                       ("tox.ini", rb"\[pytest\]")):
        if re.search(mark, _read(root / name) or b""):
            return True
    return False


def _detect_tests(root):
    """(setup, test) commands, for the few common kinds of project. [] and [] when unsure."""
    setup, test = [], []
    try:
        script = json.loads(_read(root / "package.json") or b"{}")["scripts"]["test"]
    except (ValueError, KeyError, TypeError):
        script = None
    if isinstance(script, str) and script.strip() and "Error: no test specified" not in script:
        managers = (("pnpm-lock.yaml", "pnpm install --frozen-lockfile", "pnpm test"),
                    ("yarn.lock", "yarn install --frozen-lockfile", "yarn test"),
                    ("bun.lock", "bun install --frozen-lockfile", "bun run test"),
                    ("bun.lockb", "bun install --frozen-lockfile", "bun run test"),
                    ("package-lock.json", "npm ci", "npm test"))
        install, command = next(((i, c) for lock, i, c in managers if (root / lock).is_file()),
                                ("npm install", "npm test"))
        setup.append(install)
        test.append(command)
    if _uses_pytest(root):
        test.append("python3 -m pytest -q")
    if (root / "Cargo.toml").is_file():
        test.append("cargo test")
    if (root / "go.mod").is_file():
        test.append("go test ./...")
    if any(re.search(rb"(?m)^test[ \t]*:(?![:=])", _read(root / name) or b"")
           for name in ("GNUmakefile", "makefile", "Makefile")):
        test.append("make test")
    return setup, test


def _new_settings(base, setup, test, clis):
    """The text of a new config.toml (handbook appendix A)."""
    def value(item):
        return json.dumps(item, ensure_ascii=False)

    writer = ("claude", "claude-sonnet-5-6") if "claude" in clis else ("codex", "gpt-6.3-astra")
    advisers = [a for a in (("codex", "gpt-6.3-astra"), ("claude", "claude-opus-5-6")) if a[0] in clis]
    lines = [
        "base = %s  # the branch the door protects" % value(base),
        'setup = %s  # run first in a fresh checkout, e.g. ["pnpm install --frozen-lockfile"]' % value(setup),
        "test = %s  # the full test, run once for each batch; [] records every entry as untested" % value(test),
        "test_minutes = 30",
        'language = "English"  # advice is written in this; the lead changes it to the language the owner speaks',
        'secrets_ok = []  # files that may hold fake keys, e.g. ["tests/fakes/**"]',
        'generated = ["*.lock", "package-lock.json", "pnpm-lock.yaml", "dist/**"]  # skipped in code advice',
    ]
    tables = [("writers", "Who writes code. The lead uses the first one; only the owner changes it.", [writer]),
              ("advisers", "Who gives advice, in order: the next one only when the one before cannot.", advisers)]
    for name, comment, entries in tables:
        lines += ["", "# " + comment]
        for agent, model in entries:
            lines += ["[[%s]]" % name, "agent = %s" % value(agent), "model = %s" % value(model),
                      'effort = "high"', ""]
        lines.pop()
    return "\n".join(lines) + "\n"


def _exclude_lines_for(repo, place):
    """The info/exclude patterns that keep a hook inside a worktree from looking like unsaved work."""
    real = Path(os.path.realpath(place.parent)) / place.name
    if real.is_relative_to(repo.common):
        return []
    inside = [w.path for w in repo.worktrees() if w.exists and real.is_relative_to(w.path)]
    if not inside:
        return []
    relative = real.relative_to(max(inside, key=lambda path: len(path.parts))).as_posix()
    pattern = "/" + re.sub(r"([\\*?\[\]])", r"\\\1", relative)
    return [pattern, pattern + BEFORE]


def _hook_action(repo, place):
    """What init does about one hook place: "none", "install", "update", "rename" or "owner"."""
    theirs = os.path.lexists(place) and not door.is_ours(place)
    if theirs and os.path.lexists(_before(place)):
        raise Attention("%s is a hook that is not veto's, and the name %s is taken too. Put the two "
                        "together or move one away, then run veto init again." % (place, _before(place)))
    if door._in_order(place):
        return "none"
    if not door.can_write(repo, place):
        return "owner"
    if theirs:
        return "rename" if door.can_write(repo, _before(place)) else "owner"
    return "update" if os.path.lexists(place) else "install"


@dataclass
class _Plan:
    base: str
    settings: str  # the whole text of config.toml
    write_settings: bool
    test: list
    clis: list
    hooks: list  # of (place, action)
    lines: list  # for info/exclude, those that are not there yet


def _plan(repo):
    """Look at the repository and decide what to do. Changes nothing."""
    clis = [name for name in ("claude", "codex") if shutil.which(name)]
    if not clis:
        raise Attention("neither the claude nor the codex command is installed. Install one of them and "
                        "sign in, then run veto init again.")
    base = _base_branch(repo)
    existing = _read(repo.root / config.PATH)
    if existing is None:
        setup, test = _detect_tests(repo.root)
        settings = _new_settings(base, setup, test, clis)
    else:
        loaded = config.load(repo)
        if loaded.base != base:
            raise Attention('%s: base is "%s" but the door protects "%s"' % (config.PATH, loaded.base, base))
        test, settings = loaded.test, existing.decode()
    places = door.hook_places(repo)
    hooks = [(place, _hook_action(repo, place)) for place in places]
    wanted = list(EXCLUDED)
    for place, action in hooks:
        if action != "owner" and door.can_write(repo, place):
            wanted += _exclude_lines_for(repo, place)
    present = {line.rstrip() for line in (_read(_exclude_file(repo)) or b"").split(b"\n")}
    lines = [line for line in dict.fromkeys(wanted) if os.fsencode(line) not in present]
    return _Plan(base, settings, existing is None, test, clis, hooks, lines)


def _by_hand(place):
    first = ""
    if os.path.lexists(place) and not door.is_ours(place):
        first = "rename the hook there to %s, then " % _before(place).name
    return ("veto does not write to %s (outside the repository or under version control). The owner has "
            "to %scopy %s there and make it executable (chmod +x)." % (place, first, door.HOOK_SOURCE))


def _show(repo, plan):
    print("Found:")
    print("  main branch: %s" % plan.base)
    print("  test commands: %s" % (", ".join(plan.test) or "none"))
    print("  installed CLIs: %s" % ", ".join(plan.clis))
    if not plan.test:
        print("\nThere is no test command. Without tests nothing checks a small change: only passwords and "
              "conflicts are looked at, and every entry is recorded as untested.")
    heading = "to be written to" if plan.write_settings else "already in, and kept as they are:"
    print("\nSettings %s %s\n" % (heading, config.PATH))
    print(plan.settings.rstrip("\n"))
    print("\nPlease check who writes and who gives advice. To change a setting, save the file yourself "
          "before --yes: a file that is there is kept.\n\nChanges:")
    if plan.write_settings:
        print("  write %s" % (repo.root / config.PATH))
    for line in plan.lines:
        print("  add the line %s to %s" % (line, _exclude_file(repo)))
    for place, action in plan.hooks:
        if action == "rename":
            print("  rename the hook %s to %s; veto's hook calls it first" % (place, _before(place).name))
        if action in ("install", "rename"):
            print("  install the hook %s" % place)
        elif action == "update":
            print("  update veto's hook %s" % place)
        elif action == "owner":
            print("  " + _by_hand(place))
    if _local_base(repo) != plan.base:
        print("  set git config agent-veto.base = %s" % plan.base)
    print("  keep veto's records in %s" % State(repo).dir)


def _record(repo, state, plan):
    """Write down what is about to be added. What was there before is not veto's to remove."""
    data = state.installed() or {}
    exclude = data.setdefault("exclude", {"lines": [], "newline": False, "created": False})
    folders = data.setdefault("folders", [])
    hooks = data.setdefault("hooks", {})

    def note_folders(path):
        for folder in path.parents:
            if not folder.exists() and str(folder) not in folders:
                folders.append(str(folder))

    if plan.lines:
        content = _read(_exclude_file(repo))
        exclude["created"] |= content is None
        exclude["newline"] |= bool(content) and not content.endswith(b"\n")
        exclude["lines"] += [line for line in plan.lines if line not in exclude["lines"]]
        note_folders(_exclude_file(repo))
    for place, action in plan.hooks:
        if action == "owner" or not door.can_write(repo, place):
            continue
        # "restore": uninstalling gives the place back to the hook that now has the name BEFORE.
        entry = hooks.setdefault(str(place), {"restore": False})
        if action == "rename" or action in ("none", "update") and os.path.lexists(_before(place)):
            entry["restore"] = True
        if action != "none":
            note_folders(place)
    if _local_base(repo) != plan.base:
        data["config_newline"] = (data.get("config_newline", False)
                                  or not (repo.common / "config").read_bytes().endswith(b"\n"))
    state.save_installed(data)


def _clear_temporary_files(repo, state):
    """Remove what a cut left beside the files that veto writes. Call while holding the lock."""
    places = door.hook_places(repo) + [Path(place) for place in (state.installed() or {}).get("hooks", {})]
    folders = {place.parent for place in places if door.can_write(repo, place)}
    written = (repo.root / config.PATH, _exclude_file(repo), repo.common / "config")
    remove_temporary_files(folders | {Path(os.path.realpath(path)).parent for path in written})


def _apply(repo, state, plan):
    _record(repo, state, plan)
    if plan.write_settings:
        _write(repo.root / config.PATH, plan.settings.encode())
        config.load(repo)
    if plan.lines:
        content = _read(_exclude_file(repo)) or b""
        if content and not content.endswith(b"\n"):
            content += b"\n"
        _write(_exclude_file(repo), content + b"".join(os.fsencode(line) + b"\n" for line in plan.lines))
    for place, action in plan.hooks:
        if action == "rename":
            os.rename(place, _before(place))
        if action in ("install", "update", "rename"):
            door.install_hook(place)
    if _local_base(repo) != plan.base:
        repo.git("config", "--local", "agent-veto.base", plan.base)


def _record_position(repo, state):
    """Note where the main branch stands, without silently accepting a change from outside."""
    if not any(entry.get("kind") in ("init", "in") for entry in state.entries()):
        state.append("init", main=repo.rev("refs/heads/" + repo.base))
        return
    healed = door.settle(repo, state)
    if healed:
        print("Recorded a move of %s to %s that had not been written down." % (repo.base, healed["main"][:12]))


def verify_door(repo, state):
    """Try the door from every place that has a hook; raise Attention unless all are locked."""
    open_places = []
    for place in door.hook_places(repo):
        if not door._in_order(place):
            open_places.append(_by_hand(place) if not door.can_write(repo, place)
                               else "%s is not veto's hook. Run veto init --yes again." % place)
    worktrees = repo.worktrees()
    # Read after listing: a checkout that another veto made in between is on record by now.
    temporary = set(state.checkout_paths())
    for worktree in worktrees:
        if not worktree.exists or worktree.path in temporary:
            continue
        try:
            locked = door.probe(repo, worktree.path)
        except (OSError, Attention):
            if worktree.exists:
                raise
            continue  # removed since it was listed
        if not locked:
            open_places.append("in %s the self-test was not refused: %s can be moved from there without "
                               "an approval." % (worktree.path, repo.base))
    if open_places:
        raise Attention("the door is not locked:\n%s\nThen run veto init --yes again."
                        % "\n".join("  " + text for text in open_places))


def _init(repo, yes):
    plan = _plan(repo)  # before anything is made, so that a refusal leaves nothing behind
    _show(repo, plan)
    if not yes:
        print("\nNothing was changed. Run veto init --yes to do this.")
        return 0
    with State(repo).lock():
        _clear_temporary_files(repo, State(repo))
        _apply(repo, State(repo), plan)
        repo = Repo(repo.root)  # it has a base branch now
        _record_position(repo, State(repo))
        verify_door(repo, State(repo))
    print("\ndoor: locked")
    return 0


# --- uninstall


def _unset_base(repo, newline_added):
    """Remove agent-veto.base, leaving .git/config byte for byte as it was where that can be."""
    path = repo.common / "config"
    content = path.read_bytes()
    # `git config --unset` keeps the section header when a comment precedes it, so the section that
    # holds nothing else is cut out by hand.
    alone = re.search(rb"^\[agent-veto\]\n\tbase = [^\n]*\n(?=\[|\Z)", content, re.MULTILINE)
    if alone:
        rest = content[:alone.start()] + content[alone.end():]
        if newline_added and alone.end() == len(content) and rest.endswith(b"\n"):
            rest = rest[:-1]
        _write(path, rest)
    repo.git("config", "--local", "--unset-all", "agent-veto.base", ok=False)


def _remove_lines(path, record):
    """Take the lines that init added out of info/exclude, each once."""
    content = _read(path)
    if content is None:
        return
    ends = content.endswith(b"\n")
    lines = content.split(b"\n")[:-1 if ends else None]
    taken = []
    for wanted in map(os.fsencode, record["lines"]):
        for number in reversed(range(len(lines))):
            if number not in taken and lines[number].rstrip(b"\r") == wanted:
                taken.append(number)
                break
    if not taken:
        return
    kept = [line for number, line in enumerate(lines) if number not in taken]
    rest = b"\n".join(kept) + (b"\n" if ends and kept else b"")
    # The newline that was added to the owner's last line goes only if nothing came after ours.
    if record["newline"] and min(taken) == len(kept) and rest.endswith(b"\n"):
        rest = rest[:-1]
    if record["created"] and not rest:
        path.unlink()
    else:
        _write(path, rest)


def _remove_folders(folders):
    for folder in sorted(map(Path, folders), key=lambda path: len(path.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def _removals(repo, state):
    """([(what it does, how)], [what is left for the owner to do]). Changes nothing."""
    data = state.installed() or {}
    recorded = data.get("hooks", {})
    places = door.hook_places(repo)
    places += [Path(place) for place in recorded if Path(place) not in places]
    steps, by_hand = [], []
    for place in places:
        before = _before(place)
        entry = recorded.get(str(place))
        ours = door.is_ours(place)
        # A place that is not on record counts only while our hook is in it (a door locked by hand).
        restore = (entry["restore"] if entry else ours) and os.path.lexists(before)
        if ours and not door.can_write(repo, place):
            by_hand.append("Remove %s yourself: veto does not write there. Other repositories may use it, "
                           "and without agent-veto.base it does nothing here." % place)
        elif restore and (ours or not os.path.lexists(place)):
            steps.append(("put the earlier hook back as %s" % place,
                          lambda place=place, before=before: os.replace(before, place)))
        elif ours:
            steps.append(("remove the hook %s" % place, place.unlink))
        elif restore:
            by_hand.append("%s is kept as it is: another hook stands at %s now." % (before, place))
    if _local_base(repo) is not None:
        steps.append(("remove git config agent-veto.base",
                      lambda: _unset_base(repo, data.get("config_newline", False))))
    exclude = data.get("exclude")
    if exclude and exclude["lines"]:
        steps.append(("remove from %s the lines: %s" % (_exclude_file(repo), " ".join(exclude["lines"])),
                      lambda: _remove_lines(_exclude_file(repo), exclude)))
    if data.get("folders"):
        steps.append(("remove the folders that were made for it, if empty",
                      lambda: _remove_folders(data["folders"])))
    if state.dir.exists():
        steps.append(("delete %s" % state.dir, lambda: shutil.rmtree(state.dir)))
    return steps, by_hand


def _not_let_in(repo, state):
    return [entry for entry in state.waiting()
            if repo.git("merge-base", "--is-ancestor", entry["commit"], "refs/heads/%s" % repo.base,
                        ok=False).returncode != 0]


def _uninstall(repo, yes):
    state = State(repo)
    steps, by_hand = _removals(repo, state)
    if not steps:
        print("veto is not installed in this repository.")
        return 0
    waiting = _not_let_in(repo, state)
    if waiting:
        print("Handed in and not let in yet (their branches stay as they are):")
        for entry in waiting:
            print("  %s at %s" % (entry["branch"], entry["commit"][:12]))
    if yes:
        with state.lock():
            _clear_temporary_files(repo, state)  # first: a folder that holds one is not empty
            steps, by_hand = _removals(repo, state)
            for text, step in steps:
                step()
                print("done: %s" % text)
    else:
        print("Uninstalling would:")
        for text, _ in steps:
            print("  " + text)
    for text in by_hand:
        print(text)
    shared = repo.root / ".shared_agent"
    if shared.is_dir():
        print("%s stays, with the settings, plans and advice. Delete it yourself if you do not want it." % shared)
    print("The three small unused objects of the self-test stay too; Git removes them in time.")
    if not yes:
        print("Nothing was changed. Run veto uninstall --yes to do this.")
    return 0
