# Counterrow

**Find a small database where two SQLite queries disagree.**

A billing query checks whether an order has any items. Replace that check with a join and a single $49 payment can turn into $98. The SQL runs successfully either way.

Counterrow generates test data, runs both queries and removes rows until the difference is easy to inspect. The billing example needs just four rows. You can save them as a regression test or explore them in a standalone HTML report.

[Explore the implementation](https://github.com/devshivshankarofficial/Counterrow/tree/feat/sqlite-counterexamples) · [Review the opening pull request](https://github.com/devshivshankarofficial/Counterrow/pulls)

![Counterrow shows the two items, one order and one payment that double the reported revenue](docs/billing.png)

Python 3.11+ · SQLite 3.37+ · No third-party runtime dependencies · [MIT](LICENSE)
