# forge-control

The orchestration and intelligence layer of ForgeOS. Importable Python package: `forge_control`.

## Responsibility

| Owns | Does **not** own |
|---|---|
| Agent interface + registry | Users, sessions, authentication |
| Workflow definitions (+ engine, Phase 3) | Authorization / tenant checks |
| AI provider abstraction | Database access |
| Decision-engine abstraction (mock, rules, JEV boundary) | HTTP / FastAPI |
| Tool interface + least-privilege registry | GitHub tokens or any credential storage |
| Execution adapter interface | UI |

forge-api authorizes every request **before** building an `ExecutionContext` and calling into this
package. This package has **no third-party runtime dependencies**, and a test
(`scripts/check_boundaries.py`) fails if it ever imports forge-api, web frameworks or DB drivers.

## Layout

```
forge_control/
  contracts.py      ExecutionContext, StepInputs/StepResult/StepStatus, RepoReader & EventSink ports
  repository.py     Read-only repository snapshot contracts (RepositorySnapshotReader, SnapshotInfo, ...)
                    and the shared path/exclusion policy used by ingestion
  registry/         Generic strict Registry[T] (shared by every extension point)
  agents/           Agent ABC, AgentSpec, AgentRegistry
  workflows/        StepDef, WorkflowDefinition, WorkflowRegistry
  decisions/        DecisionEngine ABC, Decision types, MockDecisionEngine
  providers/        LLMProvider ABC, request/response types, MockProvider
  tools/            Tool ABC, ToolSpec, ToolRegistry (permission-checked resolve)
  execution/        ExecutionRunner ABC, ExecutionRequest (path-validated), ResourceLimits, DisabledRunner
```

## Key interfaces

```python
class Agent(ABC):
    spec: ClassVar[AgentSpec]          # key, name, description, capabilities, required_tools
    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult: ...

class LLMProvider(ABC):
    name: str
    def complete(self, request: CompletionRequest) -> Completion: ...   # raises ProviderError

class DecisionEngine(ABC):
    name: str
    def decide(self, request: DecisionRequest) -> Decision: ...         # raises DecisionError

class Tool(ABC):
    spec: ToolSpec                      # key, description, permissions
    def invoke(self, args: Mapping[str, Any]) -> ToolResult: ...

class ExecutionRunner(ABC):
    mode: ExecutionMode
    def run(self, request: ExecutionRequest) -> ExecutionResult: ...
```

## Mocks are labelled

`MockProvider` and `MockDecisionEngine` set `simulated=True` and prefix text with `[MOCK]`.
`DisabledRunner` reports `executed_code=False`. The UI must surface these flags.

## Extending (summary — full guide in `docs/extending.md`)

```python
from forge_control.agents import Agent, AgentSpec, AgentRegistry

class MyAgent(Agent):
    spec = AgentSpec(key="my_agent", name="My Agent", description="...")
    def run(self, ctx, inputs): ...

registry = AgentRegistry()
registry.add(MyAgent)
```

## Tests

```powershell
python -m uv run pytest forge-control/tests
```
