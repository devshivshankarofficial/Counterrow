# Counterrow

[![Test suite](https://github.com/devshivshankarofficial/Counterrow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devshivshankarofficial/Counterrow/actions/workflows/ci.yml)

**Find a small database where two SQL queries disagree.**

A billing query can run without errors and still count one payment twice. Give Counterrow your schema, the original query and a proposed rewrite. It generates inputs, runs both queries and removes rows until the discrepancy is easy to inspect. Keep the result as a regression test or send a reviewer a single offline HTML file.

Python 3.11+ · SQLite by default · [PostgreSQL and MySQL](docs/servers.md) with optional drivers

[Quick start](#quick-start) · [Bring your own queries](#test-your-own-queries) · [Python API](#use-as-a-library) · [How it works](docs/design.md) · [Contributing](CONTRIBUTING.md)

![A Counterrow report showing how a second item turns 4900 cents into 9800 cents](docs/billing.png)

## Quick start

[Download the source ZIP](https://github.com/devshivshankarofficial/Counterrow/archive/refs/heads/main.zip), extract it and open a terminal in the folder containing `pyproject.toml`. You need Python 3.11 or newer with SQLite 3.37 or newer. No package installation or database server is required.

**macOS and Linux**

~~~sh
python3 -m counterrow demo --report demo.html
~~~

**Windows PowerShell**

~~~powershell
py -3 -m counterrow demo --report demo.html
~~~

Look for **Demo passed** and open `demo.html` in a browser. The demo finds a missing sale caused by a NULL refund, then checks the fix on all 35 valid inputs in its small search space. A successful demo exits with 0. Omit `--report` to rerun without writing a file.

For the remaining examples on Windows, replace `python3` with `py -3` and run each command on one line without the trailing backslashes.

### Take Counterrow to another computer

Run `python3 scripts/build_zipapp.py` from the source folder. Copy just `dist/counterrow.pyz` to any machine with a compatible Python and SQLite. The archive includes the demo and offline report template. Bring your own case folder to test other queries.

~~~sh
python3 counterrow.pyz demo
python3 counterrow.pyz check path/to/case --report review.html
~~~

## PostgreSQL and MySQL

Run both queries on the same native engine. Counterrow uses the server's catalog, constraints, SQL dialect and comparison rules when executing each query. The default SQLite mode still needs no extra packages.

**Use a disposable test server with trusted SQL.** Counterrow creates a temporary PostgreSQL schema or a fresh MySQL database. It never needs a connection to production. See the [server setup and permissions guide](docs/servers.md) for the environment variables and local Docker examples.

~~~sh
python3 -m pip install ".[postgres,mysql]"
counterrow check examples/billing --engine postgres --report pg.html --sql pg.sql
counterrow check examples/billing --engine mysql --report mysql.html --sql mysql.sql
~~~

Each command returns 1 for the intentional billing discrepancy. The exported scripts use the selected engine's SQL syntax. For the Python API, pass `engine="postgres"` or `engine="mysql"` to `check`.

## Find the billing bug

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

### Open the failure in a SQLite client

Use `--save-db` to turn the saved rows into a database you can inspect in DB Browser for SQLite, DBeaver or the SQLite shell. You can also pass this option directly to the initial search.

~~~sh
python3 -m counterrow check examples/billing --data out/rows.sql --save-db out/billing.sqlite
~~~

The command returns **1** because it reproduced the bug. Open `out/billing.sqlite` and run this query to see which rows the join created.

~~~sql
SELECT p.id AS payment, i.id AS item, p.cents
FROM payments AS p
JOIN items AS i ON i.order_id = p.order_id
ORDER BY p.id, i.id;
~~~

| payment | item | cents |
| ---: | ---: | ---: |
| 1 | 1 | 4900 |
| 1 | 2 | 4900 |

Both rows point to payment 1. The database contains the reduced input and its schema. Choose a fresh filename for each export. Counterrow refuses to overwrite an existing file.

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
| `schema.sql` | Table definitions for your engine, optionally indexes and views |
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

The sampler reads database schema metadata and looks for literals in common predicates. It tries empty tables, repeated values, NULLs, shared parents and missing children. Use domains to steer it toward business rules. Check the coverage summary for tables that stayed empty.

| Goal | Options |
| --- | --- |
| Generate edge cases | Default, or set `--seed` and `--trials` |
| Check all row multisets within a bound | `--exhaustive N` with domains for every writable column |
| Reduce an existing failure | `--data fixture.sql` with INSERT statements |
| Override a query file | `--before FILE` or `--after FILE` |
| Choose result semantics | `--mode bag`, `--mode set` or `--mode ordered` |
| Open the reduced input in SQLite | `--save-db FILE` |
| Write evidence | `--report FILE`, `--sql FILE`, `--save-data FILE` |
| Integrate with another tool | `--json` |

The default **bag** comparison keeps duplicate counts and ignores output order. **Set** ignores duplicate counts too. **Ordered** compares rows by position. Use a complete, deterministic sort order for that mode. All modes compare values by position and the value types returned by the database driver. Column aliases may change. An integer 1 and a real 1.0 differ.

Exit codes are **0** for no difference found, **1** for a reproducible difference and **2** for an error. A successful sample cannot establish equivalence. Use [the search and limits guide](docs/design.md) to interpret the evidence.

## Use as a library

To install the library and the `counterrow` command, run these commands in a virtual environment from the project root. After installation, the demo works from any directory.

~~~sh
python3 -m pip install .
counterrow demo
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

The default suite uses in-memory SQLite databases. [Server tests](docs/servers.md) run against PostgreSQL 16 and MySQL 8.4 in CI. [The design guide](docs/design.md) covers reduction guarantees, safety, the JSON format and optional browser tests. [CI](.github/workflows/ci.yml) checks the package, examples and offline report.

Use trusted SQL and synthetic or redacted inputs. Reports embed query text, domains and example data. Exported databases contain the reduced rows in plain SQLite format. Review them before sharing.

[MIT license](LICENSE)
