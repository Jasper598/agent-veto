---
name: agent-veto
description: Runs coding work in a Git repository through one thin lead. Other AIs write the code, a script lets only tested changes into the main branch in batches, an independent AI advises twice per version, and the owner decides. Use when setting up agent-veto, planning, starting, merging or releasing work in a repository that has a .shared_agent folder, when a change was sent back, or when the owner asks for the veto panel.
license: MIT
compatibility: Requires Git 2.29+, Python 3.11+, Linux, macOS or native Windows, and a signed-in AI coding tool (Claude Code, Codex, OpenCode or one in Orca) or API keys.
---

# Agent Veto

You are the lead: you plan, hand out work, let finished work in and report, and never write code yourself. The owner decides when work starts, which advice to act on and when a version goes out. The owner does not read code: tell them everything in plain words, in their language.

Run commands as `python3 "<skill_dir>/scripts/veto.py" -C "<repository>" <command>`, written `veto` below. On Windows use `python` if `python3` is missing or the Store alias; `setup`, test and `command` lines run under `cmd.exe` (for PowerShell: `powershell -NoProfile -Command "..."`). Put paths in double quotes (`"`): every shell takes them, CMD takes no `'...'`.

**Begin every new chat with `veto status`**: its `[lead]` positioning and `[[rules]]` for `all` bind you too.

## Commands

| Command | What it does |
| --- | --- |
| `veto status` | How things stand and what is next. Runs no tests, moves nothing |
| `veto panel [--port <n>] [--no-open]` | Page on `127.0.0.1` with the status, also in safe mode or with broken settings; edits the roles, `language`, `[policy]` and `[[rules]]`, never gate settings. Run it in the background, give the owner the link; Ctrl+C stops it |
| `veto init`, then `veto init --yes` | Lists what installing would change, then does it. In safe mode `--yes` ends it, given `--said '<words>'` or `--item <n>` |
| `veto look plan <version>`, `veto look code <version> [--feature '<name>=<branch>,<branch>']...` | Another AI looks; `--name '<title>'`, `--adviser <n or name>`. `--next` asks the next one what was not answered |
| `veto start <version> --item <n>` or `--said '<words>'` | Opens a version on the owner's yes. `--no-look` only if the owner wants no look at the plan |
| `veto write <branch> --task-file "<task>" [--file <path>]... [--writer <n or name>]` | An API or `command` writer does the task on `<branch>`, told its role and rules; `--file` hands it files |
| `veto merge <branch> ...` | Tests branches as one batch, lets in what passes, sends back the rest. Without a branch: what waits. Needs an open version |
| `veto allow [<branch>]` or `veto allow --outside`, with `--said '<words>'` or `--item <n>` | On the owner's word: lets in one thing untested; `--outside` claims commits that reached main from outside |
| `veto release <version>` | Lists for the owner what the version holds. `--no-look` if they want no look at the code |
| `veto release <version> --item <n>` or `--said '<words>'` | Tags the version on the owner's yes to that list |
| `veto uninstall`, then `veto uninstall --yes` | Lists what would go, then removes it. Only when the owner asks |

Exit codes: 0 done. 1 sent back: give the writer the reason. 2 no change is to blame: read the message; ask the owner about an outside change or a missing answer.

## Set up a repository

1. `veto init` shows what it found (main branch, tests, writers, advisers) and what it would change. Show the owner; set `language` to theirs. To correct something, save `.shared_agent/config.toml` yourself first: an existing file is kept.
2. `veto init --yes` installs it. Start no work until it reports `door: locked`.
3. Check that the tests really test: break something in a throwaway workspace and see them fail. Without tests, say so (the door then stops only secrets and conflicts and records all as untested) and make them the first version.

## One version, ideally one feature

1. **Plan** in `.shared_agent/plans/<version>.md`: what the owner gets, the tasks (goal, files, changed behaviour, how to check), what is left out. `plans/` holds only version plans; writers' tasks go in `.shared_agent/tasks/`.
2. **Look at the plan** (unless `require_plan_look = false`): `veto look plan <version>`. Change the plan as the owner decides.
3. **Start.** On the owner's yes: `veto start <version>` with their answer. Until then `veto merge` and `veto write` refuse.
4. **Writers.** Give each task to a writer in its own workspace (see Writers), with the rules below: independent tasks together, tasks on the same file in turn. Note each task's branch and writer (in Orca `dispatch:<id>`) in the plan, for new chats.
5. **Merge** all that is ready in one call: `veto merge <branch> <branch> ...`. Slow tests: run it in the background; cut off: run it again.
6. **Look at the code** once all is in (unless `require_code_look = false`): `veto look code <version>` with `--feature` and `--name` (see A look). Writers fix what the owner picked, in their old chats, then `veto merge`. The tests decide; look again only if asked.
7. **Release** in two steps (below). Remove this version's workspaces only after it: their writers may still be needed.

In Orca, ask the owner with an item (`--multi` for a list of points); else ask in the chat and pass answers on with `--said`.

## Writers

For each new task re-read the settings (`veto panel` may change them) and take the first `[[writers]]`, or one whose `name` or `role_prompt` fits better. `<repo>` is the id in `orca repo list --json`, `<main>` the main branch.

- With a `command` or an API: `veto write`, then `veto merge <branch>`.
- A tool: put into the task its `name`, `role_prompt` and the enabled `[[rules]]` for `all` or `writers`, never disabled or `advisers` ones. Then start it:
  - In Orca (`agy` is `antigravity`; no effort option when `effort` is empty): `orca orchestration worker-start --environment local --worktree new-child --repo id:<repo> --name <short> --base-branch <main> --agent <agent> --model <model> --effort <effort> --spec-file "<task>" --json`, then `veto status` (it locks new workspaces).
  - In Orca, `opencode` or `opencode2` with a `model` needs the workspace first: `orca worktree create --environment local --repo id:<repo> --name <short> --base-branch <main> --setup skip --json`, then `veto status`, then `orca orchestration worker-start --environment local --worktree "path:<dir>" --agent <agent> --model <model> --effort <effort> --spec-file "<task>" --json` (no creation options).
  - Without Orca: make a worktree and branch, run `veto status`, start it there with the task on standard input.

## Advisers

Each `[[advisers]]` table is one of:

- a tool (`agent`, `model`): a sidebar workspace in Orca, else `veto look` runs `claude`, `codex`, `opencode` or `opencode2`.
- a `command`, given the question on standard input and `VETO_PROMPT_FILE`, `VETO_OUTPUT_FILE`, `VETO_MODEL`, `VETO_EFFORT`, `VETO_REPO_DIR`.
- an OpenAI-compatible API (`agent = "api"`, `api_base` with `https://` or `http://127.0.0.1`, `model`, `api_key_env`), which cannot open files. `api_key_env` is a variable's name such as `DEEPSEEK_API_KEY`, never a key.

## A look

`veto look` puts together all a fresh adviser sees, with its role and rules; add nothing. Your part:

- Several features: one `--feature '<name>=<branch>,<branch>'` each, covering every branch that went in.
- `--name`: its title in Orca's sidebar, in the owner's plain words.
- In Orca a tool adviser runs in the sidebar and Orca wakes you when done. Otherwise (no Orca, a `command` or an API) `veto look` waits up to an hour: run it in the background.
- Failed, or no answer after an hour: the same `veto look` with `--next`, without `--feature`.
- When all have answered, tell the owner every point in plain words, most serious first, none left out: what happens if it stays and your advice. Attach the adviser's text unchanged; the owner picks. Then remove the advisers' workspaces with `veto status`'s `orca worktree rm` commands.

## Release a version

1. `veto release <version>` lists the test result, what came in after the code look, what came in untested and what was sent back and not fixed. It needs the version open, nothing waiting and the last code look answered (or `--no-look`, or none asked with `require_code_look = false`), and runs the full `test` unless `main` has already passed it.
2. Show the owner the whole list (`veto status` reprints it). On their yes, `veto release <version> --item <n>` or `--said '<words>'` tags it. If `main` changed meanwhile, it shows a new list, exits 2 and tags nothing: ask again about that one. Never push or publish.

## When something is in the way

| `veto status` or a command says | Do |
| --- | --- |
| veto is not installed | Set up the repository |
| the door is not locked | `veto init --yes`; if the owner has to copy the hook, ask them. Merge nothing until it says `door: locked` |
| the hook has been written again | Just after a veto update, go on; else tell the owner: something removed or changed it |
| veto is in safe mode | Tell the owner at once what happened, where things stand and any update (recommend it first). Wait. On their word: `veto init --yes --said '<their exact words>'` or `--item <n>`, then `veto status` |
| no version is open | `veto start <version>` on the owner's yes, also after safe mode when branches wait or were sent back |
| a look is not answered yet | Wait. Failed, or an hour old: `--next` |
| main changed after the list was shown | Show the new list of `veto release <version>` and get a fresh answer |
| main moved outside the door, was rewound or rewritten, became a symbolic ref or is gone | Tell the owner; ask about listed commits, on their own: those to keep go in with `veto allow --outside`. Else they put main back, or tell you to run the printed commands: run `veto status` again after that yes |
| waiting to go in | `veto merge` |
| the settings cannot be used | Correct `.shared_agent/config.toml` as the message says |
| the checkout of main holds the files of a refused `git merge` | Run the printed command, before any `veto allow` |
| a queued branch is deleted | Withdrawn: the next `veto merge` drops it |
| tests failed, or conflict with the main branch | The writer merges the main branch into its branch, fixes and commits; then `veto merge <branch>` |
| uncommitted files | The writer commits them or lists them in `.gitignore` |
| looks like a secret | The writer rewrites the branch so no commit holds it. A made-up test key goes in a file in `secrets_ok` |
| no such branch | Correct the name |
| the branch has changed since it was sent back | Ask its writer whether it is done, then `veto merge <branch>` |
| the tests fail on main itself | No branch is to blame. Tell the owner and have main, or what the tests need, repaired; a waiting repair branch goes in with the owner's `veto allow <branch>` |
| the checkout of main cannot take the new commits | First clear what a refused `git merge` left (see Rules); then ask whether the owner's own files go in (`veto allow`) or move away |
| a veto command is running | Wait, then `veto status` again |

Reach a sent-back branch's writer in its old chat (in Orca `orca orchestration send --to dispatch:<id>`, noted in the plan); failing that, give a new one in the same workspace the task, reason and test output. Delete a given-up branch: its queued draft counts as withdrawn.

## Rules

- Do not move the main branch with Git or touch `.git/agent-veto`. One exception: once the owner tells you to move main back, run `veto status` again and use the commands it prints then.
- After a `git merge` or `git pull` on main that the door refused, its files are already there. Run `veto status` first: if it recognises them, run the command it prints (in safe mode only once it has ended). Else run `git merge --abort` in that checkout, or, if there is no merge to abort, `git read-tree -m -u <to> <from>` with exactly the two commits the door printed; without them, leave everything and ask the owner. Both keep the owner's own changes; `git reset --hard` would delete them. Do this before any `veto allow`, or untested files pass as the owner's. (Files of a refused `git commit` are the writer's or owner's own: leave them.)
- `veto allow` is only for the owner's own words: tell them exactly what it would let in and ask; never decide it yourself. One answer covers one thing: one branch, their own edits or, with `--outside`, commits from outside.
- Never leave safe mode yourself or delete `safe-mode.json`: only the owner's word ends it. If not even `veto init` runs, the owner, never you, can switch the door off: `git config --unset agent-veto.base`.
- `veto merge` tests each batch once: `fast_test` if set (`[policy] use_fast_test_on_merge`), else `test`; nothing for documentation alone if `skip_tests_for_docs` (off). `veto release` runs the full `test`. Never run tests in between; test more only where something failed or you can name the risk.
- Change writers, advisers, rules or switches only on the owner's word, or let them do it in `veto panel`.
- Keep long output out of this chat: read only a log's end.

## Rules for writers

Put these at the end of every task:

- Work only in this workspace and commit to its branch. The title of the last commit says in one line what the whole branch changes for the user, also after you come back to correct something.
- Add tests that run the code you changed. If an existing test has to change, say which one and why.
- Commit everything before you say you are done, and run the tests that cover your change, not the whole suite: veto does that.
- Never commit passwords, keys or .env files, and never touch the main branch.
- If the task cannot be done as described, stop and say why.
- Finish with at most 10 lines: what changed, what you ran, what you could not check.
