# Software Factory

The software factory takes a Git repository and a natural-language task, then runs a small team of agents against an isolated copy of that repository. A planner reads the project, a developer edits files through a sandboxed tool API, a tester runs the project's own test command, and a reviewer looks at the diff. The workflow commits on a task branch only after the tests have actually passed and the reviewer approves. Merging into `main` stays behind an explicit permission and, by default, a human approval.

The factory does not assume a language, framework, or directory layout. Project-specific rules come from the target repository, especially `AGENTS.md`.

## Architecture

```text
CLI
 |
 v
LangGraph workflow
 |
 +-- repository manager ---- isolated clone in workspaces/<task-id>/repo
 |
 +-- planner, developer, tester, reviewer
 |     |-- prompt file + the target AGENTS.md
 |     +-- one configured LLM provider per role
 |
 +-- tool registry (read, write, search, shell, git status/diff)
 |
 +-- permission manager (autonomy level, explicit allow/deny, human approval)
```

Providers, agents, tools, and the workflow graph are separate packages under `src/software_factory/`. Agents share one JSON tool protocol so OpenAI, Gemini, and Ollama do not need different orchestration code. The workflow, not the model, decides whether tests passed, whether a commit is allowed, and whether a merge may proceed.

A task moves through:

```text
initialize workspace -> inspect repository -> plan
    -> optional human plan approval
    -> develop -> run tests -> review
         ^                         |
         +---- changes requested --+
    -> commit task branch -> push (remote origins only)
    -> pull request -> human merge approval -> finish
```

If the reviewer asks for changes, the developer gets that feedback and the tests run again. The loop stops at `workflow.max_iterations` and `autonomy.requirements.max_iterations`, whichever is smaller. Hitting the limit preserves the branch and records status `incomplete`. It does not report success.

## Installation

Python 3.11 or newer is required. This checkout uses 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Install the dev extra to run the factory's own tests:

```bash
pip install -e ".[dev]"
pytest
```

`pytest` skips the live pass.
A push to `origin` runs the fake suite and then that pass.
The hook loads `.env` before it starts.
Turn the hook on with `git config core.hooksPath .githooks`.
Skip it in this clone with `git config softwarefactory.prePush false`.
Turn that skip off with `git config softwarefactory.prePush true`.
Run the live pass by itself with `scripts/live-pass.sh`.

```bash
scripts/live-pass.sh
```

`pytest` is also a runtime dependency because Python repositories are tested with `python -m pytest` when that is the command the repository's files imply.

## Environment variables

Copy `.env.example` and export the variables you need. The factory reads the process environment. It does not load `.env` by itself.

| Variable | Used when |
| --- | --- |
| `XAI_API_KEY` | The shipped `config/models.yaml`. Every role sets `api_key_env: XAI_API_KEY`. |
| `OPENAI_API_KEY` | A role uses `provider: openai` and does not set `api_key_env`. |
| `GEMINI_API_KEY` | A role uses `provider: gemini`. `GOOGLE_API_KEY` is the fallback. |
| `OLLAMA_HOST` | Optional. Defaults to `http://127.0.0.1:11434`. A role can set `base_url` instead. |
| `SOFTWARE_FACTORY_HOME` | Factory checkout, when it cannot be found from the working directory. |
| `SOFTWARE_FACTORY_WORKSPACE` | Overrides `workflow.workspace.root`. |
| `GH_TOKEN` or `GITHUB_TOKEN` | Used only by the workflow when `gh` creates or merges a pull request. Agent shells do not receive it. |

API keys are never written into prompts, task state, or the JSONL event log. Log lines pass through a redactor.

## Provider configuration

`config/models.yaml` assigns a provider and model to each agent.
The shipped file sends every role to Grok through xAI's OpenAI-compatible endpoint.
The model is `grok-4.7`.
The base URL is `https://api.x.ai/v1`.
The key is read from `XAI_API_KEY`.
Switching providers does not require a code change.
A mixed setup looks like this:

```yaml
models:
  planner:
    provider: gemini
    model: gemini-2.5-flash
    temperature: 0.2
    max_output_tokens: 4096
  developer:
    provider: ollama
    model: qwen2.5-coder:7b
    temperature: 0.1
    max_output_tokens: 4096
    base_url: http://127.0.0.1:11434
```

Supported providers are `openai`, `gemini`, `ollama`, and `mock`.
`mock` reads a JSON list of scripted responses from `script_path` and is meant for the factory's own tests.
Every role may use the same provider, or each role may use a different one.

`factory config` prints the resolved settings and whether credential variables are set, without printing the secrets. `factory providers` contacts each backend:

```bash
factory config
factory providers
factory providers --offline
```

Startup of `factory run` fails before cloning if a selected cloud provider has no key, if Ollama cannot be reached, or if the named Ollama model is not pulled.

### Ollama

```bash
# install from https://ollama.com, then:
ollama serve
ollama pull qwen2.5-coder:7b
```

Point `base_url` or `OLLAMA_HOST` at the server if it is not on `127.0.0.1:11434`. A local-only factory is a `models.yaml` in which every role uses `provider: ollama`.

### OpenAI and Gemini

OpenAI uses `POST /v1/chat/completions`. Set `base_url` to point at a compatible endpoint. Gemini uses the `generateContent` API and sends the key in the `x-goog-api-key` header, not the URL.

## Autonomy

`config/autonomy.yaml` sets the level, the permissions, and the requirements. A permission set to `false` always wins, including in fully autonomous mode. The level only adds stricter gates.

| Level | Effect |
| --- | --- |
| `supervised` | Agents may implement, test, review, commit, push, and open a PR when those permissions are on. If `merge_to_main` or `deploy_to_production` is true, that action still requires a human, even when the matching requirement flag is off. |
| `semi-autonomous` | Merge is allowed when `merge_to_main` is true and the configured requirements pass. Deploy still asks a human unless `require_human_approval_before_deploy` is false. |
| `fully-autonomous` | Every explicitly permitted action may run. Requirements such as `tests_must_pass` and `require_human_approval_before_merge` still apply. |

The shipped file is supervised, with `merge_to_main: false` and `deploy_to_production: false`. The factory has no production deploy executor. Known deploy commands (`kubectl`, `npm publish`, `docker push`, and similar) are rejected in the agent shell unless deploy is permitted and a human has approved it.

These actions are hard limits and are not configurable:

- no commit while `HEAD` is `main` or `master` (or another branch listed in `workflow.git.protected_branches`)
- no force push and no refspec that starts with `+`
- no direct local merge into a protected branch; a permitted merge goes through `gh pr merge`
- a missing, empty, timed-out, or ambiguous approval is not approval

`config/workflow.yaml` controls iteration limits, plan approval, command and model timeouts, diff size, and the workspace directory. The effective iteration cap is the minimum of the workflow value and `autonomy.requirements.max_iterations`.

## Running a task

```bash
factory run \
  --repo https://github.com/user/aggregator.git \
  --task "Add CSV input validation, handle malformed rows gracefully, and write unit tests."
```

`--repo` may be an `https`, `ssh`, or `git@` URL, or a local path. A local repository is cloned into `workspaces/<task-id>/repo`. Uncommitted files stay in the source working tree and are not copied. The factory creates `factory/<task-id>` and does its work there.

The CLI prints the task id, the active stage, the iteration, test results, and the review decision. Exit codes are `0` for completed, `2` when a human decision is waiting, and `1` for failure or an unfinished iteration limit.

Other commands:

```bash
factory status
factory status TASK_ID
factory inspect TASK_ID
factory diff TASK_ID
factory resume TASK_ID
factory approve TASK_ID --comment "Ship the branch."
factory reject TASK_ID --comment "The plan edits the wrong module."
```

`inspect` shows the plan, the progress lines, and the latest structured events from `workspaces/<task-id>/events.jsonl`.

## Approval workflow

Two gates are configurable.

Plan approval is `workflow.require_plan_approval`. When it is true, the run stops after planning. At a terminal the CLI accepts only the exact words `approve` and `reject`. Anything else, including Enter, `y`, or a timeout, leaves the task waiting. `factory approve TASK_ID` is itself an explicit approval. `factory reject TASK_ID` records a rejection. The plan gate does not treat silence as consent.

Merge approval is required in supervised mode whenever `merge_to_main` is true, and in the other levels when `require_human_approval_before_merge` is true. Tests must have passed and the reviewer must have approved when those requirements are on. The merge step calls `gh pr merge` and will not push `main`. If `gh` is missing, the task branch is kept and the result says the merge did not happen.

Push runs only when `push_branches` is true and `origin` is a remote URL. A local path origin is not updated, so a clone of a repository on disk cannot move that repository's branches as a side effect.

## Adding a provider

1. Subclass `LLMProvider` in `src/software_factory/providers/` and implement `generate`. Raise `ProviderError` with a redacted message. Do not log the API key.
2. Call `register_provider("name")` from `software_factory.providers.base` so configuration accepts the name.
3. Construct the class in `create_provider` in `src/software_factory/providers/factory.py`.
4. Document the environment variable in `.env.example`.

Agents already talk to every provider through `generate(messages)`, so the graph does not change.

## Adding an agent

1. Add `prompts/<role>.md` with role, responsibilities, input, output, constraints, tool use, and error behavior.
2. Add a Pydantic result model and a thin agent class next to the existing ones in `src/software_factory/agents/`.
3. Add the role to `ROLES` and to `models.yaml`.
4. Build its tool registry in `src/software_factory/tools/registry.py`. Give it only the tools it should be able to call. Write and shell tools are not registered for the planner or the reviewer.
5. Add a node in `src/software_factory/workflow/nodes.py` and an edge in `src/software_factory/workflow/graph.py`.

`build_system_prompt` loads the factory prompt and appends the target repository's `AGENTS.md`. The target file does not load the factory prompts, and the factory prompts do not replace it. Factory safety rules win when they disagree.

## How a target project is discovered

The inspect step reads `AGENTS.md` (or `agents.md`) and a README if present, lists the tree, and records language markers. Test commands come from files that are already in the repository: `pyproject.toml` or Python tests imply `pytest`, `package.json` scripts imply `npm test`, `go.mod` implies `go test ./...`, and Maven, Gradle, Cargo, and a Makefile `test` target are recognized the same way. The tester node runs that command and keeps the exit code. A model saying the tests passed does not override a non-zero exit. An approval is also downgraded to changes requested when tests were required and did not pass.

Python test runs set `--rootdir` to the task workspace and select that project's config file, so a workspace nested inside this checkout does not collect the factory's own tests.

## Develop a GitHub repository

Create the repository on GitHub with a first commit, so the default branch exists.
An empty repository has a detached HEAD, and the factory refuses that.

```bash
gh auth login
gh repo create my-app --public --clone --add-readme
cd my-app
```

Add an `AGENTS.md` in that repository.
Describe the language, where the code lives, how to run tests, and the conventions the agents should follow.
Commit it and push it.
The factory clones what GitHub has, so an unpushed local file is invisible to the run.

```bash
git add AGENTS.md
git commit -m "Add agent instructions."
git push
```

Return to the factory checkout, with its virtualenv active and the provider keys exported.
Pass the GitHub URL to `--repo`.
The factory keeps one checkout for that repository and fast-forwards its default branch on the next task.
It clones a second copy only when that checkout is already in use.
A GitHub HTTPS origin is rewritten to `git@github.com:owner/repo.git` before push, so an existing SSH key is used.
A local checkout path makes the workspace `origin` a directory on disk, and the factory then refuses to push or open a pull request.

```bash
factory providers
factory run \
  --repo https://github.com/YOU/my-app.git \
  --task "Add input validation for the upload form, reject malformed rows, and cover the new behavior with the project's existing tests."
```

The CLI prints a task id and the stage it is in.
If plan approval is enabled, the run stops until you type `approve` or run `factory approve TASK_ID`.
On success the factory commits `factory/<task-id>`, pushes that branch to GitHub, and opens a pull request when `gh` is authenticated.
The shipped autonomy file leaves `merge_to_main` false, so the pull request stays open for you to merge on GitHub.

```bash
factory status TASK_ID
factory diff TASK_ID
factory inspect TASK_ID
```

To look at the branch in your own clone after the push:

```bash
cd /path/to/my-app
git fetch origin
git checkout factory/TASK_ID
```

## Troubleshooting

**`Provider configuration is not usable` before any clone.** A cloud role is missing its API key, Ollama is not running, or the Ollama model is not pulled. `factory providers` prints the reason for each role. Fix the environment or edit `config/models.yaml`.

**Ollama returns an empty response or invalid JSON.** Lower `temperature` for that role or raise `agents.developer_max_turns`. The agent loop asks for a corrected JSON object once per turn, then fails visibly. Status stays `failed` and `factory resume TASK_ID` retries the stage.

**Tests were not discovered.** The repository has no marker the discoverer recognizes. Add the project's normal test entry point (`package.json` `scripts.test`, `pyproject.toml`, `go.mod`, or a Makefile `test` target) or extend `src/software_factory/repository/discover.py`. The workflow will not claim success without a real command.

**`pytest` is an environment failure.** The factory's interpreter does not have pytest installed. Reinstall with `pip install -e .`. A missing interpreter is recorded as an environment failure and stops the loop instead of asking the developer to "fix" the machine.

**Push did not happen.** Origin is a local directory, or `push_branches` is false, or the remote rejected the update. Local origins are skipped on purpose. The commit remains on `factory/<task-id>` in the workspace.

**Merge did not happen.** `merge_to_main` is false, a human has not approved, tests failed, or `gh` is not authenticated. The factory will not fall back to committing on `main`.

**The run stopped at `incomplete`.** The reviewer still wanted changes at the iteration cap. Read `factory inspect TASK_ID`. The branch is preserved. Raising the cap does not by itself continue a finished incomplete task; start a new task or resume a `failed` task, which retries the stage that failed.

**A command was rejected.** The shell blocks `..`, absolute paths other than `/dev/null`, `sudo`, force pushes, git writes, and known deploy commands. Ask for a workspace-relative command. Deletes require a recorded approval for that path; prefer editing the file.

## Limits

The shell runs with the workspace as its working directory, a scrubbed environment, a denylist, and a timeout. It is not an operating-system jail. Treat untrusted repositories accordingly. Agent tools cannot commit, push, or merge; those steps are workflow code and check permissions again. Cache directories such as `__pycache__` are unstaged before a factory commit.

`workflow.workspace.cleanup_on_success` defaults to false. When it is true, a completed task deletes only the cloned checkout. `state.json`, `events.jsonl`, and the factory marker stay, and the source repository is never part of that delete. `factory diff` then has no checkout to read.

A mock provider reloads its script at the start of each process.
Resuming in the middle of a mocked developer script replays that script from the first response.

## Layout

```text
config/                 models, autonomy, workflow
prompts/                planner, developer, tester, reviewer
src/software_factory/   providers, agents, tools, workflow, CLI
tests/                  unit and workflow tests, no paid API calls
workspaces/             per-task clones created at runtime
```

## License

The factory code in this repository is provided as an implementation of the software factory described above. Target repositories keep their own licenses.
