# Example run records

These are illustrative schemas, not claims of solved benchmark tasks. Replace them
with traces from `reports/results.jsonl` after a real model provider and validated
benchmark dataset are configured.

## Expected success record

Issue: empty input raises an index error. Localization points to the parser and its
callers. The patch adds an empty-input guard. The baseline regression fails and passes
after the patch; the selected passing tests remain green.

## Expected failure record

Issue: an uncommon Unicode case is mishandled. Retrieval points to a neighboring
normalization helper, but the candidate patch still fails the regression. The debugger
records the assertion output and stops after the configured attempt limit.
