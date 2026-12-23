"""Run veto.py with something going wrong at chosen steps.

    python3 fault.py <when> <what> <error> [...] -- <arguments of veto>

<what> names a function as "vetolib.repo:Repo.fast_forward". When "before" or "after" it runs, the
built-in exception <error> is raised. "instead" of running it, nothing happens and None is returned;
<error> is then "-". "hold" waits before running it: <error> is then a file, and veto says that it got
there by making that file with ".reached" added, and goes on when the file is there.
"""

import builtins
import pkgutil
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "agent-veto" / "scripts"))

import veto  # noqa: E402


def spoil(when, what, error):
    owner_name, name = re.fullmatch(r"(.+)[.:](\w+)", what).groups()
    owner = pkgutil.resolve_name(owner_name)
    real = getattr(owner, name)

    def spoiled(*args, **options):
        if when == "hold":
            Path(error + ".reached").touch()
            while not Path(error).exists():
                time.sleep(0.01)
            return real(*args, **options)
        if when == "instead":
            return None
        if when == "after":
            real(*args, **options)
        raise getattr(builtins, error)("injected at " + name)

    setattr(owner, name, spoiled)


split = sys.argv.index("--")
for number in range(1, split, 3):
    spoil(*sys.argv[number:number + 3])
sys.exit(veto.main(sys.argv[split + 1:]))
