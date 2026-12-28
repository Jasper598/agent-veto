"""veto look (handbook 4.3): another AI looks at the plan or the code of a version. Not written yet."""

from vetolib import safe_mode
from vetolib.repo import Attention


def run(repo, args):
    safe_mode.require_none(repo)
    raise Attention("not implemented yet")
