# Architecture

## Pipeline

```mermaid
flowchart LR
  ingest[Ingest repository] --> graph[Build code graph]
  graph --> retrieval[Retrieve relevant code]
  retrieval --> localizer[Localize likely fault]
  localizer --> patcher[Propose patch]
  patcher --> tester[Run tests in isolated sandbox]
  tester -->|pass| report[Report diff and results]
  tester -->|fail| debugger[Analyze failure]
  debugger --> patcher
```

The benchmark builder supplies an issue description and a pinned base commit. Ingest
extracts source structure; graph and retrieval provide evidence to the localizer. The
patcher proposes a diff, and the tester applies it in an isolated environment. On test
failure, the debugger summarizes evidence for a bounded retry. The final report records
the patch, test outcomes, and run metadata.

## Data contracts

- `Task` identifies a repository, base commit, issue description, and known failing and
  passing tests. Gold patches and hidden tests belong only in evaluation storage.
- `Patch` contains a unified diff and the paths it changes.
- `TestResult` records pass/fail status, failed test identifiers, and captured output.
- `RunReport` summarizes a run's status, attempts, patch, test result, and explanation.

Public model changes should be coordinated with callers once downstream modules exist.
