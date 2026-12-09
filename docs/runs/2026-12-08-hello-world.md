# Hello-world run

Target: `https://github.com/quoc-jordan-an/test-repo-for-factory.git`
Task: create a Python file that prints hello world.
Task id: `task-20261208-070903-f16ee7`
Branch: `factory/task-20261208-070903-f16ee7`
Commit: `663205b3ab81e1948efe0735ff3bb94567448983`
Result: `hello.py` and `test_hello.py` are on GitHub. Tests passed. Review was `APPROVED`. No pull request was opened.

## Commands

```bash
factory run \
  --repo https://github.com/quoc-jordan-an/test-repo-for-factory.git \
  --task "Create a Python file that prints hello world."

factory resume task-20261208-070903-f16ee7 \
  --config-dir /tmp/factory-e2e-config

git -C workspaces/task-20261208-070903-f16ee7/repo \
  remote set-url origin git@github.com:quoc-jordan-an/test-repo-for-factory.git

factory resume task-20261208-070903-f16ee7 \
  --config-dir /tmp/factory-e2e-config
```

`config/models.yaml` was not changed. The temporary config copied it and swapped the model name.

## Problems

**`gemini-4-hydrogen` returned HTTP 503.**
The planner never started.
A temporary config used `gemini-3-flash-preview` instead.

**`gemini-3.5-flash-lite` returned an empty reply.**
The developer and reviewer stopped with "OpenAI returned an unexpected response".
The same temporary config was switched to `gemini-3-flash-preview`, and `factory resume` retried the failed stage.

**The first pytest run collected no tests and exited 5.**
The reviewer requested changes.
The developer added `test_hello.py` on the next iteration, and pytest passed.

**HTTPS push failed with no GitHub username.**
The workspace `origin` was changed to the SSH URL, where authentication already worked.
`factory resume` pushed the branch.

**`gh` is not installed.**
The pull request step reported that and continued.
Merge stayed off because `merge_to_main` is false.
