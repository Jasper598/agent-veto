"""The AI tools on this computer and in Orca (handbook 4.6), and asking a model over an OpenAI-compatible
API, as an adviser (handbook 4.3) or a writer.

discover_catalog() only reads: it asks Orca and the tools for their lists, each with a short limit of
time. chat() reads the key from the variable that the "api" row names, only then, sends it to that
address and nowhere else, and blanks it in whatever comes back before that is shown.
"""

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from vetolib import config, leaks, osutil, proc
from vetolib.repo import Attention

# The command on PATH of each tool that veto knows, and the name that Orca and the settings give the tool.
COMMANDS = {"claude": "claude", "codex": "codex", "opencode": "opencode", "opencode2": "opencode2",
            "agy": "antigravity", "antigravity": "antigravity", "cursor": "cursor"}
LOCAL = ("claude", "codex", "opencode", "opencode2")  # what veto look can ask here, outside Orca
LABELS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "opencode2": "OpenCode 2",
          "antigravity": "Antigravity", "cursor": "Cursor"}
ORCA_TIMEOUT = 4  # seconds for Orca to say what it has
LIST_TIMEOUT = 3  # seconds for a tool to list its models
# What belongs to the session that runs veto. Logins and settings stay: HOME, PATH, ANTHROPIC_*, XDG_*,
# CLAUDE_CONFIG_DIR, and the CLAUDE_CODE_ variables of a token, a provider or a certificate.
_SESSION = re.compile(r"CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_AGENT_SDK_VERSION|ORCA_.*|"
                      r"CLAUDE_CODE_(?!OAUTH_|USE_|SKIP_|CLIENT_|CERT_).*")

# Common OpenAI-compatible APIs: (id, label, address, the variable that usually holds the key, models).
# Suggestions only: model names change, and the owner can type any.
TEMPLATES = (
    ("deepseek", "DeepSeek", "https://api.deepseek.com", "DEEPSEEK_API_KEY", ("deepseek-v4-pro", "deepseek-flash")),
    ("glm", "Zhipu GLM", "https://open.bigmodel.cn/api/paas/v4", "ZHIPUAI_API_KEY",
     ("glm-5.4", "glm-5.3", "glm-5.3-flash")),
    ("qwen", "Qwen (Alibaba Cloud)", "https://dashscope.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY",
     ("qwen4-max", "qwen3.7-plus", "qwen3.8-flash")),
    ("kimi", "Kimi (Moonshot)", "https://api.moonshot.ai/v1", "MOONSHOT_API_KEY", ("kimi-k3.1-pro", "kimi-k3.2-flash")),
    ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", ()),
    ("ollama", "Ollama (this computer)", "http://127.0.0.1:11434/v1", "",
     ("qwen3-coder", "devstral-small-2", "qwen2.5-coder")),
)


# --- Orca


def in_orca_session():
    """True if Orca opened this session."""
    return bool(os.environ.get("ORCA_AGENT_SESSION_ID") or os.environ.get("ORCA_TERMINAL_HANDLE"))


def orca_command():
    return os.environ.get("ORCA_CLI_COMMAND") or "orca"


def orca(repo, *args, timeout=60):
    """Run the orca CLI at the top of the repository, without the keys of the advisers. Returns the
    CompletedProcess; may raise OSError or subprocess.TimeoutExpired."""
    env = osutil.without(os.environ, config.named_key_variables(repo))
    return proc.captured([orca_command(), *args], cwd=repo.root, timeout=timeout, env=env, text=True)


def orca_repo(repo, ask=orca):
    """(the id under which Orca knows this repository, None); (None, why there is none) when Orca opened
    this session and gives no id; (None, None) when Orca did not open it. `ask` runs the orca CLI."""
    if not in_orca_session():
        return None, None
    key = osutil.path_key(repo.root)
    why = "does not list this repository"
    try:
        done = ask(repo, "repo", "list", "--json")
        try:
            for entry in json.loads(done.stdout)["result"]["repos"]:
                if osutil.path_key(entry["path"]) == key:
                    return entry["id"], None
        except (ValueError, KeyError, TypeError):
            done = ask(repo, "repo", "list")  # lines of "<id>  <name>  <path>"
            paths = {os.path.normcase(str(repo.root)), key}
            for line in done.stdout.split("\n"):
                line = line.removesuffix("  (hidden)")
                if any(os.path.normcase(line).endswith("  " + path) for path in paths):
                    return line.split()[0], None
            if done.returncode:
                why = "could not list its repositories: " + (done.stderr or done.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        why = "cannot be asked: %s" % error
    return None, why


def own_environment(repo):
    """This environment for a program that veto starts to write or to give advice: without GIT_DIR and the
    like, and without what belongs to the session that runs veto."""
    of_git = set(repo.git("rev-parse", "--local-env-vars").split())
    return {name: value for name, value in os.environ.items()
            if name not in of_git and not _SESSION.fullmatch(name)}


# --- what is here


def _quick(repo, command, timeout, env=None):
    """subprocess.run of `command` at the top of the repository with a limit of time, but its output goes
    to a file, not through a pipe that a process it leaves behind could hold open, and all of its
    processes are stopped at the end. Returns a CompletedProcess without stderr."""
    with tempfile.TemporaryFile() as output:
        process = proc.popen(proc.command_line(command, env, repo.root), cwd=repo.root, env=env,
                             stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL)
        try:
            code = process.wait(timeout)
        finally:
            proc.kill_group(process)
        output.seek(0)
        text = output.read(4 << 20).decode("utf-8", "replace").replace("\r\n", "\n")
        return subprocess.CompletedProcess(command, code, text, "")


def _printed(repo, command, timeout, env):
    """What `command` prints, or None when it cannot be run, fails or takes too long."""
    try:
        done = _quick(repo, command, timeout, env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None if done.returncode else done.stdout


def _result(text):
    """The "result" of what an orca command printed with --json, or None."""
    try:
        reply = json.loads(text or "")
    except ValueError:
        return None
    return reply.get("result") if isinstance(reply, dict) and reply.get("ok") is not False else None


def _list(value):
    return value if isinstance(value, list) else []


def _orca_agents(result):
    """{agent: its name} from `orca agent installed --json`."""
    agents = result.get("agents") if isinstance(result, dict) else None
    return {entry["id"]: str(entry.get("name") or entry["id"]) for entry in _list(agents)
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]}


def _orca_models(result):
    """{agent: [model]} from `orca agent models --json`, the default model of each first."""
    found = {}
    for entry in _list(result):
        if not (isinstance(entry, dict) and isinstance(entry.get("agent"), str) and entry["agent"]):
            continue
        models = found.setdefault(entry["agent"], {})
        for model in _list(entry.get("models")):
            if not (isinstance(model, dict) and isinstance(model.get("id"), str) and model["id"]):
                continue
            default = model.get("defaultEffort")
            models.setdefault(model["id"], (not model.get("isDefault"), {
                "id": model["id"], "label": str(model.get("label") or model["id"]),
                "efforts": [effort["value"] for effort in _list(model.get("efforts"))
                            if isinstance(effort, dict) and isinstance(effort.get("value"), str)],
                "default_effort": default if isinstance(default, str) else ""}))
    return {agent: [model for _, model in sorted(models.values(), key=lambda pair: pair[0])]
            for agent, models in found.items()}


def _listed(text):
    """The models that `opencode models` prints, lines of "<provider>/<model>"."""
    lines = dict.fromkeys(line.strip() for line in (text or "").splitlines())
    return [{"id": line, "label": line, "efforts": [], "default_effort": ""}
            for line in lines if re.fullmatch(r"[^\s/]+/\S+", line)]


def discover_catalog(repo):
    """The AI tools and models that are here, for veto init and veto panel. Only reads; what does not
    answer in time counts as not there.

    Returns:
        {"in_orca": Orca opened this session and knows this repository,
         "installed": [{"agent", "label", "where": "orca", "cli" or "both", "can_write",
                        "can_advise_orca", "can_advise_local",
                        "models": [{"id", "label", "efforts": [str], "default_effort"}]}],
         "api_templates": [{"id", "label", "api_base", "api_key_env", "env_present", "models": [str],
                            "can_write", "can_advise"}]}
        No value of an environment variable is in it.
    """
    on_path = [name for name in COMMANDS if proc.which(name, cwd=repo.root)]
    here = {COMMANDS[name] for name in on_path}
    # The tools only say what they have, and have no business with the keys of the advisers.
    env = osutil.without(os.environ, config.named_key_variables(repo))

    def from_orca(*args):
        return _result(_printed(repo, [orca_command(), *args], ORCA_TIMEOUT, env))

    with ThreadPoolExecutor(max_workers=3) as pool:
        bound = pool.submit(orca_repo, repo,
                            lambda repo, *args: _quick(repo, [orca_command(), *args], ORCA_TIMEOUT, env))
        names = pool.submit(from_orca, "agent", "installed", "--json")
        models = pool.submit(from_orca, "agent", "models", "--json")
        names, models = _orca_agents(names.result()), _orca_models(models.result())
        known = set(names) | set(models)  # what Orca says it can start
        listing = {name: pool.submit(_printed, repo, [name, "models"], LIST_TIMEOUT, env)
                   for name in ("opencode", "opencode2") if name in on_path and not models.get(name)}
        for name, printed in listing.items():
            models[name] = _listed(printed.result())
        in_orca = bound.result()[0] is not None
    installed = []
    for agent in dict.fromkeys([*COMMANDS.values(), *names, *models]):
        if agent not in here and agent not in known:
            continue
        installed.append({
            "agent": agent, "label": names.get(agent) or LABELS.get(agent) or agent,
            "where": "both" if agent in here and agent in known else "orca" if agent in known else "cli",
            "can_write": True, "can_advise_orca": in_orca and agent in known,
            "can_advise_local": agent in LOCAL and agent in on_path, "models": models.get(agent, [])})
    templates = [{"id": ident, "label": label, "api_base": base, "api_key_env": variable,
                  "env_present": not variable or bool(os.environ.get(variable)), "models": list(suggested),
                  "can_write": True, "can_advise": True}  # veto write and veto look ask them
                 for ident, label, base, variable, suggested in TEMPLATES]
    return {"in_orca": in_orca, "installed": installed, "api_templates": templates}


# --- asking over an OpenAI-compatible API

# finish_reason values after which what came is not the whole answer
_CUT_OFF = ("length", "max_tokens", "content_filter", "insufficient_system_resource")
MAX_REPLY = 16 << 20  # bytes


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the key to another host or over plain http, so none is followed."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        raise urllib.error.HTTPError(request.full_url, code, "redirects are disabled for API requests to protect "
                                     "credentials", headers, response)


def api_key(role, kind="adviser"):
    """The key of the "api" `role`, from the variable that it names; "" for one that needs none.

    Raises:
        Attention: the variable is not set or holds what no key has. The message never holds the key.
    """
    if not role.api_key_env:
        return ""
    key = os.environ.get(role.api_key_env, "").strip()
    if not key:
        raise Attention("Environment variable %s is not set for %s %s" % (role.api_key_env, kind, role.model))
    if not re.fullmatch(r"[!-~]+", key):  # http.client would quote it in its error
        raise Attention("Environment variable %s holds spaces or characters that no key has" % role.api_key_env)
    return key


def chat(role, messages, timeout, kind="adviser"):
    """What the "api" `role` answers to `messages`, asked with POST <api_base>/chat/completions.

    Args:
        messages: the list of {"role", "content"} of the request.
        timeout: seconds that any one step of the connection may take.
        kind: "adviser" or "writer", for messages.

    Raises:
        Attention: the variable with the key is not set, the address cannot be reached or says no, or
            the answer is not complete: only one that ends with finish_reason "stop" counts. The message
            never holds the key.
    """
    key = api_key(role, kind)
    problem = config.api_base_problem(role.api_base)
    if problem:
        raise Attention("the api_base of %s %s %s" % (kind, role.model, problem))
    try:
        return _answer_of(_post(role, key, messages, timeout))
    except Attention as error:
        raise Attention(_masked(str(error), key)) from None
    except Exception as error:  # whatever the network and the other side do is one kind of failure
        raise Attention(_masked("the API could not be asked: %s" % (error,), key)) from None


def ask_api(adviser, prompt, timeout):
    """chat() of one message, `prompt`, to an adviser."""
    return chat(adviser, [{"role": "user", "content": prompt}], timeout)


def _post(role, key, messages, timeout):
    """The body of the reply to `messages`, as bytes."""
    url = role.api_base.rstrip("/") + "/chat/completions"
    handlers = [_NoRedirects()]
    if urlsplit(url).hostname in config.LOOPBACK:
        handlers.append(urllib.request.ProxyHandler({}))  # a proxy of the environment would get the key
    opener = urllib.request.build_opener(*handlers)
    body = {"model": role.model, "messages": messages}
    if role.effort:
        body["reasoning_effort"] = role.effort
    while True:
        request = urllib.request.Request(url, json.dumps(body).encode(), method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "agent-veto"})
        if key:
            request.add_unredirected_header("Authorization", "Bearer " + key)
        try:
            with opener.open(request, timeout=timeout) as response:
                reply = response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            said = _error_text(error)
            # Some APIs refuse what they do not know: an answer at the model's own effort beats none.
            if error.code == 400 and "reasoning_effort" in body and "reasoning_effort" in said:
                del body["reasoning_effort"]
                continue
            raise Attention("the API answered %d %s: %s" % (error.code, error.reason, said or "nothing more")) from None
        if len(reply) > MAX_REPLY:
            raise Attention("the API sent more than %d MB" % (MAX_REPLY >> 20))
        return reply


def _error_text(error):
    try:
        with error:
            return error.read(65536).decode("utf-8", "replace").strip()
    except Exception:  # an error without a body, or one that breaks off
        return ""


def _answer_of(reply):
    """The text of the first choice in the reply of a chat completion, which has to be complete."""
    try:
        body = json.loads(reply)
        if isinstance(body, dict) and body.get("error") is not None:
            raise Attention("the API reported an error: %s" % json.dumps(body["error"], ensure_ascii=False))
        choice = body["choices"][0]
        content, reason = choice["message"].get("content"), choice.get("finish_reason")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise Attention("the API sent no answer that veto can read: %s"
                        % (reply[:2000].decode("utf-8", "replace").strip() or "nothing")) from None
    if isinstance(content, list):  # parts, of which the text ones count
        content = "".join(part["text"] for part in content if isinstance(part, dict)
                          and part.get("type") in (None, "text") and isinstance(part.get("text"), str))
    if reason in _CUT_OFF:
        raise Attention("the answer was cut off (finish_reason %s), so it does not count" % reason)
    if reason != "stop":
        said = "there is no finish_reason" if reason is None else "finish_reason %s" % reason
        raise Attention("the API did not say that the answer is complete (%s), so it does not count" % said)
    if not isinstance(content, str) or not content.strip():
        raise Attention("the API sent an empty answer")
    return content


def _masked(text, key):
    """`text` for a message: the key and whatever looks like a key or password blanked, on one line, and
    not too long."""
    if key:
        text = text.replace(key, "***")
    text = " ".join(leaks.blanked(text).split())
    return text if len(text) <= 400 else text[:400] + "..."
