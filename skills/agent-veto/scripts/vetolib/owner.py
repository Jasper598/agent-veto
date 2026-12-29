"""The owner's answer (handbook 4.4): --item from an Orca item, or --said from the chat.

Reading an answer and asking whether it was used are two steps, so that a command that was cut off
can first see whether this very answer has done its work already.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

from vetolib import config, osutil, proc
from vetolib.repo import Attention


class Answer(NamedTuple):
    """words: what the owner said, unchanged. id: "<item>:<event>", or None for --said.
    questions: what was asked, when the answer is one to a question on the item.
    at: when the owner gave it on the item (seconds since 1970), or None for --said."""

    words: str
    id: "str | None"
    questions: tuple = ()
    at: "float | None" = None


def read(args, cwd):
    """The answer named by args.item or args.said. `cwd` is where Orca is run.

    Raises:
        Attention: there is no answer to be had; the message says what to do.
    """
    if args.said is not None:
        if not args.said.strip():
            raise Attention("--said is empty. Pass the owner's own words, exactly as they said them.")
        return Answer(args.said, None)
    item = args.item.strip().lstrip("#")
    if re.fullmatch(r"[0-9]+", item):
        item = str(int(item))  # "07" is item 7: one item, one spelling in the record
    return _from_item(item, cwd)


def show(answer):
    """Print the words and what they answer, for the lead to see that they fit."""
    print("The owner's words: %s" % answer.words)
    if answer.id is None:
        print("  (passed on from the chat with --said)")
        return
    print("  (answer %s)" % answer.id)
    for question in answer.questions:
        print("  answering the question: %s" % question)
    if not answer.questions:
        print("  (written on the item, not as an answer to a question)")


def require_after(answer, moment, what):
    """Raise Attention if this answer was given before `moment` (seconds since 1970), when the owner
    could not yet have seen `what`.

    An answer passed with --said has no time and goes through: the record says it was passed on.
    """
    if answer.at is not None and answer.at <= moment:
        raise Attention("the answer %s is older than %s: the owner had not seen it when they answered. Show "
                        "it to them and ask again." % (answer.id, what))


def require_unused(state, answer, branch=None):
    """Raise Attention if this answer is on record: one answer covers one thing.

    An answer that was given to a branch which was then sent back still holds, for that branch only.
    """
    if answer.id is None:
        return
    for entry in state.entries():
        if entry.get("answer") != answer.id:
            continue
        if entry.get("kind") != "back":
            raise Attention("the answer %s was already used, and one answer covers one thing. Ask the owner "
                            "again." % answer.id)
        if entry["branch"] != branch:
            raise Attention("the answer %s was already used for %s, which was sent back: it holds for that "
                            "branch only. Ask the owner again." % (answer.id, entry["branch"]))


def _from_item(item, cwd):
    orca = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    instead = "If the owner answered in the chat, use --said with their exact words."
    env = osutil.without(os.environ, config.key_names(Path(cwd)))  # Orca has no business with advisers' keys
    try:
        done = proc.captured([orca, "bot", "item", "show", item, "--json"], cwd=cwd, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Attention("Orca could not be asked: %s. %s" % (error, instead)) from None
    try:
        reply = json.loads(done.stdout)
        if not reply["ok"]:
            if reply["error"]["code"] == "not_found":
                raise Attention("there is no Orca item %s. Pass the number of the item where the owner "
                                "was asked." % item)
            raise Attention("Orca could not show item %s: %s. %s" % (item, reply["error"]["message"], instead))
        events = reply["result"]["events"]
        written = [event for event in events
                   if event["actor"]["kind"] == "owner" and event["kind"] != "status"
                   and str((event.get("data") or {}).get("text") or "").strip()]
        if not written:
            raise Attention("the owner has not answered on item %s yet. Wait for the answer, then run the "
                            "same command again. %s" % (item, instead))
        questioned = [event for event in events if (event.get("data") or {}).get("ask")]
        if questioned:
            # An answer to an earlier question, or a remark from before this one, says nothing about it.
            last = max(questioned, key=lambda event: event["at"])
            written = [event for event in written
                       if (event["data"].get("answers") == last["id"] if event["data"].get("answers")
                           else event["at"] > last["at"])]
            if not written:
                raise Attention("the owner has not answered the latest question on item %s yet. Wait for "
                                "the answer, then run the same command again. %s" % (item, instead))
        latest = max(written, key=lambda event: event["at"])
        asked = latest["data"].get("answers")
        questions = tuple(question["prompt"] for event in events if asked and event["id"] == asked
                          for question in event["data"]["ask"]["questions"])
        return Answer(latest["data"]["text"], "%s:%s" % (item, latest["id"]), questions,
                      latest["at"] / 1000)  # Orca's times are in milliseconds
    except (ValueError, KeyError, TypeError, AttributeError):
        said = (done.stderr or done.stdout).decode("utf-8", "replace").strip()
        raise Attention("veto cannot read what Orca said about item %s: %s. %s"
                        % (item, said or "nothing", instead)) from None
