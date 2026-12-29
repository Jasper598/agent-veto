"""veto panel: a page on this computer that shows the project and lets the owner choose who writes and
who gives advice.

A placeholder until the page is there; veto.py calls cmd_panel() and nothing else.
"""


def cmd_panel(repo, *, port: int = 0, open_browser: bool = True) -> int:
    """Serve the panel of `repo` on 127.0.0.1:`port` (0: any free port) and, if `open_browser`, open it.
    Returns the exit code."""
    print("veto panel is not part of this build of veto yet.")
    return 0
