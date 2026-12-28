"""A target merge may change only paths for which Git required a resolution."""
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args])


def check_integration(approved, candidate):
    parents = git("rev-list", "--parents", "-1", candidate).split()
    if len(parents) != 3 or parents[1] != approved.encode():
        sys.exit("Expected a two-parent merge with the approved commit as first parent.")
    merge = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", parents[1], parents[2]],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if merge.returncode not in (0, 1):
        sys.exit("Git could not recompute the merge. Check support for git merge-tree --write-tree.")
    tree, *conflicts = merge.stdout.rstrip(b"\0").split(b"\0")
    changed = git("diff-tree", "--no-renames", "-r", "--name-only", "-z", tree, candidate)
    if set(changed.split(b"\0")) - {b""} - set(conflicts):
        sys.exit("The merge includes edits outside conflict paths.")


check_integration(*sys.argv[1:])
