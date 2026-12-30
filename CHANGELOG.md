# Changelog

The notable changes to agent-veto, in the style of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Each version is a Git tag `vX.Y.Z`.

## [0.6.0] - 2026-12-30

Every AI gets a name and a job, writers can work over an API, and everyday merges can run a quicker test.

### Added

- `veto write <branch> --task-file <file>`: a writer that is an API or your own command makes the change on a
  branch, in a workspace of its own. The whole answer of an API writer is checked before anything is written.
- A lead (`[lead]`), and a `name` and a `role_prompt` for every writer and reviewer, which veto passes on;
  `--writer` and `--adviser` pick by number or name.
- `[policy]` switches for the steps of the workflow, and `[[rules]]` of your own for writers, reviewers or
  everyone.
- `fast_test` for everyday merges, and `skip_tests_for_docs` for changes of documentation alone (off unless
  you turn it on). `veto release` still passes only a `main` that passed the full `test`.
- `veto panel` sets up the lead, writers, reviewers, switches and rules, with drop-down lists for tool, model
  and effort.
- The READMEs show a setup that needs API keys and no AI coding tool.
- `python tests/run.py --fast` for a quick check, which GitHub Actions runs first, and `--jobs`.

### Changed

- `veto status` shows the lead and the rules that are on, and follows the switches.
- A version name of more than 120 characters is refused with a clear message.
- On Windows the tests run at most four files at once and at most four power cuts at once, so that they no
  longer starve each other on GitHub's computers.

## [0.5.0] - 2026-12-29

Native Windows: one repository for Windows, macOS and Linux.

### Added

- veto runs natively on Windows, in PowerShell or CMD with Git for Windows 2.29+ and Python 3.11+: no WSL
  and no separate build. There it locks its files the way Windows does, stops a test run or an adviser
  together with everything it started, finds AI tools installed as `.cmd` or `.exe` files (never one in the
  current folder), and keeps the hook of the door in LF line endings also where Git converts them.
- GitHub Actions runs the tests on Linux, macOS and Windows.
- The READMEs tell how to use veto on Windows, also how to set API keys there.

### Changed

- The skill (`SKILL.md`) is shorter and says what differs on Windows.
- Test commands and your own reviewer commands take no program from the project by way of `PATH`: on Windows,
  write a script of the project as `.\gradlew`, not `gradlew`.

## [0.4.0] - 2026-12-29

Bring your own AI, and see it all in your browser.

### Added

- `veto panel`: a page served by your own computer (`127.0.0.1`) that shows where the project stands, also
  in safe mode or with a broken settings file, and lets you choose who writes and who reviews. Saving keeps
  your test command and the other settings of the door, and the page cannot start, approve or release
  anything.
- Any AI can take part: `writers` and `advisers` may name any tool, your own command line (`command`) or,
  for reviewers, an OpenAI-compatible API (`api_base`, `model`, `api_key_env`), such as DeepSeek, Zhipu
  GLM, Qwen, Kimi, OpenRouter or a local Ollama.
- Outside Orca, `veto look` also asks OpenCode. A reviewer asked over an API gets the plan and, for code,
  the changes of the version.

### Changed

- `veto init` no longer needs `claude` or `codex`: it can also pick from OpenCode and from the agents of
  Orca.
- `veto look` never asks another tool than the one that the settings name, and `--next` moves on by the
  place in the list.
- The READMEs and the skill tell how to use every kind of AI, and how the lead starts writers.

### Security

- A key or password pasted into the settings is refused without being shown, the check of new commits knows
  more kinds of keys, and test runs do not see the variables that hold the reviewers' keys.

## [0.3.2] - 2026-12-29

### Changed

- Both READMEs open with what agent-veto does in plain words, and with one sentence that you send your AI to
  install it: in Orca (recommended), or in Claude Code, Codex or Antigravity.
- The terminal walkthrough, the settings and the command reference moved to the end; the long tutorial is
  folded away until you open it.
- The READMEs name Antigravity's skills folder, and show the `writers` and `advisers` parts to put into an
  existing project for a Claude-only or a Codex-only subscription.

## [0.3.1] - 2026-12-29

### Fixed

- Two tests failed on macOS. The one that pushes from another clone no longer relies on a setting that Git on
  macOS does not read when the repository's path has letters outside ASCII, and the one for temporary files no
  longer uses two names that are one file where upper and lower case are not told apart.

## [0.3.0] - 2026-12-29

Ready for others to use.

### Added

- README in English and Simplified Chinese: requirements and installation, a walkthrough from an empty
  folder to a released version (in a plain terminal or inside Orca, with only a Claude or only a Codex
  subscription), the owner's overrides, safe mode, uninstalling and the known limitations.
- This changelog.
- The tests run on Linux and macOS with GitHub Actions.
- `AGENT_VETO_RELEASES_URL` replaces the address that safe mode asks about newer versions; set to an
  empty string, it switches the check off.

### Changed

- Safe mode now looks for newer versions in the public repository,
  `https://github.com/Jasper598/agent-veto.git`.

## [0.2.0] - 2026-12-29

A second opinion, and releases by version.

### Added

- `veto look plan` and `veto look code`: a fresh AI looks at a version's plan or code with one command,
  and its answer is kept word for word. With `--feature`, each feature gets an adviser of its own;
  `--next` asks the next adviser about what was not answered. Inside Orca every adviser gets a workspace
  in the sidebar.
- `veto start` opens a version on the owner's word.
- `veto release` shows the owner what a version holds, and tags it only on their answer to that list.

### Changed

- `veto merge` takes nothing in while no version is open.
- `veto status` says where the version stands, what to do next and which adviser workspaces to remove.
- The skill (`SKILL.md`) uses the new commands, in fewer lines.

### Fixed

- veto's recorded times no longer go back when the computer's clock is set back.

## [0.1.0] - 2026-12-23

The locked main branch, and tests in batches.

### Added

- A Git `reference-transaction` hook that lets the main branch move only to commits veto approved.
- `veto merge`: finished branches are tested as one batch; those that pass get in, and the others are sent
  back with the reason. A branch that adds passwords or keys is refused.
- `veto allow`: the owner lets in their own work, or claims commits made outside, and their words are kept
  on record.
- `veto status`: how things stand and what to do next, for any new chat.
- `veto init` and `veto uninstall`, which list what they would change before they do it.
- Recovery after a power cut or an interrupted run: running the same command again puts things right.
- Safe mode: on a fault of its own, veto shuts the door, tells the owner and looks for updates; only the
  owner's word opens it again.
- The agent skill that the lead AI follows (`skills/agent-veto/SKILL.md`).

[0.6.0]: https://github.com/Jasper598/agent-veto/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Jasper598/agent-veto/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Jasper598/agent-veto/compare/v0.3.2...v0.4.0
[0.3.2]: https://github.com/Jasper598/agent-veto/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/Jasper598/agent-veto/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/Jasper598/agent-veto/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Jasper598/agent-veto/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Jasper598/agent-veto/releases/tag/v0.1.0
