[简体中文](README.zh-CN.md)

# agent-veto

**A safety gate on your project's `main` branch for AI coding agents.**

Let several AIs write code at the same time without worrying that half-finished work ends up in your
project. You say what you want in plain words, the AIs do the work, and only work that passes your tests
(or that you let in yourself) gets into `main`. You do not need to read code.

**Use whatever AI you have:** Claude, Codex (GPT), Gemini, DeepSeek, Zhipu GLM, Qwen, Kimi, models on your
own computer and more ([how](#use-any-ai-you-have)).

**Windows, macOS and Linux from one repository:** there is no separate Windows build and no need for WSL.
With Git 2.29+ (Git for Windows on Windows) and Python 3.11+, the very same `skills/agent-veto` folder
adapts by itself ([on Windows](#on-windows)).

The six rules:

1. **One AI leads, others write.** Your lead AI plans, hands out the work and reports to you. Other AIs
   write the code, each in its own separate workspace.
2. **Small changes are checked in batches.** They are searched for passwords and keys and tested
   together. A change that breaks something goes back to its writer; the ones that pass go into `main`.
3. **A second opinion, twice per version.** A brand-new AI that has seen none of the chats looks at the
   plan before work starts and at the code before release. It can only advise, and you may skip it.
4. **You decide what gets fixed.** You hear every point in plain words, and only what you pick is changed.
5. **`main` stays locked** (whatever your main branch is called) by a Git hook: a plain `git commit` or
   `git merge` on it is refused. Your own edits go in when you say so (`veto allow`).
6. **Nothing starts or is released without your yes.** If `veto` hits a fault of its own while changing
   things, it shuts the gate (safe mode) until you say to carry on.

agent-veto is instructions for your lead AI (a "skill"), a small Python script called `veto` and one Git
hook. It runs on your computer: there is no online service and no background service (the optional
[dashboard](#your-dashboard-veto-panel) runs only while you keep it open), and `veto` never pushes,
publishes or deploys anything. It is not a sandbox (your tests run AI-written code with your permissions),
not a build server, and no better than your tests. If your project has no tests yet, your lead AI tells you
so and makes writing them the first version.

## Easiest way to install and use it: tell your AI in one sentence

**You need:** Git 2.29+, Python 3.11+ (no other packages), Windows, macOS or Linux (on Windows: Git for
Windows, no WSL), and at least one AI coding tool that can write code, installed and signed in: Claude Code
(`claude`), Codex (`codex`), OpenCode (`opencode`) or any agent turned on in Orca. Another tool outside Orca
works through [its command line in the settings](#use-any-ai-you-have). No coding tool at all?
[API keys are enough](#no-coding-tool-api-keys-are-enough).

### Way 1 (recommended): in Orca, the best experience, with no terminal commands

1. In Orca, turn on Settings → Experimental → Orchestration and add your project.
2. Create a Bot to lead the project, and bind it to your repository.
3. Send it this one message:

```text
Install skills/agent-veto from https://github.com/Jasper598/agent-veto
and run veto init on this project (with python on Windows, python3 on macOS and Linux);
explain the proposed settings to me in plain words first, lock the main branch once I approve,
and manage this project by its six rules from now on.
```

Why Orca:

- **You see everything.** Every writer and every reviewer opens in its own workspace in the sidebar.
- **You decide with a click.** Questions arrive on Orca Items with answer buttons: no commands and no item
  numbers to copy.
- **No babysitting.** Writers and reviewers work in the background and wake your lead Bot when they are done.
- **Mix any AI that Orca runs.** For example, Antigravity (Gemini), Claude or Codex leads and reports in
  plain words, Claude writes the code in separate workspaces, and Codex (GPT) or DeepSeek (through
  OpenCode) gives the fresh-eyes review. With both Claude Code and Codex installed, `veto init` picks
  Claude to write and Codex to review first. One subscription is enough.

### Way 2 (also recommended): directly in Claude Code, Codex, Antigravity or OpenCode

Open your project in the tool you use and paste this:

```text
Copy skills/agent-veto from https://github.com/Jasper598/agent-veto into your skills folder (such as
$HOME/.claude/skills/agent-veto, or %USERPROFILE%\.claude\skills\agent-veto on Windows,
$HOME/.agents/skills/agent-veto, $HOME/.config/opencode/skills/agent-veto or, for Antigravity,
$HOME/.gemini/config/skills/agent-veto), run veto init on this project (with python on Windows,
python3 on macOS and Linux) to preview the settings, lock main only after I confirm, and from then on
follow its SKILL.md and run the veto commands yourself whenever I say "write the plan",
"ask for a review", "start", "merge" or "release".
```

Without Orca the rules are the same: your AI asks you in the chat and passes your exact words on.

### What daily use looks like for you

Once installed, you never have to type `veto` commands:

- **Approve the plan.** Say what you want; the lead writes the plan, has it reviewed and tells you every
  point. Change what you like, then say "start".
- **Pick the fixes.** When the code has been reviewed, choose which suggestions are worth fixing.
- **Approve the release.** Read the release list (test result, anything that came in after the review or
  without tests, anything still not fixed) and say yes.

## Your dashboard: `veto panel`

Tell your AI **"Open the agent-veto panel"**, or run it from a clone of this repository:
`python3 skills/agent-veto/scripts/veto.py -C "/path/to/your project" panel` on macOS and Linux,
`python skills/agent-veto/scripts/veto.py -C "C:\path\to\your project" panel` [on Windows](#on-windows).
A page opens in your browser, served by your own computer only (`127.0.0.1`), with nothing to install.

- **See where things stand:** whether `main` is locked, which version is open, what is waiting, which
  branches were sent back (with the end of their test output) and what to do next. It opens even in safe
  mode or with a broken settings file, and says what is wrong.
- **Set up your team.** Three kinds of AI, each under a name you choose: the **Lead coordinator**, who plans,
  hands out the work and checks it but writes no code; the **Writers**, who write it; and the **Reviewers**,
  who give the second opinions. Say in a few words what each one is good at or should watch for: veto sends
  that along with the tasks and looks, and `veto status` shows the lead its own part.
- **Pick from drop-down lists.** Tool, model and effort are lists of what is found on your computer and in
  Orca, with ready-made entries for DeepSeek, Zhipu GLM, Qwen, Kimi, OpenRouter and a local Ollama; type one
  in yourself where a list lacks it. The page says whether each key is set, never showing it.
- **Writers over an API.** A writer can be nothing but an API key: `veto write` sends it the task and the
  files you name, checks its answer and commits it on a branch of its own.
- **Your project's rules on one wall.** Turn the built-in steps on or off with a click (the look at the
  plan, the look at the code, the quick test on merge, no test run for documentation alone) and add or
  delete rules of your own, such as "Add no dependency without asking", for writers, reviewers or everyone.
  The test commands are shown but cannot be changed there, so a stray click cannot switch testing off.
- **Decisions stay in the chat.** The page has no button that starts a version, lets an untested change in
  or tags a release, so a stray click in a browser cannot get past the door.

Saving rewrites `.shared_agent/config.toml` with your team, the language of the advice, the switches and the
rules; the test commands and the other settings of the door stay as they were, but comments that you wrote
in the file are not kept. The next tasks and looks use the new choices.

Close it with `Ctrl+C` in its terminal, or ask your AI to. `--no-open` leaves the browser closed and
`--port` chooses the port.

## Quick daily merges, full check at release

Full tests can be slow, and running all of them for every small change wastes time. Two settings make daily
work quicker while a release is still checked in full:

- **`fast_test`:** a quicker command, such as your unit tests alone. `veto merge` then runs `setup` and
  `fast_test` instead of the full `test`.
- **`skip_tests_for_docs`:** off unless you turn it on. Changes of documentation alone (`*.md`, `docs/**`,
  `LICENSE`, `.gitignore`, or what your `docs_globs` names) then get in without a test run. Code, scripts,
  settings files and AI instructions such as `SKILL.md` or `CLAUDE.md` never count as documentation.

Whatever got in this way, `veto release` runs your full `test` on `main` before it tags anything, unless
exactly that `main` has passed it already. `veto merge` says which test each change got, and veto records
it.

> [!IMPORTANT]
> If merging into `main` puts your project live at once (a website or service that deploys from `main`),
> keep the full tests on every merge: give no `fast_test`, or set `use_fast_test_on_merge = false`, and leave
> `skip_tests_for_docs` off. There a merge *is* your release.

## Use any AI you have

Any AI agent or model that you have an account or an API key for can take part:

| How | Which AIs | Writes code | Reviews |
|-----|-----------|-------------|---------|
| In Orca | the agents turned on in Orca: Claude, Codex (GPT), Gemini through Antigravity, OpenCode and more | yes | yes |
| OpenCode | DeepSeek, Zhipu GLM, Qwen, Kimi, OpenRouter, a local model in Ollama and many more | yes | yes, and it can open any file of the project |
| Claude Code, Codex, Antigravity, or your own command line | Claude, GPT, Gemini, or whatever your command runs | yes | yes; Antigravity only inside Orca |
| An OpenAI-compatible API, no coding tool needed | DeepSeek, Zhipu GLM, Qwen, Kimi, OpenRouter, a local Ollama and others | yes, with `veto write`: it gets the task and the files you name | yes: it gets the plan and the code changes |

**Your keys never go into the settings file.** For an API, `api_key_env` holds only the *name* of an
environment variable, such as `DEEPSEEK_API_KEY` or `ZHIPUAI_API_KEY`; a local Ollama needs none. veto
refuses what looks like a pasted key, and keeps these variables away from your test runs.

As reviewers, OpenCode and an API differ: OpenCode can open any file of the project, also the ones that the
change did not touch, while an API reviewer cannot open files and gets just the plan and, for code, the
changes of the version (a very large diff is cut off).

Pick the AIs in the [dashboard](#your-dashboard-veto-panel), or write them into `.shared_agent/config.toml`
yourself: change only the `[[writers]]` and `[[advisers]]` tables and keep `base`, `setup` and `test` as
they are. Each table is one way to reach an AI: `agent` and `model`, or `command`, or
`api_base` with `model` and `api_key_env`. A table may also have a `name` and a `role_prompt`, which veto
passes on. The lead takes the first writer, or one whose name fits the task better
(`veto write --writer <number or name>` picks one); reviewers are asked in order. Model names change, so use
the ones that your account offers.

**DeepSeek:** OpenCode writes, DeepSeek reviews over its API. Connect DeepSeek in OpenCode once
(`opencode auth login`), and put your key in `DEEPSEEK_API_KEY` for the API.

```toml
[[writers]]
agent = "opencode"
model = "deepseek/deepseek-v4-pro"

[[advisers]]
agent = "api"
model = "deepseek-v4-pro"
api_base = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"
```

**Zhipu GLM:** OpenCode writes and reviews, and the API is the backup reviewer (`--next` asks it).

```toml
[[writers]]
agent = "opencode"
model = "zhipuai/glm-5.4"

[[advisers]]
agent = "opencode"
model = "zhipuai/glm-5.4"

[[advisers]]
agent = "api"
model = "glm-5.4"
api_base = "https://open.bigmodel.cn/api/paas/v4"
api_key_env = "ZHIPUAI_API_KEY"
```

**Your own command,** with a model on your own computer (Ollama) as the backup reviewer. Put your command in
place of `my-agent`. A reviewing command runs in a throwaway copy of your project, with your permissions:
it reads the question on standard input and prints its answer (or writes it to the file that
`$VETO_OUTPUT_FILE` names, `%VETO_OUTPUT_FILE%` [on Windows](#on-windows)). The question is UTF-8 text, and
the answer must be too. A writing command is run by `veto write` in a workspace of its own, with the task on
standard input, and commits its change there. Commands and APIs are asked from your computer, also inside
Orca.

```toml
[[writers]]
command = "my-agent write"

[[advisers]]
command = "my-agent review"

[[advisers]]
agent = "api"
model = "qwen3-coder"
api_base = "http://127.0.0.1:11434/v1"
```

### No coding tool? API keys are enough

Writers and reviewers can both be APIs, so nothing but API keys is needed. Save this as
`.shared_agent/config.toml` in your project, with your own test commands, and set `DEEPSEEK_API_KEY` and
`ZHIPUAI_API_KEY` ([on Windows](#on-windows), as below):

```toml
base = "main"                        # the branch that veto locks
test = ["npm test"]                  # your full tests: veto release always runs them
fast_test = ["npm run test:unit"]    # quicker tests for every merge (leave out to run test each time)
test_minutes = 10
language = "English"

[lead]                               # who leads: veto status shows this to whoever takes over
name = "Lead coordinator"
model = "deepseek-v4-pro"
api_base = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"
role_prompt = "Split the work into small tasks and report in short, plain words."

[[writers]]
name = "Main writer"
agent = "api"
model = "deepseek-v4-pro"
api_base = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"
role_prompt = "Make the smallest change that does the task, and test it."

[[advisers]]
name = "Second opinion"
agent = "api"
model = "glm-5.4"
api_base = "https://open.bigmodel.cn/api/paas/v4"
api_key_env = "ZHIPUAI_API_KEY"
role_prompt = "Look for bugs, missing tests and anything risky."

[policy]
skip_tests_for_docs = false          # true: changes of documentation alone get in without a test run
use_fast_test_on_merge = true        # veto merge runs fast_test, veto release runs test
require_plan_look = true
require_code_look = true

[[rules]]
text = "Add no third-party dependency without asking the owner."

[[rules]]
text = "Write code comments in English."
scope = "writers"
```

Then run veto yourself, or let any chat AI do it for you. Write the plan of the version in
`.shared_agent/plans/v0.1.0.md` and each writer's task in a file of its own, such as
`.shared_agent/tasks/subtract.md`:

```bash
veto init --yes                      # keeps your config.toml and locks main
veto look plan v0.1.0                # the second opinion reads the plan
veto start v0.1.0 --said "Yes, start v0.1.0"
veto write subtract --task-file .shared_agent/tasks/subtract.md --file calc.py
veto merge subtract
```

A writer over an API cannot open files: it gets the task, the list of the project's files and the files you
name with `--file`. veto checks its whole answer before it writes anything, and `veto merge` tests the
change like any other.

## One subscription is enough

One subscription is enough, and so is one API key that a tool such as OpenCode can use. Each reviewer (an
`adviser` in the settings) is a brand-new session or request: it has never seen the chat that planned or
wrote anything, it gets only what the script puts together (the plan, or the changes and facts about
them), and a reviewer that is a tool reads a throwaway copy of your project. So a writer and a reviewer
from the same company, even the same model, still work.

With only one of `claude` and `codex` installed, `veto init` already names only that one. If both are
installed but you pay for only one, choose it in the dashboard, ask your lead AI to use only that one, or
change these two parts of `.shared_agent/config.toml` yourself. **Leave the project's `base`, `setup` and
`test` settings as they are.**

Claude only:

```toml
[[writers]]
agent = "claude"
model = "claude-sonnet-5-6"
effort = "high"

[[advisers]]
agent = "claude"
model = "claude-opus-5-6"
effort = "high"
```

Codex only:

```toml
[[writers]]
agent = "codex"
model = "gpt-6.3-astra"
effort = "high"

[[advisers]]
agent = "codex"
model = "gpt-6.3-astra"
effort = "high"
```

These are the model names that `veto init` writes by default; if your CLI does not offer one, put in one
that it does.

## On Windows

The same repository runs natively in PowerShell or CMD, with no WSL and no separate download, and your AI
can do all of this for you. What differs from macOS and Linux:

- **Python is `python`** (or `py`). `python3` is often missing, or only a Microsoft Store placeholder that
  runs no Python.
- **Put paths in double quotes.** PowerShell, CMD and the macOS and Linux shells all take them.
- **`setup`, `test` and your `command` lines run under `cmd.exe`.** Variables are written `%VETO_PROMPT_FILE%`,
  in quotes, as the path may hold spaces. For a PowerShell script in your project, use
  `command = "powershell -NoProfile -File review.ps1"`; in the script the variable is `$env:VETO_PROMPT_FILE`.
  Add `-ExecutionPolicy Bypass` if Windows refuses to run scripts.
- **Have a reviewing command answer in UTF-8,** or Chinese and other non-English text comes out garbled. Run
  a Python one as `python -X utf8 review.py`. In a PowerShell one, read the question with
  `Get-Content -Raw -Encoding UTF8 -LiteralPath $env:VETO_PROMPT_FILE` and write the answer with
  `[IO.File]::WriteAllText($env:VETO_OUTPUT_FILE, $answer, [Text.UTF8Encoding]::new($false))`.
- **A project moved from WSL or Linux** keeps its settings: where `setup` or `test` in
  `.shared_agent/config.toml` say `python3`, write `python`.

**API keys** for a writer or reviewer that is asked over an API: `$env:DEEPSEEK_API_KEY = "..."` in PowerShell, or
`set "DEEPSEEK_API_KEY=..."` in CMD, lasts as long as that window. `setx DEEPSEEK_API_KEY "..."` keeps it for
new windows; open a new one, and restart your AI tool or Orca.

### Install by hand in PowerShell

<!-- windows: clone -->
```powershell
git clone https://github.com/Jasper598/agent-veto.git "$env:USERPROFILE\agent-veto"
```

So that your AI can act as the lead, copy the skill into its skills folder, and run veto from that copy.
The next two blocks use Claude Code's folder, `.claude\skills`. For another tool, write its folder there in
both: Codex `.agents\skills`, Antigravity `.gemini\config\skills`, OpenCode `.config\opencode\skills`. The
copy block must print `True`.

<!-- windows: copy -->
```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.claude\skills" | Out-Null
Copy-Item -LiteralPath "$env:USERPROFILE\agent-veto\skills\agent-veto" -Destination "$env:USERPROFILE\.claude\skills" -Recurse -Force -ErrorAction Stop
Test-Path -LiteralPath "$env:USERPROFILE\.claude\skills\agent-veto\scripts\veto.py"
```

Set up the short name `veto` (add the line to your PowerShell `$PROFILE` to keep it):

<!-- windows: helper -->
```powershell
function veto { python "$env:USERPROFILE\.claude\skills\agent-veto\scripts\veto.py" @args }
python --version
git --version
```

To update veto later: `git -C "$env:USERPROFILE\agent-veto" pull`, copy the skill again, and run
`veto init --yes` in each project.

Then go to your project's folder with `cd` and paste the next block. It shows what `veto init` proposes,
locks `main` and tries the lock with an empty commit (to read the proposal before anything changes, run the
first line on its own). That commit is tried only if the install worked and you are on the locked branch,
and it leaves your staged files alone (`git commit --only`). It must be refused by a line that starts with
`agent-veto:`.

<!-- windows: lock -->
```powershell
veto init
if ($LASTEXITCODE -eq 0) { veto init --yes }
if ($LASTEXITCODE -eq 0 -and (git branch --show-current) -eq (git config agent-veto.base)) {
    git commit --allow-empty --only -m "direct"
}
veto status
```

Look at the `test commands:` line that was printed. veto finds the tests of npm, pnpm, Yarn and Bun projects,
pytest, Cargo, Go and `make test`. If it says `none` or misses yours, change the `test` line in
`.shared_agent\config.toml`, for example to `test = ["python -m unittest discover -s tests"]`; without a test
command, changes go in untested. Write a script of your project as `.\gradlew`, not `gradlew`: when veto runs
the tests, Windows looks for no program in the current folder. Then make sure it really tests: make a throwaway
worktree (`git worktree add --detach ..\veto-check`), break something there on purpose, run the command in it
and watch it fail, then remove it (`git worktree remove --force ..\veto-check`).

For the dashboard, run `veto panel` in your project's folder, or, without the short name,
`python skills/agent-veto/scripts/veto.py -C "C:\path\to\your project" panel` from a clone of this
repository. `Ctrl+C` stops it.

## Your own changes, safe mode and uninstalling

In daily use you just tell your lead AI. The commands below use the short name `veto`, which is set up in
the [manual walkthrough](#manual-walkthrough-and-command-reference) (for PowerShell, in
[On Windows](#on-windows); the same lines work there).

### Letting in your own work

The door is locked for you too. You let your own work in with your word. **Pick only the one that
matches.** Keep your words in single quotes `'...'`: in double quotes, PowerShell and the macOS and Linux
shells read `$200` as a variable, and the amount is lost. Words with an apostrophe go in double quotes.
Windows PowerShell also loses a `"` inside your words, and CMD takes only double quotes.

Your uncommitted changes in the checkout of `main`:

```bash
veto allow --said 'Let my edit in'
```

A branch, let in without testing it:

```bash
veto allow subtract --said 'Let the branch subtract in without tests'
```

Commits that are on `main` without having come through the door:

```bash
veto allow --outside --said 'Those commits on main are mine, keep them'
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
does not move, not even with an approval, until you end safe mode. `veto panel` still opens, and
`veto status` says what happened, where `main` stands and whether there is a newer veto. For that, it
lists the version tags of
`https://github.com/Jasper598/agent-veto.git` and sends nothing about your project (set
`AGENT_VETO_RELEASES_URL` to an empty string, on Windows to a single space, to switch the check off). The
details stay in a log on your computer.

If there is a newer veto, update first. Then, on your word only:

```bash
veto init --yes --said 'I have read what happened, carry on'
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

In PowerShell: `Remove-Item -Recurse -Force .shared_agent`.

Or keep it, hidden from Git:

<!-- walkthrough: keep -->
```bash
printf '\n.shared_agent/\n' >> "$(git rev-parse --git-common-dir)/info/exclude"
git status
```

`git status` must not list `.shared_agent/`: check that before you run `git add`. The entry gets a line of
its own even if the file does not end with a new line, and from a linked worktree the command finds the
same file.

In PowerShell, in the project's main folder:

<!-- windows: keep -->
```powershell
Add-Content -LiteralPath "$PWD\.git\info\exclude" -Value "`n.shared_agent/"
git status
```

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

## Manual walkthrough and command reference

Nothing here is needed if your AI does the work. It is for reading what happens underneath, or for running
it yourself in a plain terminal. The tutorial is written for the macOS and Linux shell; for Windows see
[On Windows](#on-windows).

<details>
<summary><b>Step by step in a terminal: from an empty folder to a released version</b> (click to open)</summary>

You go through one full version by hand, so that you see every step. In daily use your lead AI runs
these commands for you. Paste the blocks one after another into the same terminal.

### Install by hand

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

For Antigravity:

```bash
mkdir -p ~/.gemini/config/skills && cp -R ~/agent-veto/skills/agent-veto ~/.gemini/config/skills/
```

For OpenCode (it also reads the Claude Code and Codex folders above):

```bash
mkdir -p ~/.config/opencode/skills && cp -R ~/agent-veto/skills/agent-veto ~/.config/opencode/skills/
```

The tool is run as `python3 "<path-to-skills>/agent-veto/scripts/veto.py" -C "<repo>" <command>`. Everything
below uses a short name for it. Paste this into your terminal (add it to `~/.bashrc` or `~/.zshrc` to
keep it). If your AI installed the skill already, point it at the `veto.py` in that skills folder.

<!-- walkthrough: helper -->
```bash
veto() { python3 "$HOME/agent-veto/skills/agent-veto/scripts/veto.py" "$@"; }
python3 --version
git --version
```

To update veto later: `git -C ~/agent-veto pull`, copy the skill again, and run `veto init --yes` in each
project.

Without `-C`, veto works on the repository you are in. From anywhere else, name it:
`veto -C "$HOME/demo" status`.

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
(either one, if you have both). With another AI, change the two tables as in
[Use any AI you have](#use-any-ai-you-have) and keep the rest.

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

A writer works in its own worktree. Here you make the change by hand; normally your lead AI starts a
writer (Claude Code, Codex, OpenCode or another) in that folder and gives it the task, with the writer
rules from [SKILL.md](skills/agent-veto/SKILL.md).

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

To remove veto from the demo again, see [Uninstalling](#uninstalling) above.

</details>

### In a plain terminal, or inside Orca

Both use the same commands and the same lock.

**In a plain terminal, without Orca.** You or your lead AI run the commands. Writers are any AI sessions
in their own worktrees. `veto look` runs the advisers itself and waits. Your decisions are passed with
`--said '<your exact words>'`.

**Inside Orca.** Turn on Settings → Experimental → Orchestration and add the project to Orca
(`orca repo add --path "$PWD"`, or in the app). The lead then works the same way, with Orca's own tools:

- Writers get their own workspaces in the sidebar. Work that is sent back goes to the same chat.
- `veto look` opens a sidebar workspace for every reviewer that is a tool, and returns at once; Orca wakes
  the lead when an answer is in. A reviewer with its own command or API is asked from your computer, and
  veto waits for it. If Orca does not know the repository, veto says so and runs the advisers in the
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

### Settings

`.shared_agent/config.toml`, which `veto init` writes from what it finds:

| Setting | Meaning |
|---------|---------|
| `base` | the branch the door protects |
| `setup` | commands run first in a fresh checkout, for example `["npm ci"]` (optional) |
| `test` | your full test commands, which a release always has to pass; with `[]`, every change is recorded as untested |
| `fast_test` | quicker commands that `veto merge` runs instead of `test` (optional, only with `test`); see [Quick daily merges](#quick-daily-merges-full-check-at-release) |
| `test_minutes` | time limit for one test run |
| `language` | the language the advisers write in |
| `writers`, `advisers` | one or more tables, each one way to reach an AI: `agent` and `model`, or `command`, or `api_base`, `model` and `api_key_env`; `effort`, `name` and `role_prompt` are optional. The lead uses the first writer unless another fits better, and advisers are asked in order. See [Use any AI you have](#use-any-ai-you-have) |
| `[lead]` | who leads: `veto status` shows its `name` and `role_prompt` to whoever takes over (optional) |
| `[policy]` | switches, each optional: `skip_tests_for_docs` (`false` unless set), `use_fast_test_on_merge`, `require_plan_look` and `require_code_look` (`true` unless set) |
| `[[rules]]` | a rule of the project: `text`, `scope` (`all`, `writers` or `advisers`) and `enabled`; told to writers and reviewers, and shown by `veto status` (optional) |
| `docs_globs` | what `skip_tests_for_docs` takes for documentation (optional; `*.md`, `docs/**`, `LICENSE`, `LICENSE.*`, `.gitignore`) |
| `secrets_ok` | files that may hold made-up keys for tests (optional) |
| `generated` | files left out of looks at the code (optional) |

With `claude` and `codex` both installed, `veto init` picks `claude` to write and both to advise; with
neither, it picks from OpenCode or from the agents of Orca. If you pay for only one of the two, see
[One subscription is enough](#one-subscription-is-enough).

If you opt in with `git config agent-veto.trustRemote refs/remotes/origin/main`, `main` may also
fast-forward to commits that remote already has.

### Commands

| Command | What it does |
|---------|--------------|
| `veto status` | The door, the open version, what waits or was sent back, adviser workspaces to remove and what to do next. Runs no tests |
| `veto panel [--port <n>] [--no-open]` | A page on this computer (`127.0.0.1`) that shows where the project stands, also in safe mode, and lets you set up the lead, writers, reviewers and the project's rules. `Ctrl+C` stops it; `--no-open` leaves the browser closed |
| `veto init` | List what installing would change; changes nothing |
| `veto init --yes` | Install, or update after you updated veto. In safe mode, add `--said '<words>'` or `--item <n>` to end it |
| `veto write <branch> --task-file <path> [--file <relpath>]... [--writer <number or name>]` | An API or `command` writer does a task on `<branch>`, in a workspace of its own; `--file` sends that file along. Needs an open version |
| `veto merge <branch> ...` | Check and test the branches as one batch (with `fast_test` where set), let in what passes, send back the rest. Without a branch: what is waiting. Needs an open version |
| `veto allow [<branch>] --said '<words>'` | Let in one thing without tests, on your word (or `--item <n>`) |
| `veto allow --outside --said '<words>'` | Claim commits that reached `main` from outside (or `--item <n>`) |
| `veto look plan <version>` | A fresh AI looks at the plan. `--next` asks the next adviser; `--adviser <number or name>` picks one; `--name '<title>'` names it in Orca |
| `veto look code <version>` | A fresh AI looks at the code. Also `--feature '<name>=<branch>,<branch>'`, once per feature |
| `veto start <version> --said '<words>'` | Open a version on your yes (or `--item <n>`). `--no-look` skips the look at the plan |
| `veto release <version>` | List what the version holds, running the full `test` unless `main` passed it already. `--no-look` skips the look at the code |
| `veto release <version> --said '<words>'` | Tag the version on your yes to that list (or `--item <n>`) |
| `veto uninstall` | List what would be removed |
| `veto uninstall --yes` | Remove it |

`-C "<repo>"` goes before the command. Options must be written out in full: `--y` is not `--yes`.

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

`python3 tests/run.py` (`python tests/run.py` on Windows) runs all tests: real Git and the real hook,
stand-in AI CLIs, no model calls. `python3 tests/run.py --fast` leaves out the slow files, for a check of a
few seconds on Linux or macOS and of a few minutes on Windows. On Windows at most four test files run at once;
a computer with more processors can take `python tests/run.py --jobs 8`. GitHub Actions runs both on Linux,
macOS and Windows. Changes are listed
in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
