# End-to-end flow

One `factory run` handles one task.
The process loads configuration, checks providers, builds a LangGraph workflow, and walks that graph until it ends or waits for a human.

## Entry

`factory` is the console script in `pyproject.toml`.
It calls `app` in `src/software_factory/cli/main.py`.
`python -m software_factory` reaches the same `app` through `src/software_factory/__main__.py`.

`run` in `cli/main.py` is the command that starts work.
It calls `load_settings` and `apply_workspace_override` in `src/software_factory/config/loader.py`.
Those functions read `config/models.yaml`, `config/autonomy.yaml`, and `config/workflow.yaml` into a `Settings` object from `src/software_factory/config/schema.py`.
`collect_startup_errors` then checks that each role's provider can be used.
A missing key or an unreachable Ollama server exits before any clone.

`run` constructs a `WorkflowRunner` from `src/software_factory/workflow/runner.py` and calls `start`.

## Issues

`factory issues --repo` takes one pass over the open issues on a target repository.
The command is `issues` on `app` in `src/software_factory/cli/main.py`.
`--repo` accepts an `https` GitHub URL, an `ssh://` GitHub URL, or a `git@github.com:owner/repo.git` URL.
`github_ssh_url` in `src/software_factory/repository/git.py` turns those three forms into the same `owner/repo` repository.
`run_issue_pass` in `src/software_factory/issues.py` asks `GhIssueTracker` for that repository's labels.
`GhIssueTracker` keeps requesting the next page of labels until GitHub has no further page.
A `ready-for-agent` label after the first 200 labels is still found.
A local path is rejected before any issue is read, and the command exits 1.
A URL that is not a GitHub URL is rejected before any issue is read, and the command exits 1.
When the repository has no `ready-for-agent` label, the command does not list or change issues, and it exits 0.
When that label is present, the command lists open issues once through `GhIssueTracker.list_issues`.
`GhIssueTracker` keeps requesting the next page of open issues until GitHub has no further page.
A ready issue after the first 200 open issues is still taken.
An open issue without `ready-for-agent` is left alone, including an issue labeled only `bug`.
An issue labeled `factory:running` is not taken.
When no eligible issue remains, the command exits 0 and does not check providers.
An eligible issue is labeled `ready-for-agent` and is not labeled `factory:running`.
An assigned issue is eligible.
An issue with a title and an empty body is eligible, and its task text is the title alone.
Otherwise the task text is the title, a blank line, and then the body.
The title and the body are kept as GitHub returned them.
A ready bug is taken before an older ready issue that is not a bug.
The older bug is taken before a newer bug.
After the bugs, the older non-bug is taken before the newer non-bug.
Provider checks run through `_require_providers` after an eligible issue is known and before the first claim.
A failed provider check exits before any issue is labeled.
When `factory:running` is missing from the repository, the command creates that label before the first claim.
The command adds `factory:running` and then removes `ready-for-agent`.
The existing factory starts only after that claim and performs the task.
The queue does not ask for an interactive approval.
On exit 0, the command comments with the task id, the branch `factory/<task-id>`, and the words that the run completed.
The issue is closed only after that comment succeeds.
The next issue starts when the previous run exits 0.
On exit 1, the command comments that the run failed, with the task id and the branch `factory/<task-id>`, leaves the issue open, and exits 1.
When the factory start raises, the command posts that same failure comment, leaves the issue open, does not start the next issue, and exits 1.
When the start returns no task id, the comment uses the id the queue generated for that run.
`KeyboardInterrupt` and `SystemExit` are not turned into that failed comment.
On exit 2, the command comments that the run is waiting for `factory approve <task-id>`, with the task id and the branch, leaves the issue open, and exits 2.
The pass stops after exit 1 or exit 2, and the next issue does not start.
A failed comment stops the pass without closing the issue, and the command exits 1.
A failed close after a completed comment stops the pass, and the command exits 1.
The next issue does not start when a comment fails or when a close fails.
The command returns after that single pass.
It does not watch for new issues.
A later pass leaves a claimed issue alone until a person removes `factory:running` and adds `ready-for-agent` again.

## Objects created for a run

`WorkflowRunner.__init__` builds four collaborators and stores them on a `Runtime` dataclass in `src/software_factory/workflow/runtime.py`.

`ProviderFactory` in `src/software_factory/providers/factory.py` builds one `LLMProvider` per role from `Settings.models`.
`create_provider` returns `OpenAIProvider`, `GeminiProvider`, `OllamaProvider`, or `MockProvider`.
Each implements `generate` from `src/software_factory/providers/base.py`.

`PermissionManager` in `src/software_factory/security/permissions.py` answers `check`, `require`, `evaluate_merge`, and `evaluate_deploy`.
A permission set to false always denies the action.
`Decision` carries `allowed`, `reason`, and `needs_human`.

`TaskLogger` in `src/software_factory/logging_utils.py` appends JSONL events to `workspaces/<task-id>/events.jsonl`.
`redact` strips secrets before a line is written.

`StateStore` in `src/software_factory/workflow/persistence.py` writes `workspaces/<task-id>/state.json` after each graph node.

`build_graph` in `src/software_factory/workflow/graph.py` compiles a LangGraph `StateGraph` whose state type is `FactoryState` in `src/software_factory/workflow/state.py`.
Every node is a method on `WorkflowNodes` in `src/software_factory/workflow/nodes.py`.
A node returns a partial dict.
LangGraph merges that dict into `FactoryState`.
The `next_action` field chooses the following node.
`wait` ends the graph so a human can resume it later.

`start` calls `initial_state`, which stores the task text, the repo source, iteration `1`, and `resume_node` `initialize`.

## Graph

```text
START
  -> router
  -> initialize
  -> inspect
  -> plan
  -> plan_gate
  -> develop
  -> test
  -> review
       -> develop          (CHANGES_REQUESTED, under the iteration cap)
       -> commit           (APPROVED)
       -> halt             (REJECTED, or the iteration cap)
  -> push                  (only when commit_changes and push_branches allow it)
  -> pull_request          (only when create_pull_requests allows it)
  -> merge_gate
  -> finalize
  -> END
```

`router` reads `resume_node` and jumps there.
A new task starts at `initialize`.
`factory resume` and `factory approve` load the saved state and enter at the saved node.

`WorkflowRunner._execute` streams node updates, prints `[stage]`, and saves state once `workspace_path` exists.

## initialize

`WorkflowNodes.initialize` checks `create_branches` through `PermissionManager`.
It then calls `RepositoryManager.create` in `src/software_factory/repository/manager.py`.

`RepositoryManager` keeps one git checkout per repository under `workspaces/checkouts/`.
The first task clones the `--repo` path or URL into that directory.
A lock file next to the checkout, `workspaces/checkouts/<slot>.lock`, records the task id that holds the slot.
The lock stays outside the git tree so it does not show up as an uncommitted change.
A later task rewrites that lock when the recorded task is finished and the working tree is clean, then fetches the default branch and fast-forwards it, and starts `factory/<task-id>` from there.
The default branch is the remote `HEAD`, which is `main` or `master` for a normal GitHub repository.
A slot stays taken while its task is `running`, `awaiting_approval`, or `failed`, while its `state.json` is missing, or while another task has left uncommitted changes.
A second checkout is cloned only in those cases.
A local source is cloned, so uncommitted files stay in the source tree.
`GitWorkspace` in `src/software_factory/repository/git.py` creates the branch `factory/<task-id>`.
The manager writes `workspaces/<task-id>/.software-factory.json` so later cleanup can recognize a factory-owned task directory.
`next_action` becomes `inspect`.

## inspect

`inspect` calls `inspect_repository` in `src/software_factory/repository/inspect.py`.
That function lists the tree, records language markers, suggests test commands, and reads `AGENTS.md` or `agents.md` plus a README excerpt.
The instructions are stored on the state as `project_instructions`.
No model is called.
`next_action` becomes `plan`.

## plan

`plan` builds a `PlannerAgent` from `src/software_factory/agents/planner.py`.
`WorkflowNodes._agent` loads `prompts/planner.md` with `load_prompt` and appends the target `AGENTS.md` with `build_system_prompt`, both in `src/software_factory/agents/prompts.py`.
`build_agent_tools` in `src/software_factory/tools/registry.py` gives the planner read-only filesystem tools and read-only git tools.
`planner_input` in `src/software_factory/agents/context.py` sends the task text and the repository summary, not the whole tree.

`PlannerAgent.create_plan` calls `AgentRunner.run` in `src/software_factory/agents/runner.py`.
The runner sends `ChatMessage` objects to `provider.generate`.
`parse_agent_action` in `src/software_factory/agents/parsing.py` accepts either a tool call or a final object.
Tool calls go to `ToolRegistry.execute`.
A final object is validated as `ImplementationPlan` in `src/software_factory/agents/schemas.py`.
That plan includes steps, files, a testing strategy, risks, and `acceptance_criteria`.
`next_action` becomes `plan_gate`.

## plan_gate

If `workflow.require_plan_approval` is false, `plan_gate` sets `next_action` to `develop`.
If it is true and no approval is recorded, the node sets `status` to `awaiting_approval` and `next_action` to `wait`.
The graph ends.
`cli/main.py` prints the plan and, on a terminal, accepts only the exact words `approve` and `reject`.
`factory approve` calls `WorkflowRunner.decide`, which uses `record_human_decision` in `src/software_factory/security/approval.py` and resumes the graph.
A rejection sets `next_action` to `halt`.

## develop

`develop` builds a `DeveloperAgent` from `src/software_factory/agents/developer.py`.
Its tool registry adds `write_file`, `replace_in_file`, `delete_file`, and `run_command`.
`developer_input` includes the task, the plan, prior review feedback, and test results.
`AgentRunner` loops until the model returns a `DeveloperReport` or the turn limit in `workflow.yaml` is hit.

The node then ignores the model's file list.
`GitWorkspace.changed_files` records what actually changed.
`next_action` becomes `test`.

Every tool path goes through `resolve_in_workspace` in `src/software_factory/security/sandbox.py`.
Shell commands go through `assert_shell_command_safe`.
That blocks paths outside the workspace, git writes, force pushes, and known deploy commands.
`scrub_env` removes secrets from the command environment.
`PermissionManager` still has to allow `modify_files` or `run_commands`.
`delete_file` also needs a prior approval record for that path.

## test

`test` checks `run_tests`.
`suggest_test_commands` and `choose_primary` in `src/software_factory/repository/discover.py` pick a command from files already in the repository.
`TerminalTools.run_argv` in `src/software_factory/tools/terminal.py` runs that command in the workspace and keeps the exit code.

`looks_environmental` in `src/software_factory/workflow/actions.py` treats a missing interpreter or a missing pytest as an environment failure.
That path sets `status` to `failed` and does not ask the developer to retry.
A normal failure sets `tests_passed` to false and continues.

`_analyze_tests` then asks `TesterAgent` in `src/software_factory/agents/tester.py` to explain the output.
The tester's `passed` field does not overwrite the exit code.
`next_action` becomes `review`.

## review

`review` builds a diff with `diff_packet` in `src/software_factory/workflow/actions.py`.
`ReviewerAgent` in `src/software_factory/agents/reviewer.py` receives the task, the plan's acceptance criteria, the developer report, the test exit code, and the diff.
It returns a `ReviewResult` whose `decision` is `APPROVED`, `CHANGES_REQUESTED`, or `REJECTED`.

If the model says `APPROVED` while `tests_must_pass` is set and the tests did not pass, the node changes the decision to `CHANGES_REQUESTED`.

`APPROVED` sets `next_action` to `commit`.
`REJECTED` sets `status` to `rejected` and `next_action` to `halt`.
`CHANGES_REQUESTED` increments `iteration` and sets `next_action` to `develop`, until `iteration` reaches `max_iterations` from `effective_max_iterations`.
At the cap, `status` becomes `incomplete` and `next_action` becomes `halt`.
The branch is left in place.

## commit, push, pull request

`commit` refuses to continue when required tests have not passed or the review is not `APPROVED`.
If `commit_changes` is disabled, it skips the commit and goes to `finalize`.
Otherwise `GitWorkspace.commit_all` stages the workspace, unstages `__pycache__` and `.pytest_cache`, and commits on the task branch.
`commit_all` refuses to run while `HEAD` is `main`, `master`, or another protected branch.
`GitWorkspace.run` rejects `--force` and refspecs that start with `+`.

If the commit created a new revision and `push_branches` is allowed, `next_action` is `push`.
`push_branch` in `workflow/actions.py` runs `git push` with an explicit `branch:branch` refspec.
Before that push, a GitHub `origin` using `https://` or `ssh://` is rewritten to `git@github.com:owner/repo.git`.
A local `origin` is left unchanged and is not pushed.
A failed remote push sets `status` to `failed` with `resume_node` `push`.

`_after_push` chooses `pull_request` when `create_pull_requests` is allowed, otherwise `merge_gate`.
`create_pull_request` writes a draft under the task directory and calls `gh` only when `origin` is a remote URL.

## merge_gate and finish

`merge_gate` calls `PermissionManager.evaluate_merge`.
`merge_to_main: false` skips the merge and goes to `finalize`.
Supervised mode, and any level with `require_human_approval_before_merge`, sets `needs_human` and ends the graph on `wait` until `factory approve` resumes it.
A recorded rejection keeps the branch and still goes to `finalize`.
An allowed merge calls `merge_pull_request`, which uses `gh pr merge` and does not commit onto a protected branch itself.

`finalize` sets `status` to `completed` unless the state is already `rejected`, `failed`, or `incomplete`.
It stores a `final_result` summary.
`halt` is the terminal node for failure, rejection, and an unfinished iteration cap.
A `failed` task keeps its `resume_node`, so `factory resume` retries that stage.
`completed`, `incomplete`, and `rejected` do not resume.

If `workflow.workspace.cleanup_on_success` is true, `WorkflowRunner._maybe_remove_checkout` deletes only `workspaces/<task-id>/repo` after a completed run.
`state.json` and `events.jsonl` stay.

## Exit

`exit_code_for` in `workflow/runner.py` returns `0` for `completed`, `2` for `awaiting_approval`, and `1` for every other status.
`factory status`, `inspect`, and `diff` only read `StateStore` and `GitWorkspace`.
They do not start the graph.
