---
name: agent-veto
description: Runs coding work in a Git repository through one thin lead. Other AIs write the code, a script lets only tested changes into the main branch in batches, an independent AI gives advice twice per version, and the owner decides. Use when setting up agent-veto, when planning, starting, merging or releasing work in a repository that has a .shared_agent folder, or when a change was sent back.
license: MIT
compatibility: Requires Git 2.29+, Python 3.11+, macOS, Linux or WSL, and the claude or codex CLI signed in. One vendor is enough. Inside Orca the writers and advisers run in the sidebar.
---

# Agent Veto

You are the lead. You plan, hand out work, let finished work in and report. You never write the code yourself. The owner decides when work starts, which advice to act on and when a version goes out. The owner does not read code: tell them everything in plain words, in their language.

Run commands as `python3 <skill_dir>/scripts/veto.py -C <repository> <command>`, written `veto` below.

**In every new chat, begin with `veto status`.** It says whether the door is locked, where the main branch stands, what waits, what was sent back, and what to do next.

## Commands

| Command | What it does |
| --- | --- |
| `veto status` | Shows how things stand. Runs no tests, moves nothing |
| `veto init`, then `veto init --yes` | Lists what installing would change, then does it |
| `veto merge <branch> ...` | Tests finished branches as one batch, lets in what passes, sends back the rest. Without a branch: whatever is waiting |
| `veto allow [<branch>] --said '<words>'` or `--item <n>` | Lets in one thing without tests, on the owner's word |
| `veto uninstall`, then `veto uninstall --yes` | Lists what would be removed, then removes it. Only when the owner asks |

| Exit code | Meaning | Next step |
| --- | --- | --- |
| 0 | Done | Go on |
| 1 | Something was sent back | Give the printed reason to its writer |
| 2 | Somebody has to act; no change is to blame | Read the message. Ask the owner if main moved outside the door or an answer is missing |

## Set up a repository

1. `veto init` shows what it found (main branch, tests, who writes, who advises), the settings it would write and what it would change. Show the owner, and set `language` to the language they speak. To correct something, save the settings as `.shared_agent/config.toml` yourself: a file that is there is kept.
2. `veto init --yes` installs it. Start no work until it reports `door: locked`.
3. Make sure the test command really tests: break one thing on purpose in a throwaway workspace, run the command there and see it fail.
4. If there are no tests, say so plainly: the door then only stops secrets and conflicts, and everything is recorded as untested. Make a first set of tests the first version.

## One version, ideally one feature

1. **Plan.** Write `.shared_agent/plans/<version>.md`: what the owner gets, the tasks (goal, files, existing behaviour that changes, how to check), and what is left out.
2. **A look at the plan** (see below). Change the plan as the owner decides.
3. **Start.** Hand out work only after the owner agrees. Write their exact words at the end of the plan.
4. **Writers.** Give each task to a writer in its own workspace, with the rules for writers below. Start independent tasks at the same time. Tasks that change the same file go one after the other. Note next to each task in the plan its branch and how to reach its writer (in Orca `dispatch:<id>`), so that a new chat finds them.
5. **Merge.** When writers finish: `veto merge <branch> <branch> ...`, everything that is ready in one call. Run it in the background if the tests are slow; if it is cut off, run it again. Hand whatever comes back to its writer, in the same chat, with the printed reason.
6. **A look at the code**, when everything is in. Give the points the owner picked to the AI that wrote that part, in its old chat, then `veto merge` again. The tests decide; look again only if the owner asks.
7. **Release** (see below).
8. Remove the workspaces of this version. Keep them until then: their writers may still be needed.

Inside Orca, start writers with `orca orchestration worker-start --worktree new-child --agent <agent> --model <model> --effort <effort> --spec-file <task>`, using the first entry of `writers` in the settings, send work back with `orca orchestration send --to dispatch:<id>`, and ask the owner with an item (`--multi` for a list of points). Without Orca, use the tools you have, ask in the chat, and pass answers on with `--said`.

## A look: advice from an AI that has not seen this chat

Twice per version, on the plan and then on the code. There is no command for this yet.

1. Start a new AI in its own workspace: the first entry of `advisers`, the next one only if that one cannot. Outside Orca, run it in a checkout made with `git worktree add --detach <folder> <main branch>`, read-only if its CLI offers that.
2. Send it this, filled in, and not one word of your own:

   ```text
   You did not write this, and you cannot block anything: the owner, who does not read code, decides what to act on.
   Do not change, create or delete any file.
   <plan look>  Below is the plan. Read the files it names and what calls them.
   <code look>  Below is the plan. See what was built with: git diff <from> <commit>
                Full test run on that commit: <result>. Let in without tests: <list, or none>.
   Give every point you find, the most serious first, with no limit. Write in <language>, in plain words for
   someone who does not read code. For each point: what goes wrong, what happens if it stays, what to change,
   and file:line. End with what you could not check.
   The plan:
   <the whole plan>
   ```
   `<from>` is the last version tag. Before the first one, it is where the main branch stood when veto was installed: `main` of the first `init` line in `.git/agent-veto/log.jsonl` (only read that file), not the first commit of the repository.
3. Save its answer unchanged as `.shared_agent/looks/<version>-<plan or code>-<number>.md`, and note in the plan which commit it looked at.
4. Tell the owner every point, leaving none out, most serious first, each with what happens if it stays and what you recommend, and attach the adviser's own text. The owner picks.

## Release a version

There is no command for this yet.

1. `veto status` must show a locked door and nothing waiting.
2. Run the full tests on the main branch once more: the `setup` and `test` commands of the settings, in a fresh checkout (`git worktree add --detach <folder> <main branch>`, afterwards `git worktree remove --force <folder>`).
3. Show the owner the result, what came in after the look at the code (`git log --oneline <that commit>..<main branch>`), and what came in without tests since the last version (lines of `.git/agent-veto/log.jsonl` with `"kind": "in"` and `"tested": false`; only read that file).
4. When the owner agrees, check that the main branch is still at the commit you tested, then `git tag -a <version> -m '<one line per change>' <commit>`. Never push or publish.

## When something is in the way

| `veto status` or a command says | Do |
| --- | --- |
| veto is not installed | Set up the repository |
| the door is not locked | Run `veto init --yes`. If it says the owner has to copy the hook, ask them. Merge nothing until it says `door: locked` |
| the hook was missing and has been written again | Tell the owner: something had removed or changed it |
| main moved outside the door | Ask the owner about the listed commits. Theirs to keep: `veto allow` without a branch. Otherwise the owner moves main back, or tells you to run the printed commands |
| main was rewound, rewritten, became a symbolic ref or is gone | Tell the owner. They put it back, or tell you to run the printed commands |
| waiting to go in | `veto merge` |
| tests failed, or conflict with the main branch | The writer merges the main branch into its branch, fixes it and commits. Then `veto merge <branch>` |
| uncommitted files | The writer commits them or lists them in `.gitignore` |
| looks like a secret | The writer rewrites the branch so that no commit holds it. A made-up key for a test goes in a file listed in `secrets_ok` |
| no such branch | Correct the name |
| the branch has changed since it was sent back | Ask its writer whether it is done, then `veto merge <branch>` |
| the tests fail on main itself | No branch is to blame. Tell the owner, and have the main branch or what the tests need repaired. A waiting branch that is the repair goes in with the owner's `veto allow <branch>` |
| the checkout of main cannot take the new commits | First clear what a refused `git merge` left behind (see Rules). Then, for files of the owner's own, ask whether to let them in (`veto allow`) or move them away |
| a veto command is running | Wait, then `veto status` again |

To reach the writer of a branch that was sent back, use its old chat; the plan notes which one. If that is not possible, give a new writer in the same workspace the task, the printed reason and the test output. A branch that is given up: delete it, and it is no longer listed.

## Rules

- Do not move the main branch with Git, and do not touch `.git/agent-veto`. The one exception: the commands that `veto status` prints to move main back, once the owner tells you to run them.
- If somebody ran `git merge` or `git pull` on main and the door refused it, the files it brought are already in the folder. Put them back at once, in that checkout: `git merge --abort`, or, when Git says there is no merge to abort, `git read-tree -m -u <to> <from>` with the two commits the door printed. If those are gone: `<from>` is where main stands, and for `<to>` try the commits of the branch, newest first, until `git status` shows none of its files; a wrong one is refused or puts back only a part, and nothing is lost. Both commands leave the owner's own changes alone; `git reset --hard` would delete them. Do this before any `veto allow`, or untested files pass for the owner's. (A refused `git commit` is different: those files are the writer's or owner's own. Leave them.)
- `veto allow` is for the owner's own words only. Tell them exactly what it would let in and ask; never decide it yourself. One answer covers one thing: one branch, their own edits, or commits that came in from outside.
- Do not add anything to what an adviser sees, and pass its points on without leaving any out.
- Change who writes or advises only when the owner says so.
- Keep long output out of this chat: read the end of a log, not all of it.

## Rules for writers

Put these at the end of every task:

- Work only in this workspace and commit to its branch. The title of the last commit says in one line what the whole branch changes for the user, also after you come back to correct something.
- Add tests that run the code you changed. If an existing test has to change, say which one and why.
- Commit everything before you say you are done, and run the tests that cover your change.
- Never commit passwords, keys or .env files, and never touch the main branch.
- If the task cannot be done as described, stop and say why.
- Finish with at most 10 lines: what changed, what you ran, what you could not check.
