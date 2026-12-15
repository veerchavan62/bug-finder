# Build playbook review

The phase order is sound: define contracts first, validate benchmarks before agent work,
then add isolation, retrieval, the bounded retry loop, evaluation, and the product shell.
The strongest design decisions are keeping gold patches out of agent inputs, reporting
ablations, limiting retries, and isolating repository test execution.

## Adjustments made in this implementation

- Test changes and implementation gold patches are stored separately. Validation applies
  hidden test changes to the base checkout, confirms the regression fails, identifies a
  bounded set of previously passing tests, applies the source patch, and reruns both sets.
- The code parser uses Python's built-in AST instead of tree-sitter to keep the first
  implementation smaller. The graph resolves calls best-effort, so ambiguous names and
  dynamic dispatch remain limitations.
- The agent loop uses LangGraph and caps attempts at three. The LLM client enforces token,
  cost, and elapsed-time budgets; price rates must be supplied for the selected model.
- The local deterministic hash embedder is a smoke-test fallback, not a semantic vector
  model. Real vector comparisons need a configured embedding implementation.
- API jobs use FastAPI's in-process background task queue and SQLite. This is appropriate
  for a single-user prototype; durable multi-user scheduling remains future work.

## Work still needed for a credible benchmark

Audit every issue/PR link, run the builder against a selected GSoC repository, validate a
useful corpus, and publish no scores until those tasks reproduce. The GitHub relationship
heuristics can miss nonstandard issue links, and pytest test discovery may be too expensive
for some repositories. Review the generated test and gold files before publishing. Keep the
test patch, source gold patch, and hidden tests unavailable to the model context.
