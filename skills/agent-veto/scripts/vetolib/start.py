"""veto start (handbook 4.4): on the owner's word a version opens, and veto merge takes work for it.

It only reads, and adds one "start" entry to the record. So it takes no lock and does not compare the
main branch with the record, and it works at once while a batch is being tested. veto.py has checked
the door before (door.check).
"""

from vetolib import config, owner, safe_mode, versions
from vetolib.repo import Attention
from vetolib.state import State


def run(repo, args):
    safe_mode.require_none(repo)
    settings = config.load(repo)  # nothing that changes things goes on with settings that cannot be used
    state = State(repo)
    version = versions.require_name(repo, args.version)
    versions.plan(repo, version)  # there is one, and something is in it
    released = versions.tagged(repo, version)
    if released:
        raise Attention("there is a tag %s already, at %s: a version with that name is released. Write the plan "
                        "of the new version under another name." % (version, released[:12]))
    required = settings.policy.require_plan_look
    look = None if args.no_look else _advice(repo, state.entries(), version, required)
    answer = owner.read(args, repo.root)
    owner.show(answer)
    owner.require_unused(state, answer)
    if look:
        advice = look.path.relative_to(repo.root).as_posix()
        owner.require_after(answer, look.mtime, "the advice on the plan in %s" % advice)
    elif not required:  # without a look, the owner's word has to be about the plan as it stands
        plan = "%s/%s.md" % (versions.PLANS, version)
        owner.require_after(answer, (repo.root / plan).stat().st_mtime, "the plan in %s" % plan)
    previous = versions.open_version(state.entries())
    state.append("start", version=version, owner=answer.words, answer=answer.id, no_look=look is None)
    print("%s has started: veto merge takes work for it now." % version)
    if previous and previous != version:
        print("It replaces %s, which was open and is not released: what was made for %s counts for %s now."
              % (previous, previous, version))
    return 0


def _advice(repo, record, version, required):
    """The latest look at the plan of `version`, which has to be answered; None if nobody was asked and no look
    is `required` ([policy] require_plan_look)."""
    look = versions.latest_plan_look(repo, record, version)
    if look is None:
        if not required:
            return None
        raise Attention("nobody has looked at the plan for %s yet. Run veto look plan %s and tell the owner what "
                        "comes of it. If the owner says that no look is needed, add --no-look." % (version, version))
    if not look.answered:
        raise Attention("the latest look at the plan for %s (number %d) is not answered yet: %s is not there, or "
                        "empty. Wait for it. If its adviser failed or it takes more than an hour, run veto look "
                        "plan %s --next" % (version, look.number, look.path.relative_to(repo.root).as_posix(), version))
    return look
