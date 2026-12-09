# Configuration schema

`load_settings` in `src/software_factory/config/loader.py` reads three YAML files and validates them with the Pydantic models in `src/software_factory/config/schema.py`.

The files live in `config/` unless `factory run` is given `--config-dir`.
A missing file, a file that is not a mapping, and a value outside its range all fail at startup with the field path and the validation message.
Unknown keys are ignored.
Omitted optional keys use the defaults below.

`factory config` prints the resolved settings and whether credential variables are set.
It does not print secret values.

## models.yaml

Top-level key: `models`.
Model: `ModelsFile` then `ModelsConfig`.
Every role is required.
The roles are `planner`, `developer`, `tester`, and `reviewer`.
Each role is a `ModelRoleConfig`.

| Field | Required | Default | Constraints | What it does |
| --- | --- | --- | --- | --- |
| `provider` | yes | | `openai`, `gemini`, `ollama`, or `mock` | Selects the backend that role calls. |
| `model` | yes | | Non-empty string. Whitespace is stripped. | Model name sent on each request. Cloud names are not checked against a live catalog. |
| `temperature` | no | `0.2` | Number from 0 through 2, inclusive. | Sampling temperature for that role. Lower values stay closer to the most likely tokens. |
| `max_output_tokens` | no | `4096` | Integer from 1 through 200000. | Upper bound on tokens the provider may return for one reply. |
| `base_url` | no | provider default | `http://` or `https://`. A trailing slash is removed. | API root for that provider. Overrides the built-in host. |
| `api_key_env` | no | provider default | Environment variable name. | Names the variable that holds the API key. When set, only that variable is read. |
| `script_path` | no | none | Path to a JSON list of reply strings. | Supplies canned replies for `mock`. Other providers ignore it. |

`base_url` defaults inside `create_provider` in `src/software_factory/providers/factory.py`.

| Provider | Default `base_url` |
| --- | --- |
| `openai` | `https://api.openai.com/v1` |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta` |
| `ollama` | `base_url`, otherwise `OLLAMA_HOST`, otherwise `http://127.0.0.1:11434` |
| `mock` | unused |

`api_key_env` replaces the default variable names.
When it is set, only that variable is read.
When it is omitted, OpenAI reads `OPENAI_API_KEY`, and Gemini reads `GEMINI_API_KEY` then `GOOGLE_API_KEY`.
Ollama does not use an API key.

`script_path` is read only when `provider` is `mock`.
The file must contain a JSON list of response strings.
`factory run` calls `validate_ready` for every role before cloning.
Cloud roles fail when the key is missing.
Ollama fails when the server is unreachable or the named model is not pulled.
Model names in the shipped file are examples.

## autonomy.yaml

Top-level key: `autonomy`.
Model: `AutonomyFile` then `AutonomyConfig`.
`permissions` and `requirements` are required mappings.
A bool omitted inside either mapping uses the default in the table.

### level

`level` is required.
Accepted input is normalized to one of `supervised`, `semi-autonomous`, or `fully-autonomous`.
Also accepted: `semi_autonomous`, `semiautonomous`, `fully_autonomous`, and `fully autonomous`.
Comparison is case-insensitive.

The level adds human gates.
A permission set to `false` still denies the action at every level.
`PermissionManager` in `src/software_factory/security/permissions.py` enforces both.

`supervised` requires a human before merge and before deploy when that permission is enabled.
`semi-autonomous` merges when `merge_to_main` is true and the requirements pass.
Deploy still asks a human unless `require_human_approval_before_deploy` is false.
`fully-autonomous` runs every action whose permission is true, and still honors the requirements.

### permissions

Model: `PermissionsConfig`.

| Field | Default | What it does |
| --- | --- | --- |
| `read_files` | `true` | Allows the agent read, list, and search tools. |
| `modify_files` | `true` | Allows the agent write, replace, and delete tools. |
| `run_commands` | `true` | Allows the agent shell tool. |
| `run_tests` | `true` | Allows the workflow to run the discovered test command. |
| `create_branches` | `true` | Allows creating the task branch during initialize. |
| `commit_changes` | `true` | Allows the workflow commit on the task branch. |
| `push_branches` | `true` | Allows pushing the task branch to a remote origin. |
| `create_pull_requests` | `true` | Allows opening a pull request with `gh`. |
| `merge_to_main` | `false` | Allows merging through `gh pr merge`. |
| `deploy_to_production` | `false` | Allows known deploy commands in the agent shell. |

There is no deploy executor in the workflow.
`deploy_to_production` only gates shell commands that look like a deploy.
`delete_file` still needs a recorded approval for that path.
Commit, push, and merge stay in the workflow.
Agents do not receive those tools.
`main` and `master` cannot be committed or pushed, and force push is rejected, regardless of these flags.

### requirements

Model: `RequirementsConfig`.

| Field | Default | Constraints | What it does |
| --- | --- | --- | --- |
| `tests_must_pass` | `true` | bool | Blocks approval, commit, and merge when tests did not pass. |
| `reviewer_must_approve` | `true` | bool | Blocks commit and merge unless the decision is `APPROVED`. |
| `max_iterations` | `3` | integer from 1 through 20 | Caps how many develop, test, and review cycles one task may run. The graph uses the smaller of this value and `workflow.max_iterations`. |
| `require_human_approval_before_merge` | `true` | bool | Asks a human before merge when `merge_to_main` is true. |
| `require_human_approval_before_deploy` | `true` | bool | Asks a human before a deploy command when deploy is permitted. |

The iteration cap used by the graph is the smaller of `autonomy.requirements.max_iterations` and `workflow.max_iterations`, and it is at least 1.
`supervised` still asks before merge when `merge_to_main` is true, even if `require_human_approval_before_merge` is false.

## workflow.yaml

Top-level key: `workflow`.
Model: `WorkflowFile` then `WorkflowConfig`.
Every field has a default, so a present key can be omitted.

| Field | Default | Constraints | What it does |
| --- | --- | --- | --- |
| `max_iterations` | `3` | integer from 1 through 20 | Caps the review loop. The graph uses the smaller of this value and `autonomy.requirements.max_iterations`. |
| `require_plan_approval` | `false` | bool | Stops after planning until a human runs `factory approve`. |
| `llm_timeout_seconds` | `120` | number greater than 0 and at most 3600 | How long one provider HTTP call may run before it fails. |
| `command_timeout_seconds` | `120` | number greater than 0 and at most 3600 | How long one agent shell command or test command may run before it is killed. |
| `approval_timeout_seconds` | `0` | number from 0 through 3600 | How long an interactive approval prompt waits. `0` waits until the person answers. |
| `log_prompts` | `false` | bool | Writes each agent system prompt into the task event log. |
| `diff_char_limit` | `20000` | integer from 1000 through 200000 | Truncates the git diff sent to the reviewer. |
| `context_char_limit` | `16000` | integer from 1000 through 200000 | Truncates the user message sent to an agent. |

`approval_timeout_seconds` of `0` waits for a line when stdin is a terminal.
A timeout, an empty line, or any word other than `approve` or `reject` is not approval.
A non-interactive run does not wait.
It exits with code 2 and leaves the task in `awaiting_approval`.

### agents

Model: `AgentLimits`.
Each value is an integer from 1 through 40.
This is the number of model turns in `AgentRunner`, including tool calls.

| Field | Default | What it does |
| --- | --- | --- |
| `planner_max_turns` | `6` | Stops the planner after this many model replies, including tool calls. |
| `developer_max_turns` | `12` | Stops the developer after this many model replies, including tool calls. |
| `tester_max_turns` | `6` | Stops the tester after this many model replies, including tool calls. |
| `reviewer_max_turns` | `4` | Stops the reviewer after this many model replies, including tool calls. |
| `max_turns` | `12` | Accepted and stored. The workflow reads the four role fields above and does not use this one. |

### test

Model: `TestBehavior`.

| Field | Default | What it does |
| --- | --- | --- |
| `fail_on_missing_tests` | `true` | Accepted and stored, and the workflow does not read it. |

When no test command can be discovered, the test node records `tests_passed` false and continues to review.
`tests_must_pass` then blocks an approval and a commit.

### workspace

Model: `WorkspaceBehavior`.

| Field | Default | What it does |
| --- | --- | --- |
| `root` | `workspaces` | Directory that holds one folder per task. A relative path is resolved from the factory root. |
| `cleanup_on_success` | `false` | After status `completed`, deletes the cloned checkout and keeps `state.json` and `events.jsonl`. |

`--workspace` and `SOFTWARE_FACTORY_WORKSPACE` replace `root` after the YAML is loaded.
The override directory is created if needed.

### git

Model: `GitBehavior`.

| Field | Default | Constraints | What it does |
| --- | --- | --- | --- |
| `protected_branches` | `main`, `master` | list of strings | Extra branch names the workflow will not commit or push. `main` and `master` stay protected even if removed from this list. |
| `branch_prefix` | `factory` | One path segment. No `/`, `..`, or leading `-`. | Names each task branch `<prefix>/<task-id>`. |
| `remote` | `origin` | string | Remote name passed to `git push`. A local path at that remote is not updated. |

`GitWorkspace.is_protected` always treats `main` and `master` as protected, in any letter case, even when they are removed from this list.
Names added here are extra protected branches.
A local path in `origin` is not pushed and does not get a GitHub pull request.
