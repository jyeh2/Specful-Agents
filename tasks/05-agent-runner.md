# 5. Agent runner

**Module:** `specful/agents.py`. **Error:** `AgentError`, for bad
configuration only. A failing agent is a normal result.

## Goal

Run one or more command-line coding agents on the same problem, each in its
own sandbox and in parallel, with only the prompt. Record what each did.

## Interface

```python
load_agents(config_path: str | Path) -> dict[str, AgentConfig]

@dataclass
class AgentConfig:
    name: str
    command: list[str]
    timeout: float           # seconds, default 1800

run_attempt(project: Project, grader: Grader, agent: AgentConfig,
            work_dir: str | Path, attempt_id: str,
            prompt: str | None = None) -> Attempt

run_attempts(project: Project, grader: Grader, agents: list[AgentConfig],
             work_dir: str | Path, prompt: str | None = None) -> list[Attempt]

@dataclass
class Attempt:
    id: str
    problem_id: str
    agent: str
    status: str              # "finished" | "failed" | "timeout"
    exit_code: int | None
    duration_seconds: float
    started_at: str          # ISO 8601 UTC, ending in "Z"
    sandbox_path: Path
    transcript_path: Path
    changed_paths: list[str]
    diff: str
    def to_dict(self) -> dict: ...
```

## Rules

### Configuration

1. Agents are the `[agents.<name>]` tables in the config file. The name must
   match `^[a-z0-9][a-z0-9-]*$`.
2. `load_agents` raises `AgentError` in each of these cases:
   - `command` is missing, or isn't a non-empty list of strings;
   - no item in `command` contains `{prompt}` or `{prompt_file}`;
   - `timeout` is present but isn't a positive number;
   - an agent name is invalid.

   No `[agents]` table at all gives an empty dict.

### Running one attempt

3. `run_attempt`:
   1. creates a sandbox named `attempt_id` at `grader.base_commit`;
   2. runs the agent's command in it;
   3. records the result.

   It doesn't destroy the sandbox, because the judge needs it.
4. In every command item:
   - the prompt is `prompt` when given (brief 9 adds recalled lessons to
     it), otherwise `grader.prompt`;
   - the prompt is always saved at `work_dir/prompts/<attempt id>.md`,
     outside the sandbox;
   - `{prompt}` is replaced by the prompt text;
   - `{prompt_file}` is replaced by the absolute path of that file.
5. **The agent sees only the prompt.**
   - The command runs with the sandbox as its working folder.
   - Its environment is the current one, plus `project.env`, minus every
     variable whose name starts with `SPECFUL_`, minus `SNYK_TOKEN`, and
     minus every variable Specful itself loaded (importing Cognee loads
     `.env`, with the LLM key, into the environment) (amended 2026-12-15).
   - Grader files are never in the sandbox while the agent runs.
6. Everything the agent prints (both streams, in order) is saved to
   `work_dir/transcripts/<attempt id>.log`.
7. `status` and `exit_code`:

   | What happened | `status` | `exit_code` |
   |---|---|---|
   | Exit code 0 | `"finished"` | `0` |
   | Any other exit code | `"failed"` | that code |
   | Ran longer than `timeout` | `"timeout"` | `None` |
   | Command couldn't start | `"failed"` | `None` |

   On a timeout, the agent and every process it started are stopped. When
   the command couldn't start, the transcript holds the error message.
8. `changed_paths` and `diff` are read from the sandbox after the agent
   stops, whatever its status (see brief 3).
9. `run_attempt` raises nothing because of the agent's behaviour. Only
   sandbox creation errors (`SandboxError`) propagate.

### Running several agents

10. `run_attempts` runs the agents at the same time. It returns their
    attempts in the same order as `agents`.
11. Each attempt id is `<problem id>-<agent name>-<n>`, where n is the
    smallest number from 1 up whose sandbox folder and transcript don't exist
    yet.
12. One agent failing, crashing or timing out doesn't affect the others.

### Command line

13. The `run` command, which runs, judges and saves attempts, is defined in
    brief 7.
