# Contributing to Counterrow

A small SQL example is one of the most useful contributions you can make. Good examples often start with a rewrite you expected to be harmless.

## Report a discrepancy

Include the table definitions, both queries, the comparison mode and the result you expected. If the sampler missed an input, include a few INSERT statements that demonstrate the difference. If a generated input looks wrong, include the seed and any explicit domains.

Use invented data. Remove customer information and internal identifiers from SQL, HTML and JSON before opening a public issue.

Include the output of this command so others can reproduce SQLite-specific behavior.

~~~sh
python3 -c "import sys, sqlite3; print(sys.version, sqlite3.sqlite_version)"
~~~

## Change the code

1. Start a branch from main and add a regression test that demonstrates the behavior.
2. Keep the runtime dependency-free. Exercise the actual SQLite connection when testing SQL semantics.
3. Run the suite from the checkout with `python3 -m unittest discover -v`.
4. For report changes, follow the [browser checks](docs/design.md#development-checks) and verify the offline download.
5. In the pull request, explain which query pair or input motivated the change and show the result before and after it.

For a small new example, follow [refunds](examples/refunds). A finite domain with a hand-checkable count makes the search especially easy to review.
