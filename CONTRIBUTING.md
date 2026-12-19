# Contributing

Bug reports and pull requests in English or Portuguese are welcome.
Relatos e contribuições em português são bem-vindos. Use somente dados fictícios.

## Report a mismatch safely

Create the smallest **synthetic** case you can. Replace every prompt, response,
identifier, URL, error message and path before sharing. Never attach a real
provider export, retry file, billing record or API key. Include the Python
version, operating system, command, expected outcome and redacted report.
Do not use a public issue to disclose sensitive data.

Keep the original provider structure when creating fixtures. A missing field,
an explicit null and an empty object can mean different things. Cite the
relevant section in [OpenAI's Batch guide](https://developers.openai.com/api/docs/guides/batch)
or [Anthropic's batch guide](https://platform.claude.com/docs/en/build-with-claude/batch-processing).
For stop reasons, see [Claude's documentation](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons).

## Run the tests locally

Use Python 3.10 or newer in the checkout. The tests need no provider account,
network connection or additional Python packages.

```sh
python -m unittest discover -v
```

For reader, grouping or export changes, run `python -m benchmarks.smoke`.
It uses roughly 80 MB of temporary space. Compare the verified row count and
ordering, not raw speed across different machines. Keep new examples under
`examples/` and update both READMEs when behavior changes.

## Focused contributions

- **Cross-platform fixtures.** Add an input with CRLF and UTF-8 non-ASCII
  text, a result without a final newline, and an escaped Unicode ID that
  matches the decoded input. Verify the original expired bytes except for LF.
- **New response formats.** Document a currently unrecognized provider
  envelope and add a failing test to `tests/test_providers.py`. Include
  its malformed counterpart. Cases without reliable completion evidence
  should stay `unverified`.
- **Provider count edge cases.** Compare public documentation on canceled
  batches with synthetic metadata in `tests/test_cli.py`. Distinguish missing
  results from explicitly canceled requests, including partially finished jobs.
- **Documentation.** Add a small CI example that preserves the exit code,
  keeps sensitive files out of artifacts, and handles an empty retry selection.
  Explain the same workflow in English and Portuguese.

## Review expectations

Keep one change per pull request. Describe the user-visible problem, the
failing case, the test commands you ran and the limitations that remain.
Preserve deterministic output, no network calls, no third-party runtime
dependencies and no writes on a default audit. Do not expand retry eligibility
without first discussing evidence of the failure mode and double-billing risk.
Never use real credentials or chargeable requests for a test.
