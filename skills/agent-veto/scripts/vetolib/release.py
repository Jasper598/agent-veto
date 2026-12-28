"""veto release (handbook 4.4): list what a version holds, and tag it on the owner's word. Not written yet."""

from vetolib import safe_mode
from vetolib.repo import Attention


def run(repo, args):
    safe_mode.require_none(repo)
    raise Attention("not implemented yet")
