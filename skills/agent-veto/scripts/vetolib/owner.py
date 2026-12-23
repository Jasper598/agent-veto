"""The owner's answer (handbook 4.4): --item from an Orca item, or --said from the chat.

Reading an answer and asking whether it was used are two steps, so that a command that was cut off
can first see whether this very answer has done its work already.
"""

import json
import os
import subprocess
from typing import NamedTuple

from vetolib.repo import Attention


class Answer(NamedTuple):
    """words: what the owner said, unchanged. id: "<item>:<event>", or None for --said.
    questions: what was asked, when the answer is one to a question on the item."""

    words: str
    id: "str | None"
    questions: tuple = ()


def read(args, cwd):
    """The answer named by args.item or args.said. `cwd` is where Orca is run.

    Raises:
        Attention: there is no answer to be had; the message says what to do.
    """
    if args.said is not None:
        if not args.said.strip():
            raise Attention("--said is empty. Pass the owner's own words, exactly as they said them.")
        return Answer(args.said, None)
    return _from_item(args.item.strip().lstrip("#"), cwd)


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


def require_unused(state, answer):
    """Raise Attention if this answer is on record: one answer covers one thing."""
    if answer.id is not None and any(entry.get("answer") == answer.id for entry in state.entries()):
        raise Attention("the answer %s was already used, and one answer covers one thing. Ask the owner "
                        "again." % answer.id)


def _from_item(item, cwd):
    orca = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    instead = "If the owner answered in the chat, use --said with their exact words."
    try:
        done = subprocess.run([orca, "bot", "item", "show", item, "--json"], cwd=cwd, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=60)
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
        latest = max(written, key=lambda event: event["at"])
        asked = latest["data"].get("answers")
        questions = tuple(question["prompt"] for event in events if asked and event["id"] == asked
                          for question in event["data"]["ask"]["questions"])
        return Answer(latest["data"]["text"], "%s:%s" % (item, latest["id"]), questions)
    except (ValueError, KeyError, TypeError, AttributeError):
        said = os.fsdecode(done.stderr or done.stdout).strip()
        raise Attention("veto cannot read what Orca said about item %s: %s. %s"
                        % (item, said or "nothing", instead)) from None
