[English](README.md)

# agent-veto

**让 AI 帮你写代码时，给主分支（`main`）装一道安检门。**

让好几个 AI 同时写代码，也不用担心半成品混进你的项目：你用大白话说想要什么，AI 去干活，只有通过你项目测试的改动（或你亲口放行的）才能进 `main`。你不需要看懂代码。

**手头有什么 AI 就用什么：** Claude、Codex（GPT）、Gemini、DeepSeek、智谱 GLM（智谱清言）、通义千问（Qwen）、Kimi、本机模型等等（[怎么接](#手头有什么-ai-就用什么)）。

**Windows、macOS、Linux 三大系统，一份仓库通用：** 不用分版下载，Windows 上也不用装 WSL。装好 Git 2.29+（Windows 上用 Git for Windows）和 Python 3.11+，同一个 `skills/agent-veto` 目录会自己适配（[Windows 上怎么用](#windows-上怎么用)）。

六条规矩：

1. **一个 AI 当头，别的 AI 写代码。** 项目负责人 AI 写计划、派活、向你汇报；代码由别的 AI 写，各在自己单独的工作区里。
2. **小改动合成一批检查。** 查密码和密钥，再合在一起测；弄坏东西的退回给写它的 AI，过关的进 `main`。
3. **每个版本请旁人看两次。** 新开一个没看过任何聊天记录的 AI，开工前看计划，发版前看代码。它只提意见；你说不用看也可以跳过。
4. **改哪几条由你定。** 每条意见都用大白话告诉你，只改你勾的。
5. **`main` 一直锁着**（主分支叫别的名字也一样），由 Git 钩子看门：直接在它上面 `git commit`、`git merge` 会被拒绝。你自己改的东西，你发话才放进去（`veto allow`）。
6. **开工和发版都要你点头。** `veto` 改东西时自己出了意外，就把门关死（安全模式），等你发话再继续。

agent-veto 由三样东西组成：给负责人 AI 看的说明书（技能）、一个叫 `veto` 的小 Python 脚本，和一个 Git 钩子。它只在你自己的电脑上运行：没有联网服务，也没有后台服务（可选的[可视化看板](#可视化看板veto-panel)只在你开着它的时候运行），`veto` 从不推送、发布或部署任何东西。它不是沙盒（测试会用你的权限运行 AI 写的代码），不是构建服务器，也不会比你的测试更可靠。项目还没有测试时，负责人 AI 会告诉你，并把补测试当作第一版。

## 最省事的装法和用法：对 AI 说一句话

**需要：** Git 2.29+、Python 3.11+（不用装任何别的包）、Windows / macOS / Linux（Windows 上用 Git for Windows，不用装 WSL），再加至少一个能写代码的 AI 工具（装好并登录）：Claude Code（`claude`）、Codex（`codex`）、OpenCode（`opencode`），或 Orca 里开启的任意 AI。不在 Orca 里又想用别的工具，可以[在设置里写它的命令行](#手头有什么-ai-就用什么)。一个编程工具都不想装？[有 API 密钥就够了](#没装编程工具有-api-密钥就够了)。

### 方法一（首推）：在 Orca 里用，体验最完整，一条命令都不用敲

1. 在 Orca 里打开 Settings → Experimental → Orchestration，把你的项目添加进去。
2. 新建一个当项目负责人的机器人（Bot），让它绑定你的仓库。
3. 把下面这一句话发给它：

```text
帮我从 https://github.com/Jasper598/agent-veto 安装 skills/agent-veto 技能，
并给当前项目运行 veto init（Windows 上用 python，macOS 和 Linux 上用 python3），
先把准备改的设置用大白话给我看一眼，等我点头再锁好主分支；
以后你就按它的六条规矩当这个项目的负责人。
```

为什么首推 Orca：

- **看得见。** 每个写代码的 AI 和每个提意见的 AI，都在侧边栏开自己的工作区。
- **点按钮就能拍板。** 问题出现在 Orca 事项里，带回答按钮：不用抄命令，也不用抄事项编号。
- **不用盯着。** 写代码和提意见的 AI 在后台干活，干完自动叫醒负责人机器人。
- **Orca 里的 AI 随便混着用。** 例如让 Antigravity（Gemini）、Claude 或 Codex 当负责人、用大白话向你汇报，让 Claude 在单独的工作区里写代码，请 Codex（GPT）或 DeepSeek（经 OpenCode）用全新的眼光提意见。Claude Code 和 Codex 都装了时，`veto init` 默认让 Claude 写代码、Codex 第一个提意见。只有一家会员也行。

### 方法二（同样推荐）：直接在 Claude Code、Codex、Antigravity、OpenCode 里用

用你常用的工具打开项目，把下面这句话贴给它：

```text
请把 https://github.com/Jasper598/agent-veto 里的 skills/agent-veto 复制到你的技能目录
（例如 $HOME/.claude/skills/agent-veto，Windows 上是 %USERPROFILE%\.claude\skills\agent-veto；
$HOME/.agents/skills/agent-veto、$HOME/.config/opencode/skills/agent-veto，
Antigravity 是 $HOME/.gemini/config/skills/agent-veto），
在当前项目运行 veto init（Windows 上用 python，macOS 和 Linux 上用 python3）让我先看设置，我确认后再锁主分支；
以后我说“写计划”“请人看”“开工”“合入”“发版”时，你照 SKILL.md 自己运行 veto 命令。
```

不用 Orca 时规矩一样：AI 在聊天里问你，再把你的原话传给 `veto`。

### 装好以后，你平时只要做三件事

一条 `veto` 命令都不用敲：

- **点头同意计划。** 说出你想要什么；负责人写计划、请人看过，把每条意见告诉你。想改就改，然后说“开工”。
- **挑要改的。** 代码看过以后，由你决定哪几条建议值得改。
- **点头发版。** 看过发版清单（测试结果、看完代码以后又进来的和没测就进来的东西、还没修好的），说可以。

## 可视化看板：`veto panel`

对你的 AI 说一句 **“打开 agent-veto 看板”**，或者在下载的本仓库里运行：macOS 和 Linux 上用 `python3 skills/agent-veto/scripts/veto.py -C "/path/to/your project" panel`，[Windows 上](#windows-上怎么用)用 `python skills/agent-veto/scripts/veto.py -C "C:\path\to\your project" panel`。浏览器里会打开一个页面，只由你自己的电脑提供（`127.0.0.1`），不用装任何东西。

- **一眼看清现状：** 主分支锁好没有、哪个版本开着、谁在排队、哪些分支被退回（连测试输出的末尾一起）、下一步做什么。安全模式或设置文件写坏了也照样打开，并告诉你哪里出了问题。
- **组一支队伍。** 三类角色，名字随你起：**总负责人（Lead Coordinator）**拆计划、派活、把关，不写代码；**写手（Writers）**写代码；**审阅顾问（Reviewers）**给第二意见。各写两句擅长什么、该盯什么：veto 会把它和任务、审阅材料一起发过去，负责人的那份由 `veto status` 显示给它看。
- **下拉菜单点选。** 工具、模型、强度都是下拉列表，列出你电脑和 Orca 里找到的，还备有 DeepSeek、智谱 GLM、千问、Kimi、OpenRouter 和本机 Ollama 的现成模板；列表里没有的可以手填。页面标明密钥设没设好（从不显示密钥本身）。
- **接口写手。** 写手可以只是一把 API 密钥：`veto write` 把任务和你指定的文件发给它，检查它的回答，再提交到它自己的分支上。
- **项目规矩墙。** 一键开关内置流程（看计划、看代码、合入时跑快测、纯文档免测），随手添加、删除你自己的规矩，例如“没经同意不加依赖”，可指定给写手、顾问或全部角色。测试命令只能看、不能改，点错了也关不掉测试。
- **拍板仍在聊天里。** 页面上没有开工、放行未测改动或打版本标签的按钮，在浏览器里点错也绕不过门锁。

保存会把队伍、意见语言、开关和规矩写进 `.shared_agent/config.toml`；测试命令和门锁的其他设置原样保留，但你在文件里手写的注释不保留。之后的任务和审阅按新设置来。

看完在它的终端里按 `Ctrl+C`，或让 AI 关掉它。`--no-open` 不自动开浏览器，`--port` 指定端口。

## 日常快测，发版全测

完整测试可能很慢，每个小改动都跑一遍太耗时间。两个设置让日常合入快起来，发版照样全量把关：

- **`fast_test`：** 一条更快的命令，比如只跑单元测试。`veto merge` 就跑 `setup` 和 `fast_test`，不跑完整的 `test`。
- **`skip_tests_for_docs`：** 默认关闭，要你自己打开。只改文档（`*.md`、`docs/**`、`LICENSE`、`.gitignore`，或你在 `docs_globs` 里写的）就不跑测试直接进门。代码、脚本、配置文件，以及 `SKILL.md`、`CLAUDE.md` 这类给 AI 的指令，从不算文档。

不管改动是怎么进来的，`veto release` 打标签之前都会对 `main` 跑完整的 `test`，除非这个 `main` 已经通过过它。`veto merge` 会说明每个改动跑的是哪种测试，veto 也记在账上。

> [!IMPORTANT]
> 如果一合进 `main` 就直接上线（网站或服务从 `main` 部署），请让每次合入都跑完整测试：不要写 `fast_test`，或设 `use_fast_test_on_merge = false`，并保持 `skip_tests_for_docs` 关闭。对这种项目，合入就是发版。

## 手头有什么 AI 就用什么

只要你有某个 AI 工具或模型的账号或 API 密钥，它就能上场：

| 接法 | 能用哪些 AI | 写代码 | 提意见 |
|------|-------------|--------|--------|
| 在 Orca 里 | Orca 里开启的工具：Claude、Codex（GPT）、Antigravity（Gemini）、OpenCode 等 | 可以 | 可以 |
| OpenCode | DeepSeek、智谱 GLM（智谱清言）、通义千问（Qwen）、Kimi、OpenRouter、本机 Ollama 等很多 | 可以 | 可以，项目里任何文件都能翻 |
| Claude Code、Codex、Antigravity，或你自己的命令行 | Claude、GPT、Gemini，或你的命令能跑的任何 AI | 可以 | 可以；Antigravity 只能在 Orca 里 |
| 兼容 OpenAI 的接口，不用装编程工具 | DeepSeek、智谱 GLM、千问、Kimi、OpenRouter、本机 Ollama 等 | 可以，用 `veto write`：收到任务和你指定的文件 | 可以：收到计划和代码改动 |

**密钥永远不写进设置文件。** 接口这种接法里，`api_key_env` 只写环境变量的*名字*，例如 `DEEPSEEK_API_KEY` 或 `ZHIPUAI_API_KEY`；本机 Ollama 不用密钥。看起来像密钥的内容 veto 直接拒收，跑测试时也不会把这些变量交给待测代码。

提意见时两者的区别：OpenCode 能打开项目里任何文件，包括这次没改的；直连接口打不开文件，只收到计划，看代码时再附上本版的代码改动（太大会截断）。

在[看板](#可视化看板veto-panel)里选，或者自己写 `.shared_agent/config.toml`：只改 `[[writers]]` 和 `[[advisers]]` 这几张表，`base`、`setup`、`test` 原样保留。每张表写一种接法：`agent` 加 `model`，或 `command`，或 `api_base` 加 `model` 和 `api_key_env`。表里还可以写 `name` 和 `role_prompt`，veto 会转告对方。负责人默认用第一张 writer 表，别的写手更合适时就换它（`veto write --writer <编号或名字>` 指定）；提意见按 adviser 表的顺序问。模型名会变，用你账号里有的。

**DeepSeek：** OpenCode 写代码，DeepSeek 接口提意见。先在 OpenCode 里接一次 DeepSeek（`opencode auth login`），再把密钥放进环境变量 `DEEPSEEK_API_KEY` 供接口用。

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

**智谱 GLM：** OpenCode 写代码和提意见，接口当备用（`--next` 时问它）。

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

**你自己的命令行，** 本机模型（Ollama）当备用。把 `my-agent` 换成你自己的命令。提意见的命令在项目的临时副本里、用你的权限运行：从标准输入读问题，把回答打印出来（或写进 `$VETO_OUTPUT_FILE` 指的文件，[Windows 上](#windows-上怎么用)写作 `%VETO_OUTPUT_FILE%`）。问题是 UTF-8 编码，回答也要用 UTF-8。写代码的命令由 `veto write` 在它自己的工作区里运行，任务从标准输入给它，改动也在那里提交。命令和接口这两种接法，在 Orca 里也由你的电脑直接问。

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

### 没装编程工具？有 API 密钥就够了

写手和顾问都可以走接口，所以只要有 API 密钥就够了。把下面的内容存成项目里的 `.shared_agent/config.toml`（测试命令换成你项目的），设好 `DEEPSEEK_API_KEY` 和 `ZHIPUAI_API_KEY`（[Windows 上](#windows-上怎么用)见下文）：

```toml
base = "main"                        # veto 要锁的分支
test = ["npm test"]                  # 完整测试：veto release 一定跑它
fast_test = ["npm run test:unit"]    # 每次合入跑的快测（删掉这行就每次都跑 test）
test_minutes = 10
language = "Simplified Chinese"

[lead]                               # 谁当负责人：veto status 会显示给接手的人
name = "总负责人"
model = "deepseek-v4-pro"
api_base = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"
role_prompt = "把活拆成小任务，用简短的大白话汇报。"

[[writers]]
name = "主力写手"
agent = "api"
model = "deepseek-v4-pro"
api_base = "https://api.deepseek.com"
api_key_env = "DEEPSEEK_API_KEY"
role_prompt = "只做任务需要的最小改动，并补上测试。"

[[advisers]]
name = "第二意见"
agent = "api"
model = "glm-5.4"
api_base = "https://open.bigmodel.cn/api/paas/v4"
api_key_env = "ZHIPUAI_API_KEY"
role_prompt = "找 bug、缺的测试和有风险的地方。"

[policy]
skip_tests_for_docs = false          # true：只改文档时不跑测试就进门
use_fast_test_on_merge = true        # veto merge 跑 fast_test，veto release 跑 test
require_plan_look = true
require_code_look = true

[[rules]]
text = "没经主人同意，不引入第三方依赖。"

[[rules]]
text = "代码注释用中文写。"
scope = "writers"
```

然后自己运行 veto，或者让任何一个聊天 AI 替你运行。先把这一版的计划写在 `.shared_agent/plans/v0.1.0.md`，每个写手的任务单独写一个文件，例如 `.shared_agent/tasks/subtract.md`：

```bash
veto init --yes                      # 保留你的 config.toml，锁好 main
veto look plan v0.1.0                # 顾问先看计划
veto start v0.1.0 --said "可以，开工 v0.1.0"
veto write subtract --task-file .shared_agent/tasks/subtract.md --file calc.py
veto merge subtract
```

接口写手打不开文件：它只收到任务、项目的文件清单，以及你用 `--file` 指定的文件。veto 先检查它的整份回答，再动手写文件；`veto merge` 照常测试这份改动。

## 只买了一家会员就够了

只买一家就够了；只有一个 API 密钥、能给 OpenCode 这类工具用，也行。每个提意见的 AI（设置里叫 `adviser`）都是全新开的会话或请求：它没看过谁做计划、谁写代码的聊天，只拿到脚本拼好的材料（计划，或者改动和相关事实）；用工具接的还能读项目的一份临时副本。所以写代码的和提意见的即使是同一家公司、同一个模型，也照样管用。

`claude` 和 `codex` 只装了一个时，`veto init` 本来就只写这一个。两个都装了、却只付一家的钱时，在看板里选它，让负责人 AI 只用这一家，或者自己改 `.shared_agent/config.toml` 里的下面两部分。**项目原有的 `base`、`setup`、`test` 原样保留。**

只有 Claude：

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

只有 Codex：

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

上面的模型名是 `veto init` 默认写的；你的命令行工具里没有，就换一个它有的。

## Windows 上怎么用

同一份仓库在原生 Windows 的 PowerShell 或 CMD 里直接能用：不用装 WSL，也不用另外下载别的版本；这些事你的 AI 都能替你做。和 macOS、Linux 不一样的地方：

- **Python 的命令是 `python`**（或 `py`）。`python3` 常常没有，或者只是 Microsoft Store 的占位程序，跑不了任何 Python。
- **路径用双引号括起来。** PowerShell、CMD 和 macOS、Linux 的终端都认。
- **`setup`、`test` 和你写的 `command` 由 `cmd.exe` 运行。** 变量写成 `%VETO_PROMPT_FILE%` 并加引号，因为路径里可能有空格。项目里的 PowerShell 脚本这样调用：`command = "powershell -NoProfile -File review.ps1"`，脚本里的变量是 `$env:VETO_PROMPT_FILE`；Windows 不让运行脚本时加 `-ExecutionPolicy Bypass`。
- **提意见的命令要用 UTF-8 回答**，否则中文会变成乱码。Python 脚本用 `python -X utf8 review.py` 运行；PowerShell 脚本用 `Get-Content -Raw -Encoding UTF8 -LiteralPath $env:VETO_PROMPT_FILE` 读问题，用 `[IO.File]::WriteAllText($env:VETO_OUTPUT_FILE, $answer, [Text.UTF8Encoding]::new($false))` 写回答。
- **从 WSL 或 Linux 搬过来的项目**保留原来的设置：`.shared_agent/config.toml` 的 `setup` 或 `test` 里写着 `python3` 的，改成 `python`。

**写手和顾问接口的 API 密钥：** PowerShell 里用 `$env:DEEPSEEK_API_KEY = "..."`，CMD 里用 `set "DEEPSEEK_API_KEY=..."`，只在当前窗口有效。`setx DEEPSEEK_API_KEY "..."` 对以后新开的窗口一直有效：新开一个终端，并重启你的 AI 工具或 Orca。

### 在 PowerShell 里手工安装

<!-- windows: clone -->
```powershell
git clone https://github.com/Jasper598/agent-veto.git "$env:USERPROFILE\agent-veto"
```

想让你的 AI 当负责人，就把技能复制到它的技能目录里，veto 也从这份副本运行。下面两段用的是 Claude Code 的 `.claude\skills`；用别的工具时，两段都换成它的目录：Codex 是 `.agents\skills`，Antigravity 是 `.gemini\config\skills`，OpenCode 是 `.config\opencode\skills`。复制那段最后必须打印 `True`。

<!-- windows: copy -->
```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.claude\skills" | Out-Null
Copy-Item -LiteralPath "$env:USERPROFILE\agent-veto\skills\agent-veto" -Destination "$env:USERPROFILE\.claude\skills" -Recurse -Force -ErrorAction Stop
Test-Path -LiteralPath "$env:USERPROFILE\.claude\skills\agent-veto\scripts\veto.py"
```

设置短名字 `veto`（想长期用，就把那一行写进 PowerShell 的 `$PROFILE`）：

<!-- windows: helper -->
```powershell
function veto { python "$env:USERPROFILE\.claude\skills\agent-veto\scripts\veto.py" @args }
python --version
git --version
```

以后更新 veto：`git -C "$env:USERPROFILE\agent-veto" pull`，再复制一次技能，然后在每个项目里运行 `veto init --yes`。

然后用 `cd` 进到你的项目文件夹，贴下面这一段：它先列出 `veto init` 打算怎么做，再锁 `main`，最后用一个空提交试锁（想先看清再动手，就先单独运行第一行）。只有安装成功、并且你正在被锁的分支上，才会尝试这个提交；它不会带上你暂存的文件（`git commit --only`），并且必须被拒绝，提示以 `agent-veto:` 开头。

<!-- windows: lock -->
```powershell
veto init
if ($LASTEXITCODE -eq 0) { veto init --yes }
if ($LASTEXITCODE -eq 0 -and (git branch --show-current) -eq (git config agent-veto.base)) {
    git commit --allow-empty --only -m "direct"
}
veto status
```

看一下打印出来的 `test commands:` 那一行。veto 认得出 npm、pnpm、Yarn、Bun 项目、pytest、Cargo、Go 和 `make test` 的测试。那里写着 `none` 或漏了你的测试时，改 `.shared_agent\config.toml` 里的 `test` 那一行，例如改成 `test = ["python -m unittest discover -s tests"]`；没有测试命令，改动不经测试就进门。项目里的脚本要写成 `.\gradlew` 而不是 `gradlew`：veto 运行测试时，Windows 不在当前文件夹里找程序。再确认它真的在测：建一个临时工作树（`git worktree add --detach ..\veto-check`），在里面故意改坏一处，运行这条命令，看它报错，然后删掉工作树（`git worktree remove --force ..\veto-check`）。

打开看板：在项目文件夹里运行 `veto panel`；没设短名字时，在下载的本仓库里运行 `python skills/agent-veto/scripts/veto.py -C "C:\path\to\your project" panel`。`Ctrl+C` 关闭。

## 自己放行、安全模式与卸载

平时直接告诉负责人 AI 就行。下面的命令用短名字 `veto`，它在[手工命令行演练](#手工命令行演练与命令参考)里设置（PowerShell 见 [Windows 上怎么用](#windows-上怎么用)，这些行照样能用）。

### 放行你自己的改动

门对你也是锁着的。你说一声，自己的改动就能进门。**下面三条，只挑符合你情况的那一条**。你的话用单引号 `'...'` 括起来：用双引号时，PowerShell 和 macOS、Linux 的终端会把 `$200` 当成变量，金额就丢了。话里有撇号（`'`）时改用双引号。在 Windows PowerShell 里，话里面的 `"` 也会丢；CMD 只认双引号。

主分支检出里还没提交的改动：

```bash
veto allow --said '把我改的放进去'
```

一个分支，不测就放进门：

```bash
veto allow subtract --said 'subtract 分支不测也放进去'
```

没走门就出现在主分支上的提交：

```bash
veto allow --outside --said '主分支上那几个提交是我的，留下'
```

放还没提交的改动时：`git add` 过的就只放这些；什么都没 `add`，就放所有改过和删掉的已跟踪文件。新文件只列出来，要进的先自己 `git add`。

一个回答只放一样东西。疑似密码或密钥只提醒，不拦。这样进来的内容没测过；`veto release` 会补测并在单子里点名。

### 主分支上的 `git merge` / `git pull` 被拦下时

门拒绝了它，但 Git 已经把文件写进了你的文件夹。**在任何 `veto allow` 之前**先收拾：

1. 运行 `veto status`。它认得出这些文件时，会打印一条 `git -C … read-tree -m -u …` 命令，原样照抄运行。
2. 认不出时，在那个文件夹里运行 `git merge --abort`。如果 Git 说没有可以中止的合并，就运行 `git read-tree -m -u <to> <from>`，这两个提交取自拒绝提示里的 `from <from> to <to>`。
3. 找不到这两个提交，就什么都别动，先问人。绝不要用 `git reset --hard`：它会删掉你自己没提交的改动。

被拒绝的 `git commit` 是另一回事：那些文件本来就是你自己的，留着。

### 安全模式

改东西的时候如果碰到没料到的错误，veto 会关门并告诉你。在你结束安全模式之前，主分支一步都不动，有放行条也不行。`veto panel` 照样能打开，`veto status` 会说明出了什么事、主分支停在哪、有没有新版本的 veto。查新版本时，它只向 `https://github.com/Jasper598/agent-veto.git` 列一下版本标签，不发送你项目的任何内容（把环境变量 `AGENT_VETO_RELEASES_URL` 设为空字符串可关掉这项检查，Windows 上设为一个空格）。详细记录只留在你电脑上。

有新版本就先更新。然后只在主人发话后退出：

```bash
veto init --yes --said '我看过出了什么事了，继续'
veto status
```

在 Orca 里可以用 `veto init --yes --item <编号>`。veto 会把门、记录、队伍、设置和主分支重新查一遍，有一样不对就继续留在安全模式。

### 卸载

> [!WARNING]
> **卸载以后，`.shared_agent/` 还留在硬盘上，而且 Git 不再忽略它了。** 里面有你的计划、提意见 AI 的原文和测试日志。**在运行 `git add` 之前，把它删掉、移走，或者重新让 Git 忽略它**，否则这些内部记录可能被提交并推送到网上。如果有 `.worktrees/` 文件夹，同样处理。

<!-- walkthrough: uninstall -->
```bash
veto uninstall
veto uninstall --yes
git status --short
```

`veto uninstall` 先列出要删什么；加 `--yes` 才动手：删掉钩子（原来有的钩子放回原处）、`agent-veto.base` 设置、它加进 `.git/info/exclude` 的那几行，以及 `.git/agent-veto/` 里的记录。最后一条命令会显示 `?? .shared_agent/`：上面提醒的就是它。

删掉：

```bash
rm -rf .shared_agent
```

PowerShell 里：`Remove-Item -Recurse -Force .shared_agent`。

或者留着，但让 Git 继续忽略它：

<!-- walkthrough: keep -->
```bash
printf '\n.shared_agent/\n' >> "$(git rev-parse --git-common-dir)/info/exclude"
git status
```

`git status` 里不应再出现 `.shared_agent/`：运行 `git add` 之前先确认这一点。即使那个文件末尾没有换行，新加的这一条也单独成行；在链接工作树里运行，找到的也是同一个文件。

PowerShell 里，在项目的主文件夹中运行：

<!-- windows: keep -->
```powershell
Add-Content -LiteralPath "$PWD\.git\info\exclude" -Value "`n.shared_agent/"
git status
```

### 最后手段：彻底撤掉门锁

> [!CAUTION]
> `git config --unset agent-veto.base` **会彻底解除门锁**：此后 Git 接受对主分支的任何改动。它只供主人在连 `veto init` 都跑不起来时应急使用，绝不要让 AI 自己运行。

```bash
git config --unset agent-veto.base
```

想重新锁门，运行 `veto init --yes`（在安全模式里要带 `--said` 或 `--item`）。门锁撤掉期间进来的提交会被当作“门外进来的”报告出来：用 `veto allow --outside` 认领，或者按 `veto status` 打印的办法把主分支退回去。在安全模式里，只能先退回去。

## 手工命令行演练与命令参考

让 AI 代劳的话，这部分什么都不用做。想看清底下发生了什么，或者想在普通终端里亲手运行，才需要看。这份演练是按 macOS 和 Linux 的终端写的；Windows 见 [Windows 上怎么用](#windows-上怎么用)。

<details>
<summary><b>手工逐步演练：从空文件夹到发布一个版本</b>（点开查看）</summary>

下面由你亲手走完一版，每一步都看得见。平时这些命令由负责人 AI 替你运行。把代码块按顺序一段一段贴进同一个终端。

### 手工安装

```bash
git clone https://github.com/Jasper598/agent-veto.git ~/agent-veto
```

想让你的 AI 当负责人，就把技能复制到它的技能目录里。

Claude Code：

```bash
mkdir -p ~/.claude/skills && cp -R ~/agent-veto/skills/agent-veto ~/.claude/skills/
```

Codex CLI：

```bash
mkdir -p ~/.agents/skills && cp -R ~/agent-veto/skills/agent-veto ~/.agents/skills/
```

Antigravity：

```bash
mkdir -p ~/.gemini/config/skills && cp -R ~/agent-veto/skills/agent-veto ~/.gemini/config/skills/
```

OpenCode（上面 Claude Code 和 Codex 的目录它也会读）：

```bash
mkdir -p ~/.config/opencode/skills && cp -R ~/agent-veto/skills/agent-veto ~/.config/opencode/skills/
```

这个工具的完整用法是 `python3 "<技能目录>/agent-veto/scripts/veto.py" -C "<仓库>" <命令>`。下面统一用一个短名字。把这段贴进终端（想长期用，就写进 `~/.bashrc` 或 `~/.zshrc`）。如果技能已经是你的 AI 装的，就指向那个技能目录里的 `veto.py`。

<!-- walkthrough: helper -->
```bash
veto() { python3 "$HOME/agent-veto/skills/agent-veto/scripts/veto.py" "$@"; }
python3 --version
git --version
```

以后更新 veto：`git -C ~/agent-veto pull`，再复制一次技能，然后在每个项目里运行 `veto init --yes`。

不带 `-C` 时，veto 处理你当前所在的仓库。在别处就指明仓库：`veto -C "$HOME/demo" status`。

### 1. 建一个带首次提交的项目

`veto init` 需要一个至少有一次提交的分支。下面做一个很小的 Python 计算器，带一个测试。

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
git commit -m "第一次提交：add() 和它的测试"
```

### 2. 先看清单，再锁门

<!-- walkthrough: preview -->
```bash
veto init
```

这一步什么都不改，只列出：要保护哪个分支、找到的测试命令、准备写进 `.shared_agent/config.toml` 的设置，以及还要改动的地方。它认得 npm、pnpm、Yarn、Bun 项目，pytest、Cargo、Go 和 `make test` 的测试命令。这个演示用的是最普通的 `unittest`，所以设置要自己写。**下面两段只贴一段**，你有哪个命令行工具就贴哪个（两个都有就随便选一个）。用别的 AI 时，照[手头有什么 AI 就用什么](#手头有什么-ai-就用什么)改那两张表，其余不动。

> [!IMPORTANT]
> **这两段是把整个设置文件换掉，只适合本教程里的计算器。** 已有的项目里，**只改** `.shared_agent/config.toml` 的 `[[writers]]` 和 `[[advisers]]` 两部分，项目原有的 `base`、`setup`、`test` 原样保留。

只有 Claude：

<!-- walkthrough: config claude -->
```bash
mkdir -p .shared_agent
cat > .shared_agent/config.toml <<'EOF'
base = "main"
setup = []
test = ["python3 -B -m unittest -q"]
test_minutes = 10
language = "Simplified Chinese"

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

只有 Codex：

<!-- walkthrough: config codex -->
```bash
mkdir -p .shared_agent
cat > .shared_agent/config.toml <<'EOF'
base = "main"
setup = []
test = ["python3 -B -m unittest -q"]
test_minutes = 10
language = "Simplified Chinese"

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

然后安装：

<!-- walkthrough: install -->
```bash
veto init --yes
```

最后应当出现 `door: locked`。任何受 Git 管理的文件都不会改：设置放在 `.shared_agent/`；在 `.git/info/exclude` 里加两行，把 `.shared_agent/` 和 `.worktrees/` 藏起来；装上钩子；设 `git config agent-veto.base`；记录放在 `.git/agent-veto/`。原来就有的 `reference-transaction` 钩子会改名保留，照样先执行。

### 3. 试锁，验测试

试着直接往主分支提交。空提交不改任何文件，所以什么都不会留下。

<!-- walkthrough: lock -->
```bash
git commit --allow-empty -m "try the lock" || echo "被拒绝了：主分支锁着"
git status --short
```

你应当看到一行以 `agent-veto:` 开头的提示，接着是“被拒绝了：主分支锁着”，并且 `git status` 什么都不输出。如果提交居然成功了，说明门没锁上：运行 `veto status`。

然后确认测试是真的在测。一个什么都没测却报“通过”的测试命令，会让小改动等于没人看，veto 发现不了。在一个用完就删的工作树里故意改坏代码，看着测试失败：

<!-- walkthrough: tests -->
```bash
git worktree add --detach ../demo-check main
cd ../demo-check
printf 'def add(a, b):\n    return a - b\n' > calc.py
python3 -B -m unittest -q || echo "很好：改坏了代码，测试能发现"
cd ../demo
git worktree remove --force ../demo-check
```

> 项目的钩子是按工作树分开的（`core.hooksPath` 是相对路径，例如用了 husky）时，新开链接工作树以后，或者你怀疑有人绕过钩子运行过 Git，先运行 `veto status`：它会补上缺失的钩子，并把主分支和记录核对一遍。

### 4. 写计划、听意见、开工

`veto status` 会告诉你下一步做什么。写好这一版的计划，再请一个新开的 AI 看一遍：

<!-- walkthrough: plan -->
```bash
veto status
mkdir -p .shared_agent/plans
cat > .shared_agent/plans/v0.1.0.md <<'EOF'
# v0.1.0：计算器学会减法

- 你能得到什么：在 add(a, b) 旁边多一个 sub(a, b)。
- 任务（分支 subtract）：在 calc.py 里加 sub()，在 test_sub.py 里加测试。
- 会改变的现有行为：没有。
- 怎么算做好：全部测试通过。
- 这一版不做：别的都不做。
EOF
veto look plan v0.1.0
cat .shared_agent/looks/v0.1.0/plan-1.md
```

veto 会在项目的临时副本里运行你的命令行工具，并等它回答（最长一小时）。回答一字不改地存下来。读完，按你的决定改计划，然后点头：

<!-- walkthrough: start -->
```bash
veto start v0.1.0 --said "可以，开工 v0.1.0"
```

`--said` 后面是你的原话，veto 会原样记进记录。

### 5. 写代码的在分支上干活，veto 放进门

写代码的 AI 在自己的工作树里写。这里由你手动改；平时是负责人 AI 在那个文件夹里启动一个写代码的 AI（Claude Code、Codex、OpenCode 或别的），把任务交给它，任务末尾附上 [SKILL.md](skills/agent-veto/SKILL.md) 里给写代码者的规矩。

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
git commit -m "计算器会做减法了"
cd ../demo
veto merge subtract
```

`veto merge` 测完这一批，回答 `subtract: in`（进门了）。几个写完的分支可以一次交：`veto merge <分支> <分支>`。没过的分支会被退回，并附上原因和测试日志：让写它的 AI 修好并提交，再运行 `veto merge <分支>`。

### 6. 你自己顺手改一处

自己在主分支上改点东西，不经测试放进门：

<!-- walkthrough: allow -->
```bash
printf '\n# 一个很小的计算器。\n' >> calc.py
veto allow --said "把我在 calc.py 里加的注释放进去"
```

### 7. 看代码，然后发版

<!-- walkthrough: review -->
```bash
veto look code v0.1.0
cat .shared_agent/looks/v0.1.0/code-1.md
veto release v0.1.0
```

不带你的回答时，`veto release` 只列单子、不打标签：测试结果、看完代码以后又进来的东西、没测就进来的东西（你的那行注释）、退回后一直没修的。因为注释没测过，它会先在主分支上跑一遍完整测试。看过单子，再点头：

<!-- walkthrough: release -->
```bash
veto release v0.1.0 --said "可以，发布 v0.1.0"
git tag -l -n5
```

带说明的标签 `v0.1.0` 就是这次发布。推送和部署仍由你自己来。删掉写代码用的工作树：

<!-- walkthrough: cleanup -->
```bash
git worktree remove ../demo-subtract
git branch -d subtract
```

想把演示项目里的 veto 再卸掉，见上面的[卸载](#卸载)。

</details>

### 普通终端和 Orca 两种用法

两种用法的命令和门锁完全一样。

**普通终端（没有 Orca）。** 命令由你或负责人 AI 运行；写代码的是任意 AI 会话，各在自己的工作树里；`veto look` 自己运行提意见的 AI 并等它回答；你的决定用 `--said '<你的原话>'` 传进去。

**在 Orca 里。** 打开 Settings → Experimental → Orchestration，把项目加进 Orca（`orca repo add --path "$PWD"`，或在应用里添加）。之后负责人照同样的步骤做，用 Orca 自己的工具：

- 每个写代码的 AI 在侧边栏有自己的工作区；退回的改动交回同一个聊天。
- `veto look` 给每个用工具接的提意见 AI 单独开一个侧边栏工作区，开好就返回；意见到了 Orca 会叫醒负责人。用命令或接口提意见的由你的电脑直接问，veto 会等它回答。如果 Orca 不认识这个仓库，veto 会说明并改在终端里运行。
- 负责人用事项问你，你在事项里回答，负责人用 `--item <编号>` 传进去，veto 从 Orca 里读你的原话。一个回答只能用一次。
- `veto status` 会打印收掉已完成的提意见工作区的 `orca worktree rm` 命令。

下一版的例子（假设有一个叫 `multiply` 的分支）。`12` 和 `13` 只是举例：**`--item` 后面要换成你自己的事项编号**，也就是你回答过的那些事项。

```bash
veto look plan v0.2.0 --name "v0.2.0 计划的意见"
veto start v0.2.0 --item 12
# 写代码的 AI 在 multiply 分支上提交做乘法的改动。看代码之前先让它进门：
# 主分支上没有新内容时，veto look code 会停下。
veto merge multiply
veto look code v0.2.0 --feature '乘法=multiply'
veto release v0.2.0
veto release v0.2.0 --item 13
```

带 `--feature` 时，每个功能由一个 AI 单独看；每个进了门的分支都要归到某个功能里。提意见的 AI 失败了（没额度、出错）或一小时还没回答，运行 `veto look plan <版本> --next` 或 `veto look code <版本> --next`：换设置里的下一个 AI，只问还没答的部分。只有你决定不用看时，才给 `veto start` 或 `veto release` 加 `--no-look`。

### 设置

`.shared_agent/config.toml`（`veto init` 按它找到的情况写出）：

| 设置项 | 意思 |
|--------|------|
| `base` | 门要保护的分支 |
| `setup` | 在全新检出里先运行的命令，例如 `["npm ci"]`（可省） |
| `test` | 完整测试命令，发版一定要过它；写 `[]` 时，每一次进门都记为“没测过” |
| `fast_test` | `veto merge` 用来代替 `test` 的快测命令（可省，只能和 `test` 一起写）；见[日常快测，发版全测](#日常快测发版全测) |
| `test_minutes` | 一次测试的时间上限（分钟） |
| `language` | 提意见用什么语言写 |
| `writers`、`advisers` | 一张或几张表，每张写一种接法：`agent` 加 `model`，或 `command`，或 `api_base`、`model`、`api_key_env`；`effort`、`name`、`role_prompt` 可省。负责人默认用第一个 writer（别的更合适就换），adviser 按顺序换。见[手头有什么 AI 就用什么](#手头有什么-ai-就用什么) |
| `[lead]` | 谁当负责人：`veto status` 把它的 `name` 和 `role_prompt` 显示给接手的人（可省） |
| `[policy]` | 流程开关，每项都可省：`skip_tests_for_docs`（默认 `false`）、`use_fast_test_on_merge`、`require_plan_look`、`require_code_look`（默认 `true`） |
| `[[rules]]` | 项目规矩：`text`、`scope`（`all`、`writers` 或 `advisers`）和 `enabled`；会告诉写手和顾问，`veto status` 也显示（可省） |
| `docs_globs` | `skip_tests_for_docs` 认哪些文件是文档（可省；默认 `*.md`、`docs/**`、`LICENSE`、`LICENSE.*`、`.gitignore`） |
| `secrets_ok` | 允许放假密钥的测试文件（可省） |
| `generated` | 看代码时跳过的文件（可省） |

`claude` 和 `codex` 都装了时，`veto init` 默认让 `claude` 写代码、两家都提意见；两个都没有时，从 OpenCode 或 Orca 里的工具里挑。如果你只买了其中一家，见 [只买了一家会员就够了](#只买了一家会员就够了)。

如果你主动设了 `git config agent-veto.trustRemote refs/remotes/origin/main`，主分支也可以快进到那个远端已经有的提交。

### 命令

| 命令 | 作用 |
|------|------|
| `veto status` | 门锁好没有、哪个版本开着、谁在排队、谁被退回、要收哪些提意见的工作区、下一步做什么。不跑测试 |
| `veto panel [--port <n>] [--no-open]` | 在本机（`127.0.0.1`）打开看板：查看项目（安全模式里也行），设置总负责人、写手、顾问和项目规矩。`Ctrl+C` 关闭；`--no-open` 不自动开浏览器 |
| `veto init` | 列出安装会改什么；什么都不改 |
| `veto init --yes` | 安装；更新 veto 以后也跑它。在安全模式里要加 `--said '<原话>'` 或 `--item <编号>` 才能退出 |
| `veto write <分支> --task-file <路径> [--file <相对路径>]... [--writer <编号或名字>]` | 让接口或 `command` 写手在单独的工作区里、在 `<分支>` 上做一个任务；`--file` 把那个文件一起发过去。需要有开着的版本 |
| `veto merge <分支> ...` | 查密码、合成一批测试（写了 `fast_test` 就跑快测），过的进门，没过的退回。不写分支就处理排队的。需要有开着的版本 |
| `veto allow [<分支>] --said '<原话>'` | 主人发话，不测放进一样东西（也可用 `--item <编号>`） |
| `veto allow --outside --said '<原话>'` | 认领从门外进了主分支的提交（也可用 `--item <编号>`） |
| `veto look plan <版本>` | 请新开的 AI 看计划。`--next` 换下一个；`--adviser <编号或名字>` 指定一个；`--name '<名字>'` 是 Orca 里显示的名字 |
| `veto look code <版本>` | 请新开的 AI 看代码。还可以用 `--feature '<功能>=<分支>,<分支>'`，每个功能写一次 |
| `veto start <版本> --said '<原话>'` | 主人点头开工（或 `--item <编号>`）。`--no-look` 跳过看计划 |
| `veto release <版本>` | 列出这一版的底细；主分支没通过过完整的 `test` 就先跑。`--no-look` 跳过看代码 |
| `veto release <版本> --said '<原话>'` | 主人看过单子点头后打版本标签（或 `--item <编号>`） |
| `veto uninstall` | 列出要删什么 |
| `veto uninstall --yes` | 卸载 |

`-C "<仓库>"` 写在命令名前面。选项必须写全：`--y` 不算 `--yes`。

| 退出码 | 意思 |
|--------|------|
| `0` | 做完了 |
| `1` | 有改动被退回，原因印在最后 |
| `2` | 需要人处理，谁也不怪：例如门没锁好、主分支自己的测试就不过、主人还没回答、veto 自己出了错（见[安全模式](#安全模式)） |

## 已知限制

1. **全靠测试。** 没有测试的项目，小改动等于没人看。测试命令什么都没测却报“过了”，veto 看不出来，所以装好以后先故意弄坏一处，看它报不报错。
2. **测试抓不到的错，要到发版前看代码时才发现**，后面的改动可能已经建在它上面。一版别攒太多。
3. **合进主分支就直接上线的项目，等于没有“发版前”这一步**，要另外处理，例如改成按版本标签部署。
4. **两个任务改同一个地方**，后到的要重做。
5. **时过时不过的测试可能退错人**，原样再交一次就行。
6. **测试超时以后，它另外开的后台程序可能还在跑**，veto 收不掉。
7. **测试会用你的权限运行 AI 写的代码**，和你自己在电脑上运行它一样。
8. **有几种改主分支的办法当场拦不住**（临时关掉钩子、把主分支改成符号引用、`git reflog delete --updateref`、reftable 仓库里的 `git branch -M`），要到下一条 `veto` 命令才发现。有人成心改 `.git/agent-veto/`，本地防不住。
9. **在 Orca 侧边栏里提意见的 AI 有写权限。** 主分支有锁；看完意见就把它的工作区删掉（`veto status` 会打印命令）。
10. **Orca 的编排功能要先在 Settings → Experimental 里打开**，目前仍标着实验功能。

## 开发

`python3 tests/run.py`（Windows 上 `python tests/run.py`）运行全部测试：用真的 Git 和真的钩子，AI 命令行工具用替身，不调用任何模型。`python3 tests/run.py --fast` 跳过较慢的测试文件，在 Linux 和 macOS 上几秒就跑完，Windows 上要几分钟。Windows 上默认最多同时跑 4 个测试文件；处理器多的电脑可以用 `python tests/run.py --jobs 8` 同时跑 8 个。GitHub Actions 在 Linux、macOS 和 Windows 上两种都跑。版本变化见 [CHANGELOG.md](CHANGELOG.md)。

## 许可

[MIT](LICENSE)
