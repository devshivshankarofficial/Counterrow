"""Opt in only on disposable servers. CI provisions both engines from scratch."""

import json
import os
import unittest
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from counterrow import Case, CaseError, check
from counterrow.model import size
from counterrow.output import fixture_sql, replay_sql, to_dict
from counterrow.server import ServerRunner, _connect

from .test_output import embedded, run_cli
from .test_search import EXAMPLES, example


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.engine = os.getenv("COUNTERROW_TEST_ENGINE")
        if self.engine not in ("mysql", "postgres"):
            self.skipTest("Select a disposable server with COUNTERROW_TEST_ENGINE")
        self.billing = EXAMPLES / "billing"

    def test_actual_dialect(self):
        query = (
            "SELECT DATE_FORMAT('2024-02-29', '%Y-%m-%d'), VERSION()"
            if self.engine == "mysql"
            else "SELECT to_char(DATE '2024-02-29', 'YYYY-MM-DD'), version()"
        )
        r = check(Case("", query, "SELECT 1"), engine=self.engine)
        day, version = r.comparison.before.rows[0]
        self.assertEqual(day, "2024-02-29")
        self.assertIn(r.engine_version, version)
        print(self.engine, version)

    def test_billing_cli_and_standalone_replay(self):
        import sqlparse

        with TemporaryDirectory() as root:
            html = Path(root) / "result.html"
            sql = Path(root) / "result.sql"
            status, out, err = run_cli(
                self.billing, "--engine", self.engine, "--report", html, "--json", "--sql", sql
            )
            self.assertEqual((status, err), (1, ""))
            self.assertEqual(json.loads(out)["engine"], self.engine)
            payload = embedded(html.read_text(encoding="utf-8"))
            self.assertEqual(payload["comparison"]["before"]["rows"], [["101", "4900"]])
            self.assertEqual(payload["comparison"]["after"]["rows"], [["101", "9800"]])
            self.assertEqual(sql.read_text(), payload["sql"])
            self.assertNotIn("PRAGMA", payload["sql"])
            results = []
            with closing(
                ServerRunner(Case("", "SELECT 1", "SELECT 1"), "bag", self.engine)
            ) as runner:
                for statement in sqlparse.split(payload["sql"]):
                    runner.cur.execute(statement)
                    if runner.cur.description:
                        results.append(tuple(runner.cur.fetchall()))
            self.assertEqual(results, [((101, 4900),), ((101, 9800),)])

    def test_existing_incident_and_saved_fixture(self):
        data = (self.billing / "incident.sql").read_text()
        report = check(example("billing"), data=data, engine=self.engine)
        self.assertEqual(size(report.fixture), 4)
        self.assertEqual(report.comparison.after.rows, ((4003, 7600),))
        saved = fixture_sql(report)
        self.assertFalse(
            check(example("billing", "fixed.sql"), data=saved, engine=self.engine).different
        )
        self.assertEqual(
            check(report.case, data=saved, engine=self.engine).comparison, report.comparison
        )

    def test_constraints_and_exhaustive_fix(self):
        domains = json.loads((EXAMPLES / "refunds/domains.json").read_text())
        broken = check(example("refunds"), domains=domains, exhaustive=4, engine=self.engine)
        self.assertEqual(size(broken.fixture), 2)
        good = check(
            example("refunds", "fixed.sql"), domains=domains, exhaustive=4, engine=self.engine
        )
        self.assertEqual((good.stats.checked, good.stats.invalid), (35, 91))
        self.assertFalse(good.different)
        with self.assertRaises(CaseError):
            check(example("refunds"), data="INSERT INTO refunds VALUES (99);", engine=self.engine)

    def test_composite_key_and_exact_decimals(self):
        case = Case(
            """
        CREATE TABLE z (a INT, b INT, PRIMARY KEY(a,b));
        CREATE TABLE c (x INT NOT NULL, y INT NOT NULL, amount DECIMAL(20,2) NOT NULL,
          FOREIGN KEY(x,y) REFERENCES z(a,b));
        """,
            "SELECT amount FROM c",
            "SELECT amount FROM c WHERE 1=0",
        )
        report = check(case, domains={"c.amount": ["123456789012345.67"]}, engine=self.engine)
        self.assertEqual(size(report.fixture), 2)
        self.assertEqual(report.comparison.before.rows, ((Decimal("123456789012345.67"),),))
        self.assertEqual(
            to_dict(report)["comparison"]["before"]["rows"], [[{"decimal": "123456789012345.67"}]]
        )
        self.assertIn("123456789012345.67", replay_sql(report))

    def test_duplicate_and_order_modes(self):
        case = Case(
            "CREATE TABLE t(n INT)", "SELECT n FROM t ORDER BY n", "SELECT n FROM t ORDER BY n DESC"
        )
        data = "INSERT INTO t VALUES (1),(2),(1)"
        self.assertFalse(check(case, engine=self.engine, data=data).different)
        self.assertTrue(check(case, mode="ordered", engine=self.engine, data=data).different)
        distinct = replace(case, after="SELECT DISTINCT n FROM t")
        self.assertTrue(check(distinct, engine=self.engine, data=data).different)
        self.assertFalse(check(distinct, engine=self.engine, data=data, mode="set").different)

    def test_cleanup_on_query_error(self):
        runner = ServerRunner(
            Case("CREATE TABLE t(i INT)", "SELECT i FROM t", "SELECT missing FROM t"),
            "bag",
            self.engine,
        )
        with self.assertRaises(CaseError), closing(runner):
            runner.probe((((1,),),))
        with closing(_connect(self.engine)) as db:
            cur = db.cursor()
            cur.execute(
                "SELECT schema_name FROM information_schema.schemata WHERE schema_name=%s",
                (runner.namespace,),
            )
            self.assertEqual(list(cur.fetchall()), [])

    def test_reject_invalid_operations(self):
        for query in ("DELETE FROM t", "SELECT 1; SELECT 2", "SELECT * FROM outside.t"):
            with self.assertRaises(CaseError):
                check(Case("CREATE TABLE t(i INT)", query, "SELECT 1"), engine=self.engine)
        if self.engine == "mysql":
            with self.assertRaisesRegex(CaseError, "explicit FOREIGN KEY"):
                check(
                    Case("CREATE TABLE t(i INT REFERENCES parent(i))", "SELECT 1", "SELECT 2"),
                    engine=self.engine,
                )

    def test_check_and_unique_rejections(self):
        case = Case(
            "CREATE TABLE t(id INT PRIMARY KEY, n INT CHECK(n>0))",
            "SELECT n FROM t",
            "SELECT n FROM t",
        )
        r = check(case, engine=self.engine, exhaustive=2, domains={"t.id": [1], "t.n": [-1, 1]})
        self.assertEqual((r.stats.checked, r.stats.invalid), (2, 4))

    def test_binary_and_date_fixture_roundtrip(self):
        kind = "BYTEA" if self.engine == "postgres" else "VARBINARY(20)"
        case = Case(
            f"CREATE TABLE raw_data(payload {kind}, d DATE, label VARCHAR(100))",
            "SELECT * FROM raw_data",
            "SELECT * FROM raw_data WHERE 1=0",
        )
        value = "decode('00ff','hex')" if self.engine == "postgres" else "X'00ff'"
        r = check(
            case,
            engine=self.engine,
            data=f"INSERT INTO raw_data VALUES({value},'2024-02-29','O''Brien')",
        )
        repeated = check(case, engine=self.engine, data=fixture_sql(r))
        self.assertEqual(r.comparison, repeated.comparison)
        self.assertEqual(to_dict(r)["comparison"]["before"]["rows"][0][0], {"blob_hex": "00ff"})
