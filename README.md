# agent-veto

[简体中文](README.zh-CN.md)

Let AI agents write your code, and keep their untested work out of `main`.

agent-veto is for running coding work with AI agents. It is a skill (instructions for your lead AI), a
small Python script called `veto` and one Git hook. A lead AI plans and hands out tasks, other AIs write
the code, only changes that pass your tests (or that you let in on your own word) get into `main`, a
fresh AI gives its opinion twice per version, and you, the owner, decide. You do not need to read code.

It runs on your computer. There is no server and no background service, and `veto` never pushes,
publishes or deploys anything.

## The six rules

| # | Rule | Enforced by |
|---|------|-------------|
| 1 | **`main` is locked** (or whatever your main branch is called). It only moves forward, to a commit that veto approved on top of where it is now. A direct `git commit` or `git merge`, a rewind or a delete is refused. | Git's `reference-transaction` hook |
| 2 | **Changes go in as tested batches.** Finished branches are checked for secrets, merged together and tested once. If the tests fail, veto halves the batch until it finds the branch that breaks them, sends it back and lets the passing ones in. | `veto merge` |
| 3 | **A fresh AI looks twice per version:** at the plan before work starts, and at the code before release. It has not seen the authors' chats, and it cannot block anything. | `veto look`; `veto start` and `veto release` refuse to go on without the answer unless you say no look is needed |
| 4 | **You pick what gets fixed.** The lead tells you every point in plain words, and only what you pick is changed. | The lead, following [SKILL.md](skills/agent-veto/SKILL.md) |
| 5 | **A version starts and is released only on your yes.** `veto release` first shows you what the version holds, then tags it only on your answer to that list. | `veto start`, `veto release` |
| 6 | **If veto itself fails, it fails closed.** An error it did not foresee puts it into safe mode: nothing moves `main` until you say so. | `veto` and the hook |

If you opt in with `git config agent-veto.trustRemote refs/remotes/origin/main`, `main` may also
fast-forward to commits that remote already has.

**Who does what.** You decide. The *lead* (your AI chat, with the skill) plans, hands out tasks, runs
`veto` and reports, but writes no code. *Writers* (other AI sessions, each in its own Git worktree) write
the code. *Advisers* (brand-new AI sessions) review it.

**What it is not.** Not a sandbox (your tests run AI-written code with your permissions), not a CI
server, and no better than your tests.

## Requirements

- Git 2.29 or newer.
- Python 3.11 or newer. agent-veto uses only the standard library: no pip or npm packages.
- At least one of `claude` (Claude Code) or `codex` (Codex CLI), installed and signed in.
- macOS, Linux or WSL.
- Optional: Orca, to see writers and advisers as workspaces in its sidebar.

## Install

```bash
git clone https://github.com/Jasper598/agent-veto.git ~/agent-veto
```

So that your AI can act as the lead, copy the skill into its skills folder.

For Claude Code:

```bash
mkdir -p ~/.claude/skills && cp -R ~/agent-veto/skills/agent-veto ~/.claude/skills/
```

For Codex CLI:

```bash
mkdir -p ~/.agents/skills && cp -R ~/agent-veto/skills/agent-veto ~/.agents/skills/
```

The tool is run as `python3 <path-to-skills>/agent-veto/scripts/veto.py -C <repo> <command>`. Everything
below uses a short name for it. Paste this into your terminal (add it to `~/.bashrc` or `~/.zshrc` to
keep it):

<!-- walkthrough: helper -->
```bash
veto() { python3 "$HOME/agent-veto/skills/agent-veto/scripts/veto.py" "$@"; }
python3 --version
git --version
```

To update veto later: `git -C ~/agent-veto pull`, copy the skill again, and run `veto init --yes` in each
project.

Without `-C`, veto works on the repository you are in. From anywhere else, name it:
`veto -C ~/demo status`.

## Quickstart: from an empty folder to a released version

You go through one full version by hand, so that you see every step. In daily use your lead AI runs
these commands for you. Paste the blocks one after another into the same terminal.

### 1. A project with a first commit

`veto init` needs a branch with at least one commit. This makes a tiny Python calculator with one test.

<!-- walkthrough: project -->
```bash
mkdir demo && cd demo
git init -b main
git config user.name || git config user.name "Demo Owner"
git config user.email || git config user.email "owner@example.com"
printf 'def add(a, b):\n    return a + b\n' > calc.py
cat > test_calc.py <<'EOF'
import unittest

from calc import add


class AddTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
EOF
printf '__pycache__/\n' > .gitignore
git add -A
git commit -m "First commit: add() and its test"
```

### 2. Look first, then lock the door

<!-- walkthrough: preview -->
```bash
veto init
```

This changes nothing. It shows the branch it would protect, the test command it found, the settings it
would write to `.shared_agent/config.toml` and everything else it would change. It finds test commands
for npm, pnpm, Yarn and Bun projects, pytest, Cargo, Go and `make test`. This demo uses plain
`unittest`, so write the settings yourself. **Paste one of the next two blocks**, for the CLI you have
(either one, if you have both).

> [!IMPORTANT]
> **Replacing the whole file, as these two blocks do, is only for this calculator tutorial.** In an existing
> project, edit **only** the `[[writers]]` and `[[advisers]]` sections of `.shared_agent/config.toml`, and
> keep the project's `base`, `setup` and `test` settings as they are.

Claude only:

<!-- walkthrough: config claude -->
```bash
mkdir -p .shared_agent
cat > .shared_agent/config.toml <<'EOF'
base = "main"
setup = []
test = ["python3 -B -m unittest -q"]
test_minutes = 10
language = "English"

[[writers]]
agent = "claude"
model = "claude-sonnet-5-6"
effort = "high"

[[advisers]]
agent = "claude"
model = "claude-opus-5-6"
effort = "high"
EOF
```

Codex only:

<!-- walkthrough: config codex -->
```bash
mkdir -p .shared_agent
cat > .shared_agent/config.toml <<'EOF'
base = "main"
setup = []
test = ["python3 -B -m unittest -q"]
test_minutes = 10
language = "English"

[[writers]]
agent = "codex"
model = "gpt-6.3-astra"
effort = "high"

[[advisers]]
agent = "codex"
model = "gpt-6.3-astra"
effort = "high"
EOF
```

**One subscription is enough.** Each adviser is a brand-new session: it has never seen the chat that
planned or wrote anything, it gets only what the script puts together (the plan, or the changes and
facts about them), and it reads a throwaway copy of your project. So a writer and an adviser from the
same company, even the same model, still work. The model names are what `veto init` writes by default;
if your CLI does not offer one, put in one that it does.

Now install:

<!-- walkthrough: install -->
```bash
veto init --yes
```

It ends with `door: locked`. No tracked file is changed: veto keeps its settings in `.shared_agent/`,
hides `.shared_agent/` and `.worktrees/` with two lines in `.git/info/exclude`, installs the hook, sets
`git config agent-veto.base` and keeps its records in `.git/agent-veto/`. A `reference-transaction` hook
that you had already is renamed and still runs first.

### 3. Check the lock and the tests

Try to commit straight to `main`. An empty commit changes no file, so nothing is left behind.

<!-- walkthrough: lock -->
```bash
git commit --allow-empty -m "try the lock" || echo "refused: main is locked"
git status --short
```

You must see a line starting with `agent-veto:` and then `refused: main is locked`, and `git status`
prints nothing. If the commit goes through instead, the door is open: run `veto status`.

Then make sure the tests really test. A test command that passes without testing anything leaves small
changes unchecked, and veto cannot tell. Break the code in a throwaway worktree and watch the test fail:

<!-- walkthrough: tests -->
```bash
git worktree add --detach ../demo-check main
cd ../demo-check
printf 'def add(a, b):\n    return a - b\n' > calc.py
python3 -B -m unittest -q || echo "good: the test catches a broken change"
cd ../demo
git worktree remove --force ../demo-check
```

> After you make a new linked worktree in a project that has hooks per worktree (a relative
> `core.hooksPath`, as husky uses), or if you suspect Git was run around the hook, run `veto status`
> first. It puts missing hooks back and checks `main` against its record.

### 4. Plan, get a second opinion, start

`veto status` says what to do next. Write the plan of the version, then let a fresh AI look at it:

<!-- walkthrough: plan -->
```bash
veto status
mkdir -p .shared_agent/plans
cat > .shared_agent/plans/v0.1.0.md <<'EOF'
# v0.1.0: the calculator can subtract

- What you get: sub(a, b), next to add(a, b).
- Task (branch subtract): add sub() to calc.py and a test in test_sub.py.
- Existing behaviour that changes: none.
- Done when: all tests pass.
- Left out: everything else.
EOF
veto look plan v0.1.0
cat .shared_agent/looks/v0.1.0/plan-1.md
```

veto runs your CLI in a throwaway copy of the project and waits for the answer (up to an hour). The
answer is kept word for word. Read it, change the plan as you decide, then say yes:

<!-- walkthrough: start -->
```bash
veto start v0.1.0 --said "Yes, start v0.1.0"
```

`--said` takes your exact words, and veto writes them into its record.

### 5. A writer works on a branch, and veto lets it in

A writer works in its own worktree. Here you make the change by hand; normally you open `claude` or
`codex` in that folder and give it the task, with the writer rules from
[SKILL.md](skills/agent-veto/SKILL.md).

<!-- walkthrough: merge -->
```bash
git worktree add -b subtract ../demo-subtract main
cd ../demo-subtract
printf '\n\ndef sub(a, b):\n    return a - b\n' >> calc.py
cat > test_sub.py <<'EOF'
import unittest

from calc import sub


class SubTest(unittest.TestCase):
    def test_sub(self):
        self.assertEqual(sub(5, 3), 2)
EOF
git add -A
git commit -m "The calculator can subtract"
cd ../demo
veto merge subtract
```

`veto merge` tests the batch and answers `subtract: in`. Several finished branches go in one call:
`veto merge <branch> <branch>`. A branch that fails comes back with the reason and the test log: its
writer fixes it and commits, and you run `veto merge <branch>` again.

### 6. Your own tweak

Change something yourself on `main`, and let it in without tests:

<!-- walkthrough: allow -->
```bash
printf '\n# A tiny calculator.\n' >> calc.py
veto allow --said "Let my comment in calc.py go in"
```

### 7. Look at the code, then release

<!-- walkthrough: review -->
```bash
veto look code v0.1.0
cat .shared_agent/looks/v0.1.0/code-1.md
veto release v0.1.0
```

Without your answer, `veto release` only lists and tags nothing: the test result, what came in after the
look at the code, what came in without tests (your comment) and what was sent back and never fixed.
Because your comment was never tested, it first runs the full tests on `main`. Read the list, then:

<!-- walkthrough: release -->
```bash
veto release v0.1.0 --said "Yes, release v0.1.0"
git tag -l -n5
```

The annotated tag `v0.1.0` marks the release. Pushing and deploying stay yours. Remove the writer's
worktree:

<!-- walkthrough: cleanup -->
```bash
git worktree remove ../demo-subtract
git branch -d subtract
```

To remove veto from the demo again, see [Uninstalling](#uninstalling) below.

## In a plain terminal, or inside Orca

Both use the same commands and the same lock.

**In a plain terminal, without Orca.** You or your lead AI run the commands. Writers are any AI sessions
in their own worktrees. `veto look` runs the advisers itself and waits. Your decisions are passed with
`--said '<your exact words>'`.

**Inside Orca.**

1. Turn on Settings → Experimental → Orchestration.
2. Add the project to Orca: `orca repo add --path "$PWD"`, or in the app.
3. Tell an agent that has the skill what you want, for example "Set up agent-veto here and plan v0.1.0".

The lead then works the same way, with Orca's own tools:

- Writers get their own workspaces in the sidebar. Work that is sent back goes to the same chat.
- `veto look` opens a sidebar workspace for every adviser and returns at once; Orca wakes the lead when
  an answer is in. If Orca does not know the repository, veto says so and runs the advisers in the
  terminal instead.
- The lead asks you with an item, you answer there, and the lead passes your answer on with `--item <n>`.
  veto reads your words from Orca. One answer covers one thing.
- `veto status` prints the `orca worktree rm` commands for adviser workspaces that are finished.

For the next version, with an example branch `multiply`. `12` and `13` are only examples: **put your own
item numbers after `--item`**, those of the items you answered.

```bash
veto look plan v0.2.0 --name "Opinion on the v0.2.0 plan"
veto start v0.2.0 --item 12
# A writer now commits the multiplication change on the branch multiply. Let it into main before the
# look at the code: veto look code stops while nothing new is on main.
veto merge multiply
veto look code v0.2.0 --feature 'multiplication=multiply'
veto release v0.2.0
veto release v0.2.0 --item 13
```

With `--feature`, one adviser looks at each feature; every branch that went in has to belong to one. If
an adviser fails (no credit, an error) or has not answered after an hour,
`veto look plan <version> --next` or `veto look code <version> --next` asks the next adviser in your
settings about what is still open. Add `--no-look` to `veto start` or `veto release` only when you decide
that no look is needed.

## Settings

`.shared_agent/config.toml`, which `veto init` writes from what it finds:

| Setting | Meaning |
|---------|---------|
| `base` | the branch the door protects |
| `setup` | commands run first in a fresh checkout, for example `["npm ci"]` (optional) |
| `test` | your full test commands; with `[]`, every change is recorded as untested |
| `test_minutes` | time limit for one full test run |
| `language` | the language the advisers write in |
| `writers`, `advisers` | one or more tables with `agent` (`claude` or `codex`), `model` and `effort`; the lead uses the first writer, and advisers are asked in order |
| `secrets_ok` | files that may hold made-up keys for tests (optional) |
| `generated` | files left out of looks at the code (optional) |

With both CLIs installed, `veto init` picks `claude` to write and both to advise. If you pay for only one
of them, edit only the `[[writers]]` and `[[advisers]]` sections so that they name that one, as the blocks
in step 2 of the quickstart do. Keep your `base`, `setup` and `test`: pasting a whole block from there
would replace them.

## Overrides, safe mode and uninstalling

### Letting in your own work

The door is locked for you too. You let your own work in with your word. **Pick only the one that
matches:**

Your uncommitted changes in the checkout of `main`:

```bash
veto allow --said "Let my edit in"
```

A branch, let in without testing it:

```bash
veto allow subtract --said "Let the branch subtract in without tests"
```

Commits that are on `main` without having come through the door:

```bash
veto allow --outside --said "Those commits on main are mine, keep them"
```

For uncommitted changes, veto takes what you staged or, if nothing is staged, every changed or deleted
file that Git already tracks. New files are only listed; `git add` the ones that belong first.

One answer covers one thing. A possible password or key is pointed out, not blocked. What comes in this
way has not been tested; `veto release` tests it and names it.

### When a `git merge` or `git pull` on `main` is refused

The door refused it, but Git has already put the files into your folder. Do this **before** any
`veto allow`:

1. Run `veto status`. If it recognises the files, run the `git -C … read-tree -m -u …` command that it
   prints, exactly as printed.
2. If it does not, run `git merge --abort` in that folder. If Git says there is no merge to abort, run
   `git read-tree -m -u <to> <from>` with the two commits from the refusal, which reads
   `from <from> to <to>`.
3. If you do not have them, leave everything as it is and ask. Never use `git reset --hard`: it would
   delete your own uncommitted work.

A refused `git commit` is different: those files are your own, so leave them.

### Safe mode

If veto meets an error it did not foresee while changing things, it shuts the door and says so. `main`
does not move, not even with an approval, until you end safe mode. `veto status` says what happened,
where `main` stands and whether there is a newer veto. For that, it lists the version tags of
`https://github.com/Jasper598/agent-veto.git` and sends nothing about your project (set
`AGENT_VETO_RELEASES_URL` to an empty string to switch the check off). The details stay in a log on your
computer.

If there is a newer veto, update first. Then, on your word only:

```bash
veto init --yes --said "I have read what happened, carry on"
veto status
```

Inside Orca, `veto init --yes --item <n>` does the same. veto checks the door, its record, the queue, the
settings and `main` again, and stays in safe mode if any of them is wrong.

### Uninstalling

> [!WARNING]
> **After uninstalling, `.shared_agent/` is still on your disk, and Git no longer ignores it.** It holds
> your plans, the advisers' review texts and test logs. **Delete it, move it elsewhere or ignore it again
> before you run `git add`**, or these internal notes can end up in a commit and be pushed. The same goes
> for a `.worktrees/` folder, if you have one.

<!-- walkthrough: uninstall -->
```bash
veto uninstall
veto uninstall --yes
git status --short
```

`veto uninstall` lists what would be removed; with `--yes` it removes the hook (and puts back one you had
before), the `agent-veto.base` setting, the lines it added to `.git/info/exclude`, and its records in
`.git/agent-veto/`. The last command shows `?? .shared_agent/`: that is the folder the warning is about.

Delete it:

```bash
rm -rf .shared_agent
```

Or keep it, hidden from Git:

<!-- walkthrough: keep -->
```bash
printf '\n.shared_agent/\n' >> "$(git rev-parse --git-common-dir)/info/exclude"
git status
```

`git status` must not list `.shared_agent/`: check that before you run `git add`. The entry gets a line of
its own even if the file does not end with a new line, and from a linked worktree the command finds the
same file.

### Last resort: switching the lock off

> [!CAUTION]
> `git config --unset agent-veto.base` **switches the lock off completely**: Git then accepts any change
> to `main`. It is only for the owner, and only when not even `veto init` runs. Never let an AI do this
> on its own.

```bash
git config --unset agent-veto.base
```

To lock again, run `veto init --yes` (in safe mode, with `--said` or `--item`). Commits made in the
meantime are reported as coming from outside the door: claim them with `veto allow --outside`, or move
`main` back as `veto status` shows. In safe mode they have to be moved back first.

## Commands

| Command | What it does |
|---------|--------------|
| `veto status` | The door, the open version, what waits or was sent back, adviser workspaces to remove and what to do next. Runs no tests |
| `veto init` | List what installing would change; changes nothing |
| `veto init --yes` | Install, or update after you updated veto. In safe mode, add `--said '<words>'` or `--item <n>` to end it |
| `veto merge <branch> ...` | Check and test the branches as one batch, let in what passes, send back the rest. Without a branch: what is waiting. Needs an open version |
| `veto allow [<branch>] --said '<words>'` | Let in one thing without tests, on your word (or `--item <n>`) |
| `veto allow --outside --said '<words>'` | Claim commits that reached `main` from outside (or `--item <n>`) |
| `veto look plan <version>` | A fresh AI looks at the plan. `--next` asks the next adviser; `--name '<title>'` names it in Orca |
| `veto look code <version>` | A fresh AI looks at the code. Also `--feature '<name>=<branch>,<branch>'`, once per feature |
| `veto start <version> --said '<words>'` | Open a version on your yes (or `--item <n>`). `--no-look` skips the look at the plan |
| `veto release <version>` | List what the version holds, testing `main` if it was not tested yet. `--no-look` skips the look at the code |
| `veto release <version> --said '<words>'` | Tag the version on your yes to that list (or `--item <n>`) |
| `veto uninstall` | List what would be removed |
| `veto uninstall --yes` | Remove it |

`-C <repo>` goes before the command. Options must be written out in full: `--y` is not `--yes`.

| Exit code | Meaning |
|-----------|---------|
| `0` | Done |
| `1` | A change was sent back; the reasons are printed at the end |
| `2` | Somebody has to act, and no change is to blame: for example the door is not locked, the tests fail on `main` itself, an answer is missing, or veto itself failed (see [Safe mode](#safe-mode)) |

## Known limitations

1. **Everything rests on your tests.** In a project without tests, nothing checks a small change. A test
   command that reports success without testing anything looks fine to veto, so after installing, break
   something on purpose and watch it fail.
2. **A bug that the tests miss is only found at the look before release**, and later changes may already
   build on it. Keep versions small.
3. **If merging into `main` puts it live at once**, there is in effect no "before release" step. That has
   to be handled separately, for example by deploying from version tags.
4. **When two tasks change the same place**, the one that arrives second has to be redone.
5. **A flaky test can get the wrong branch sent back.** Hand it in again, unchanged.
6. **After a test timeout, programs that the tests started separately may keep running.** veto cannot
   stop those.
7. **The tests run AI-written code with your permissions**, just as if you ran it yourself.
8. **A few ways of changing `main` are not stopped when they happen** (switching hooks off, turning
   `main` into a symbolic ref, `git reflog delete --updateref`, `git branch -M` in a reftable repository).
   The next `veto` command notices them. Nothing local can stop someone who deliberately edits
   `.git/agent-veto/`.
9. **Advisers in Orca's sidebar can write files.** `main` is locked; remove their workspaces once you
   have read the answers (`veto status` prints the commands).
10. **Orca's orchestration has to be turned on first** (Settings → Experimental), and is still marked
    experimental.

## Development

`python3 tests/run.py` runs all tests: real Git and the real hook, stand-in AI CLIs, no model calls.
Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
