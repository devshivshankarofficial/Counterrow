# How Counterrow tests a rewrite

## A concrete difference

The engine looks for an input on which two query results differ. It makes no judgment about which query is correct. A difference can also expose a bug in the reference query.

In default mode a case starts with one in-memory SQLite database. See [server execution](servers.md) for PostgreSQL and MySQL. The runner applies the schema and compiles both queries. Every candidate gets a fresh savepoint with foreign keys deferred. Values go through parameterized INSERT statements. SQLite enforces types, CHECK expressions, uniqueness and other constraints. After all rows are inserted, a foreign key check catches dangling references, including cycles. The two queries see the same snapshot. The runner rolls it back even on failure.

Constraint failures count as invalid inputs. Errors executing either query stop the run. The engine reruns the reduced case twice and checks the returned rows before reporting it. This is a consistency check, so callers must still use deterministic SQL.

## Three ways to choose inputs

### Sampling

The sampler reads writable columns, type affinities, key groups, unique indexes and foreign keys from SQLite. A small scanner suggests values from common SQL comparisons, IN lists and patterns. It does not attempt to interpret arbitrary SQL expressions. The same column name in multiple tables can receive the same suggestions.

The first inputs include an empty database, a single row per table and two children sharing a parent. Later shapes vary table sizes and rotate keys. Foreign key assignments propagate across tables. The caller can replace individual column pools with explicit domains. Every generated input must still satisfy SQLite.

A run defaults to 400 proposals and seed 0. Exact repeats of typed input tuples are skipped, including repeats of rejected inputs. The attempted count is the sum of checked, invalid and repeated. Different inputs can still normalize to the same stored values under SQLite affinity. A clean sampling run with tables and zero valid nonempty inputs returns an error.

To reproduce a finding over time, save the INSERTs. Seeds reproduce the sampler within a given implementation and runtime. They can change meaning when the generator changes.

### Finite enumeration

Supply a nonempty array of possible values for every writable column and a maximum total row count. Counterrow builds each table's Cartesian product and tags each possible row with its table. If there are K possible tagged rows and the bound is N, there are C(K + N, N) input multisets, including the empty database.

Enumeration visits multisets in increasing cardinality. Repeated rows are included because SQL tables can contain duplicates. The first difference therefore has the smallest number of input rows in this finite space. The run refuses more than 100,000 layouts or a bound above 32 before building the products.

The bound applies to all tables combined. Domains specify INSERT values, which SQLite can coerce or use for automatic key allocation. Input order permutations, other collations or engines and other domain values are outside the guarantee. Use explicit primary keys. Avoid queries that depend on hidden row IDs, physical scan order, unstable ordering of ties or implicit row order in aggregates.

### Existing SQL fixture

Pass `--data` with a trusted script of INSERT statements. Counterrow resolves defaults and reads back the writable columns. It then tests those rows and reduces a failure. This path ignores the case's default domains. A fixture can include up to 10,000 rows. Implicit row IDs, sequence history and the original INSERT order are outside this model.

## What “small” means

| Report label | Guarantee |
| --- | --- |
| minimum in domain | No smaller valid multiset in the specified finite search differs |
| minimum subset | No smaller subset of the first failing input differs |
| minimum within remainder | Large chunks were removed first, then the smallest failing subset of the remainder was found |
| single-row minimal | Each individual deletion either violates constraints or removes the difference |
| budget limited | The case still reproduces, but further reduction may be possible |

For up to ten input rows the reducer examines subsets by increasing size. This works even when deleting any one row hides the problem but deleting two reveals it again. For larger inputs it first tries deleting contiguous groups and refines the granularity. The chunk phase stops after 512 checks. The exact phase has a separate limit of ten remaining rows. The reducer preserves a disagreement, which can change shape as rows disappear.

For at most 16 reduced rows, the runner also tests every single-row deletion. The offline report switches between these precomputed results. Unchecking another row restores the previous one. A lock marks a deletion that breaks a constraint. The SQL download always recreates the original reduced discrepancy. The browser never runs SQL or contacts a server.

## Supported inputs and limits

- Use Python 3.11 or newer with SQLite 3.37 or newer. The Python build selects SQLite. Its version appears in JSON and the HTML report.
- Use ordinary SQLite tables, views and indexes. The engine handles composite keys, generated columns and WITHOUT ROWID tables. Foreign keys targeting generated columns are unsupported.
- Supply one read-only query per side. Use literals in place of unbound parameters. Avoid time-dependent functions, mutable state, custom extensions and unstable ordering. Some nondeterministic functions are blocked directly.
- Domain arrays accept text, signed 64-bit integers, finite real numbers and null. The Python API also accepts bytes. For blobs in a SQL fixture, use SQLite hex literals.
- Each query can return at most 2,000 rows. A SQLite progress handler limits each query to roughly five million VM instructions. Statement length is capped at one million bytes, and SQLite's length limit is four million bytes. These checks do not bound process memory.
- Counterrow is for trusted SQL. SQLite authorizers restrict operations, including writes from queries and attempts to attach other databases. These controls do not provide process isolation. Inspect fixture data before sharing the HTML, JSON or SQL.

## Automation

Run the command with `--json` and check the exit code. Successful checks and counterexamples emit one JSON object on stdout. Errors go to stderr with status 2. The version 1 object includes the following fields.

| Field | Meaning |
| --- | --- |
| `status` | different or no_difference_found |
| `case`, `domains`, `mode`, `engine`, `engine_version` | SQL, explicit value pools, comparison rule and engine version |
| `stats` | Strategy, counts, per-table high-water marks in table order, seed or bound and reduction details |
| `tables` | Ordered writable columns and the reduced input tuples. Rows are null if no discrepancy was found |
| `comparison` | Before and after columns, rows, zero-based unmatched row indices and reason, or null |
| `removals` | Zero-based table and row indices plus each deletion's comparison. A null outcome means an invalid input |

The legacy `sqlite_version` field is null on server runs. Exact decimals, temporal values and UUIDs use type-tagged strings, such as `{"decimal":"12.50"}`. JSON uses numbers for integers and finite reals. Use a parser that preserves large integer values. Blob values are objects with a blob_hex field. Infinite query results use a real field with the SQLite literal as text.

`--report` writes a report on either outcome. `--sql` and `--save-data` write only on a difference. Use a fresh output directory for each CI job to avoid mistaking an old file for a new result.

## Database export

Use `--save-db FILE` or call `counterrow.output.save_database(report, path)` with a failing report. A matching CLI run leaves the destination untouched. The Python function raises `CaseError` for a report without a discrepancy.

The exporter creates a fresh in-memory database and inserts only the reduced rows using the same parameter binding and deferred foreign key checks as the search. This keeps earlier candidates out of the file. The export preserves schema objects such as indexes and views. It adds no metadata tables or query results.

SQLite backs up the committed database to a temporary file beside the destination. After an integrity check, the exporter publishes the closed file with a hard link. If the destination already exists or the filesystem lacks hard-link support, the export fails without replacing the destination. Use `--sql` for a portable text script that also includes the queries.

## Development checks

The standard library suite needs no installation. Optional checks use Ruff, mypy and Playwright in a development environment.

~~~sh
python3 -m pip install ruff mypy playwright
python3 -m playwright install chromium
python3 -m ruff check counterrow tests
python3 -m ruff format --check counterrow tests
python3 -m mypy counterrow
python3 -m tests.browser_smoke
~~~

Set `CHROMIUM_PATH` to use an existing Chromium executable. The browser test checks six viewport sizes, changes rows, reads both outcomes, switches SQL tabs and verifies that the downloaded script matches the library output.
