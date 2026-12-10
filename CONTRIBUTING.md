# Contributing

Issues and pull requests are welcome. Please keep changes focused, include tests, and say in
the pull request what you changed and how you checked it.

Security problems: please do not open a public issue. Use **Security → Report a
vulnerability** on GitHub instead.

## Development setup

Start the stack as described in [Run it](README.md#run-it). Lint, type checks and tests run in
the devtools container against the stack's PostgreSQL (the `extraction_test` database), so they
never touch a deployment's data:

```bash
scripts/check.sh
```

Browser tests: `scripts/e2e.sh`. Load test: `scripts/loadtest.sh`.

## Dependencies

Python dependencies are locked with hashes. Edit the `requirements*.in` files, then regenerate
the locks with `scripts/lock.sh` (the command is in the comment at its top). Use releases that are at least a week old.

## Evaluation

Changes to prompts, OCR or models should be measured with the evaluation in `evals/` and the
numbers added to the results, including regressions.
