# Issue runner

## Problem Statement

The factory can change a **Target repository** only when a person types one **Task** into `factory run`.
The work the person actually has is an **Issue** on that repository.
Nothing reads those issues, so each one is copied in by hand, and a second issue waits on the person to notice that the first run has exited.

## Solution

`factory issues --repo <github-url>` takes one pass over the open issues on a **Target repository**.
An issue labeled `ready-for-agent` becomes one **Task**.
The title and the body are the task words.
A **Bug** is taken before any other eligible issue, and the one open longest comes first inside each group.
The command claims the issue, runs the existing factory once, comments with the result, and closes the issue only when that run completes.
The next issue starts only after an exit code of 0.

## User Stories

1. As a person running the factory, I want `factory issues --repo` to accept an `https` GitHub URL, so that I can point it at the **Target repository** I already cloned from the browser.
2. As a person running the factory, I want the same command to accept an `ssh://` GitHub URL, so that a remote written in that form still selects the same repository.
3. As a person running the factory, I want the same command to accept a `git@github.com:owner/repo.git` URL, so that the SSH remote I already use is a valid argument.
4. As a person running the factory, I want a local path to be rejected before any issue is read, so that a checkout on disk is not mistaken for a GitHub repository.
5. As a person running the factory, I want a non-GitHub URL to be rejected, so that the command does not talk to a host it cannot label.
6. As a person running the factory, I want the pass to exit without taking an issue when the **Target repository** has no `ready-for-agent` label, so that an unlabeled repository is left untouched.
7. As a person running the factory, I want an open issue without `ready-for-agent` to be left alone, so that a draft request is not started by accident.
8. As a person running the factory, I want an issue labeled `bug` but not `ready-for-agent` to be left alone, so that a bug report still needs a person to mark it ready.
9. As a person running the factory, I want an issue labeled `factory:running` to be skipped, so that a claimed issue is not started a second time.
10. As a person running the factory, I want an assigned issue to be taken when it is labeled `ready-for-agent`, so that the label is the only gate.
11. As a person running the factory, I want an issue with a title and an empty body to be eligible, so that a one-line request is still a **Task**.
12. As a person running the factory, I want the **Task** text to be the issue title and then the body, so that the factory sees the request as it was written.
13. As a person running the factory, I want a **Bug** that is ready to be taken before an older ready issue that is not a bug, so that defects go first.
14. As a person running the factory, I want the older **Bug** to be taken before a newer **Bug**, so that age breaks the tie inside the bug group.
15. As a person running the factory, I want the older non-bug to be taken before a newer non-bug after the bugs are done, so that age breaks the tie for the rest.
16. As a person running the factory, I want `factory:running` to be created on the **Target repository** when it is missing and an issue is about to be claimed, so that the claim label exists before it is applied.
17. As a person running the factory, I want `factory:running` added before `ready-for-agent` is removed, so that a crash in between still leaves the issue claimed.
18. As a person running the factory, I want the factory started only after that claim, so that an unclaimed issue is never the one being edited.
19. As a person running the factory, I want a completed run to comment with the task id and the branch `factory/<task-id>` and the words that the run completed, so that the issue points at the branch.
20. As a person running the factory, I want the issue closed only after that completed comment succeeds, so that a silent close cannot hide a missing explanation.
21. As a person running the factory, I want a failed comment to stop the pass without closing the issue, so that the next issue is not started and the failed issue stays open.
22. As a person running the factory, I want a failed close after a completed comment to stop the pass, so that the next issue is not started while the close is unfinished.
23. As a person running the factory, I want a failed run to comment that the run failed, with the task id and the branch, and to leave the issue open, so that the failure is visible.
24. As a person running the factory, I want a run that is waiting for approval to comment that it is waiting for `factory approve <task-id>`, with the task id and the branch, and to leave the issue open, so that a person knows the next command.
25. As a person running the factory, I want the pass to stop after exit 1 or exit 2, so that the next issue does not start while the checkout is still busy.
26. As a person running the factory, I want the next issue to start when the previous run exits 0, so that one pass can finish several issues in order.
27. As a person running the factory, I want the command to exit 0 when no eligible issue remains, so that an empty pass is success.
28. As a person running the factory, I want the command to exit after that single pass, so that it does not sit and watch for new issues.
29. As a person running the factory, I want a later retry to require removing `factory:running` and adding `ready-for-agent` again, so that a claimed issue stays out of the queue until a person puts it back.
30. As a person running the factory, I want the existing factory to perform the **Task**, so that planning, editing, testing, and review stay where they are.

## Implementation Decisions

- The command is `factory issues`.
- `--repo` is an `https`, `ssh://`, or `git@` GitHub URL.
- The queue and the factory stay separate.
- The queue claims, comments, and closes through `gh`.
- The queue starts the existing factory for one **Task** and uses that run's exit code.
- The queue does not ask for an interactive approval.
- Exit 2 remains the factory's waiting state, and the person continues with `factory approve`.
- Provider checks run after an eligible issue is known and before the first claim, so a missing key does not label an issue.
- No configuration field is added.
- The factory package is not shrunk in this change.

## Testing Decisions

- A good test exercises the `issues` command and reads its exit code and the GitHub operations it requested.
- The test does not assert private helpers, sort keys, or call order inside the factory workflow.
- GitHub is replaced by a fake that records labels, comments, and closes.
- The factory start is replaced by a stub that returns a task id and an exit code.
- Prior art is the existing CLI test that invokes `factory run` and asserts on the printed outcome.
- `tests/test_integration.py` is the live pass: a push to origin runs `factory issues` against `https://github.com/quoc-jordan-an/test-repo-for-factory` for an issue that prints one UUID from `token.py`, and the pass requires that print, an open pull request, and a closed issue.

## Out of Scope

- Several issues running at the same time.
- A second clone strategy or git worktrees.
- Deleting unused Python.
- Watching GitHub for new issues after the pass ends.
- Opening or merging a pull request from this command.
- Publishing this spec as a GitHub issue.

## Further Notes

The vocabulary is **Target repository**, **Issue**, **Task**, and **Bug** from `GLOSSARY.md`.
Keeping the factory and adding this queue is the decision in `docs/adr/0001-keep-the-factory-and-add-a-runner.md`.
A person retries a claimed issue by removing `factory:running` and adding `ready-for-agent`.
