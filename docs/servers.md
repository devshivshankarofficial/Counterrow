# PostgreSQL and MySQL

Each run compares two queries on **one engine**. Both statements execute on that server. The tool does not translate a query between dialects or compare results from different engines.

Use a disposable database server and trusted SQL. The SQL parser checks common mistakes but cannot isolate arbitrary SQL, stored functions or extensions. Keep production credentials and customer data out of these runs.

## Run the included example

From a checkout in a Python 3.11+ virtual environment, install the driver for the engine you want.

~~~sh
python -m pip install ".[postgres]"
python -m pip install ".[mysql]"
~~~

The following POSIX shell examples start disposable containers on loopback with throwaway credentials. Use the supplied passwords only for these local examples. On Windows PowerShell, set environment variables with `$env:NAME = "value"`.

### PostgreSQL 16

~~~sh
docker run --rm -d --name counterrow-pg -p 127.0.0.1:15432:5432 \
  -e POSTGRES_PASSWORD=localtest -e POSTGRES_DB=counterrow postgres:16-alpine
export COUNTERROW_POSTGRES_DSN=postgresql://postgres:localtest@127.0.0.1:15432/counterrow
docker exec counterrow-pg pg_isready -U postgres -d counterrow
~~~

Once the readiness check succeeds, run

~~~sh
counterrow check examples/billing --engine postgres --report pg.html --sql pg.sql
~~~

For a separate test server, use a psycopg connection string for a test database. The role needs CONNECT and CREATE on that database. The runner creates a randomly named schema in a transaction, sets a local search path and rolls back the transaction on close. The server statement timeout is five seconds.

### MySQL 8.4

~~~sh
docker run --rm -d --name counterrow-mysql -p 127.0.0.1:13306:3306 \
  -e MYSQL_ROOT_PASSWORD=localtest -e MYSQL_ROOT_HOST=% mysql:8.4
export COUNTERROW_MYSQL_DSN=mysql://root:localtest@127.0.0.1:13306
docker exec counterrow-mysql mysqladmin ping -h 127.0.0.1 -uroot -plocaltest
~~~

Wait for the server to report that it is alive, then run

~~~sh
counterrow check examples/billing --engine mysql --report mysql.html --sql mysql.sql
~~~

Supply a URL with a username, password, host and optional port. Percent-encode special characters. Do not append a database name or query parameters. Use a local server or a protected tunnel. The MySQL adapter does not configure TLS. For a dedicated test account, restrict database creation, table and view creation, indexing, references, reads, inserts and drops to the disposable `counterrow_` namespace.

MySQL DDL commits implicitly. Each run creates a database named `counterrow_` followed by a random 32-digit hexadecimal suffix. The runner drops only the database it created, including on ordinary errors. After a connection loss or hard termination, an administrator may need to remove a leftover test database. InnoDB is required. SELECT statements use a five-second execution limit.

## Verify results

Both examples deliberately exit with 1. Open the HTML report to inspect 4900 versus 9800 cents. Run the saved SQL only in a new empty database on the matching engine. Use `--save-data` for INSERTs suitable for another `--data` run. Binary `--save-db` export is SQLite-only.

Verify the corrected query with the following command, substituting `mysql` for `postgres` as needed.

~~~sh
counterrow check examples/billing --engine postgres --after examples/billing/fixed.sql \
  --domains examples/billing/finite.json --exhaustive 5
~~~

Expected results are exit 0, 101 valid inputs and 4,267 rejected layouts. Each layout uses a savepoint and multiple server round trips. Keep the server nearby for exhaustive searches.

## Case requirements

- Use ordinary unqualified tables with explicit writable keys. Define parents before children and insert parent rows first in supplied fixtures. Use table-level FOREIGN KEY constraints. MySQL 8.4 can silently ignore inline REFERENCES.
- Supply schema definitions with CREATE TABLE, INDEX or VIEW. Use INSERT ... VALUES in data files and one deterministic SELECT or read-only CTE on each side. SQLGlot checks syntax before the original text reaches the native driver. Unrecognized dialect extensions may fail validation.
- Server mode supports acyclic foreign keys, including composite keys. Avoid self-references, generated keys, transaction control, implicit sequence behavior and session-dependent SQL.
- Supply explicit domains for dates, UUIDs, enums and constrained text. Cast complex query results such as arrays or objects to scalar values. Decimal results retain exact precision in JSON. Result matching uses the value types returned by the driver.
- A query error stops the check. Constraint rejections during input generation count as invalid layouts. Use a complete ORDER BY for ordered comparisons.
- The portable archive includes the adapters. The interpreter running it must have the corresponding optional dependencies installed.

## Run the integration suite

With the appropriate environment variables still set, run the tests for each active server.

~~~sh
COUNTERROW_TEST_ENGINE=postgres python -m unittest tests.test_servers -v
COUNTERROW_TEST_ENGINE=mysql python -m unittest tests.test_servers -v
~~~

Stop the disposable containers you started when finished.

~~~sh
docker stop counterrow-pg counterrow-mysql
~~~
