# Counterrow

**Find a small database where two SQLite queries disagree.**

A billing query can run without errors and still count one payment twice. Give Counterrow your schema, the original query and a proposed rewrite. It generates inputs, runs both queries and removes rows until the discrepancy is easy to inspect. Keep the result as a regression test or send a reviewer a single offline HTML file.

Python 3.11+ · SQLite 3.37+ · Standard library only · Runs locally

[Quick start](#find-the-bug-in-one-command) · [Bring your own queries](#test-your-own-queries) · [Python API](#use-as-a-library) · [How it works](docs/design.md) · [Contributing](CONTRIBUTING.md)

![A Counterrow report showing how a second item turns 4900 cents into 9800 cents](docs/billing.png)

## Find the bug in one command

Run the included billing example from the project root.

~~~sh
python3 -m counterrow check examples/billing \
  --report out/billing.html --sql out/replay.sql --save-data out/rows.sql
~~~

Expect exit code **1**. The example intentionally contains a bug. Open `out/billing.html` in a browser and uncheck either item. The two totals now agree. Reset the example and switch between the Before and After tabs to see why.

The original query uses `EXISTS` to check whether an order has an item. The rewrite joins each payment to every item on that order. One payment of $49 now appears twice.

| Input | Original | Rewrite |
| --- | ---: | ---: |
| One payment of $49, two items | $49 | **$98** |
| One payment of $49, one item | $49 | $49 |

The four rows in `out/rows.sql` reproduce the problem. `out/replay.sql` also includes the schema and both queries. Run it in an empty SQLite database with the optional SQLite shell.

~~~sh
sqlite3 -header -column :memory: < out/replay.sql
~~~

## Catch the fix that passes the test

Changing the sum to `SUM(DISTINCT p.cents)` looks convincing. It even passes the new regression test.

~~~sh
python3 -m counterrow check examples/billing \
  --data out/rows.sql --after examples/billing/almost.sql
~~~

Now check every valid input of up to five total rows from [a small set of possible values](examples/billing/finite.json).

~~~sh
python3 -m counterrow check examples/billing \
  --domains examples/billing/finite.json --exhaustive 5 \
  --after examples/billing/almost.sql --report out/almost.html
~~~

Counterrow finds the reverse error. Two separate payments of $49 for one item produce only $49 in revenue. The amounts are equal, but both payments count.

[The corrected query](examples/billing/fixed.sql) joins each payment to a list of unique order IDs. It keeps every payment exactly once for orders with items.

~~~sh
python3 -m counterrow check examples/billing \
  --domains examples/billing/finite.json --exhaustive 5 \
  --after examples/billing/fixed.sql
~~~

All **101 valid inputs** match. You can check the count by hand. Without an order, only the empty database is valid. With the order, each of two items can be present or absent. Each of two payment IDs has five possibilities, including absence. That gives 1 + 2² × 5² = 101.

This covers exactly the stated search space. Larger orders, other values and other SQL engines remain untested.

## Test your own queries

Create a directory containing three UTF-8 files.

| File | Contents |
| --- | --- |
| `schema.sql` | SQLite table definitions, optionally indexes and views |
| `before.sql` | One deterministic read-only reference query |
| `after.sql` | One deterministic read-only candidate query |
| `domains.json` (optional) | Allowed input values keyed by exact table and column name |

For example, this file sets the values to try in two order columns.

~~~json
{
  "orders.state": ["pending", "paid", "refunded", null],
  "orders.total_cents": [0, 1, 4999, 5000, 5001]
}
~~~

~~~sh
python3 -m counterrow check path/to/case --seed 42 --trials 1000 --report out/review.html
~~~

The sampler reads SQLite schema metadata and looks for literals in common predicates. It tries empty tables, repeated values, NULLs, shared parents and missing children. Use domains to steer it toward business rules. Check the coverage summary for tables that stayed empty.

| Goal | Options |
| --- | --- |
| Generate edge cases | Default, or set `--seed` and `--trials` |
| Check all row multisets within a bound | `--exhaustive N` with domains for every writable column |
| Reduce an existing failure | `--data fixture.sql` with INSERT statements |
| Override a query file | `--before FILE` or `--after FILE` |
| Choose result semantics | `--mode bag`, `--mode set` or `--mode ordered` |
| Write evidence | `--report FILE`, `--sql FILE`, `--save-data FILE` |
| Integrate with another tool | `--json` |

The default **bag** comparison keeps duplicate counts and ignores output order. **Set** ignores duplicate counts too. **Ordered** compares rows by position. Use a complete, deterministic sort order for that mode. All modes compare values by position and SQLite storage class. Column aliases may change. An integer 1 and a real 1.0 differ.

Exit codes are **0** for no difference found, **1** for a reproducible difference and **2** for an error. A successful sample cannot establish equivalence. Use [the search and limits guide](docs/design.md) to interpret the evidence.

## Use as a library

To install the library and the `counterrow` command in your Python environment, run

~~~sh
python3 -m pip install .
~~~

~~~python
from counterrow import Case, check
from counterrow.output import fixture_sql

case = Case(
    schema="CREATE TABLE signups(age INTEGER NOT NULL)",
    before="SELECT age FROM signups WHERE age >= 18",
    after="SELECT age FROM signups WHERE age > 18",
)

result = check(case, domains={"signups.age": [17, 18, 19]}, exhaustive=2)
assert result.different
print(fixture_sql(result))  # A single row with age 18
~~~

## More cases to try

| Example | What goes wrong |
| --- | --- |
| [Refunds](examples/refunds) | A NULL in a subquery changes `NOT IN` semantics |
| [Outer join](examples/outer-join) | Moving a filter into `WHERE` drops accounts with zero open tickets |
| [Time window](examples/boundary) | `BETWEEN` includes midnight at the end of a half-open interval |
| [Existing billing fixture](examples/billing/incident.sql) | `--data` reduces 15 supplied rows to four |

## Development

~~~sh
python3 -m unittest discover -v
~~~

The integration tests use real in-memory SQLite databases. [The design guide](docs/design.md) covers reduction guarantees, safety, the JSON format and optional browser tests. [CI](.github/workflows/ci.yml) checks the package, examples and offline report.

Use trusted SQL and synthetic or redacted inputs. Reports embed query text, domains and example data. Review them before sharing.

[MIT license](LICENSE)
