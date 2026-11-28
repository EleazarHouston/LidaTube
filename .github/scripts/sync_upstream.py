"""Record upstream's yt-dlp bumps as merged, so the fork does not count as behind.

The fork pins yt-dlp itself, so a bump upstream brings nothing new: merging it with the
"ours" strategy makes the commits ancestors and leaves every file as it is. Any other
upstream change is third-party code that a release would publish, so it is only reported,
for a person to review and merge.

Usage: python3 sync_upstream.py <upstream ref>, in the repository, after fetching it.
Writes result=up_to_date|merged|needs_review to $GITHUB_OUTPUT.
"""

import os
import re
import subprocess
import sys

REQUIREMENTS = "requirements.txt"
_PIN_CHANGE = re.compile(r"^[+-]yt_dlp\[default\]==[0-9][0-9A-Za-z.]*$")


def _git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def _only_yt_dlp_bumps(cwd, base, upstream):
    changed = _git(cwd, "diff", "--no-renames", "--name-only", base, upstream).stdout.split("\n")
    if any(name and name != REQUIREMENTS for name in changed):
        return False
    diff = _git(cwd, "diff", "--no-renames", "--unified=0", base, upstream).stdout.split("\n")
    # Changed lines follow the first hunk header; before it are the file headers.
    hunks = False
    for line in diff:
        if line.startswith("@@"):
            hunks = True
        elif line.startswith(("old mode", "new mode")):
            return False
        elif hunks and line and not _PIN_CHANGE.match(line.rstrip("\r")):
            return False
    return True


def sync(upstream, cwd=None):
    """Merge upstream when it only bumps yt-dlp; returns up_to_date, merged or needs_review."""
    if _git(cwd, "merge-base", "--is-ancestor", upstream, "HEAD", check=False).returncode == 0:
        return "up_to_date"
    base = _git(cwd, "merge-base", "HEAD", upstream).stdout.strip()
    if not _only_yt_dlp_bumps(cwd, base, upstream):
        return "needs_review"
    _git(cwd, "merge", "--no-ff", "--strategy=ours", "-m", "Merge upstream LidaTube's yt-dlp version updates", upstream)
    return "merged"


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: sync_upstream.py <upstream ref>", file=sys.stderr)
        return 2
    result = sync(arguments[0])
    print(f"Upstream sync: {result}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"result={result}", file=output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
