import unittest

from counterrow import Case, CaseError, check


class SemanticsTests(unittest.TestCase):
    def test_output_shape_even_for_empty_queries(self):
        r = check(Case("", "SELECT 1 WHERE 0", "SELECT 1, 2 WHERE 0"))
        self.assertEqual(r.comparison.reason, "column count")
        self.assertEqual(r.fixture, ())

    def test_column_names_are_ignored_but_types_matter(self):
        self.assertFalse(check(Case("", "SELECT 1 AS a", "SELECT 1 AS b"), trials=1).different)
        for value in ("1.0", "'1'", "X'31'", "NULL"):
            with self.subTest(value=value):
                r = check(Case("", "SELECT 1", "SELECT " + value))
                self.assertEqual(r.comparison.changed(), ([0], [0]))

    def test_order_only_matters_when_requested(self):
        case = Case(
            "CREATE TABLE t(x INT)", "SELECT x FROM t ORDER BY x", "SELECT x FROM t ORDER BY x DESC"
        )
        data = "INSERT INTO t VALUES (1),(2),(3)"
        for mode in ("bag", "set"):
            self.assertFalse(check(case, mode=mode, data=data).different)
        r = check(case, mode="ordered", data=data)
        self.assertEqual(r.comparison.reason, "row order")
        self.assertEqual(r.comparison.changed(), ([0, 1], [0, 1]))

    def test_null_multiplicity_and_unmatched_indices(self):
        case = Case(
            "",
            "SELECT NULL UNION ALL SELECT NULL UNION ALL SELECT 3",
            "SELECT 3 UNION ALL SELECT NULL",
        )
        c = check(case).comparison
        self.assertEqual(c.reason, "multiplicity")
        self.assertEqual(c.changed(), ([1], []))
        self.assertFalse(check(case, mode="set", trials=1).different)

    def test_composite_key_without_rowid_and_generated_column(self):
        schema = """
            CREATE TABLE stores(region TEXT, id INTEGER, PRIMARY KEY(region, id)) WITHOUT ROWID;
            CREATE TABLE deals(
                area TEXT NOT NULL, shop INTEGER NOT NULL, cost REAL NOT NULL,
                total REAL GENERATED ALWAYS AS (cost * 2) STORED,
                FOREIGN KEY(area,shop) REFERENCES stores
            );
            CREATE UNIQUE INDEX deal_cost ON deals(area,shop,cost);
            CREATE VIEW v AS SELECT total FROM deals;
        """
        r = check(Case(schema, "SELECT total FROM v", "SELECT cost FROM deals"))
        self.assertEqual(r.comparison.before.rows, ((2.0,),))
        self.assertEqual(r.fixture, ((("a", 1, 1),), (("a", 1),)))
        self.assertEqual(r.tables[0].foreign[0].targets, (0, 1))

    def test_cycle_with_deferred_key_validation(self):
        r = check(
            Case(
                """
            CREATE TABLE a(id INTEGER PRIMARY KEY, b INT NOT NULL REFERENCES b(id));
            CREATE TABLE b(id INTEGER PRIMARY KEY, a INT NOT NULL REFERENCES a(id));
        """,
                "SELECT id FROM a",
                "SELECT id FROM b WHERE 0",
            )
        )
        self.assertEqual(r.fixture, (((1, 1),), ((1, 1),)))
        self.assertTrue(all(x.outcome is None for x in r.removals))

    def test_invalid_and_out_of_order_foreign_keys(self):
        c = Case(
            "CREATE TABLE a(x INTEGER REFERENCES z);CREATE TABLE z(id INTEGER PRIMARY KEY)",
            "SELECT x FROM a",
            "SELECT 0 FROM a",
        )
        with self.assertRaisesRegex(CaseError, "foreign key"):
            check(c, data="INSERT INTO a VALUES (1)")
        self.assertTrue(check(c, data="INSERT INTO a VALUES(1);INSERT INTO z VALUES(1)").different)

    def test_unusable_schema(self):
        for s in (
            "CREATE TABLE t(x INT REFERENCES missing)",
            "CREATE TABLE x(x TEXT);CREATE TABLE y(y TEXT REFERENCES x)",
            "CREATE TABLE t AS SELECT 42",
            "SQL ERROR",
        ):
            with self.subTest(s=s), self.assertRaises(CaseError):
                check(Case(s, "SELECT 1", "SELECT 2"))

    def test_query_and_schema_guards(self):
        for query in (
            "DROP TABLE t",
            "DELETE FROM t RETURNING x",
            "SELECT 1; SELECT 2",
            "SELECT random()",
            "SELECT current_timestamp",
            "SELECT ?",
            "SELECT missing FROM t",
            "",
        ):
            with self.subTest(query=query), self.assertRaisesRegex(CaseError, "after"):
                check(Case("CREATE TABLE t(x INT)", "SELECT x FROM t", query))
        for script in (
            "ATTACH ':memory:' AS other",
            "PRAGMA foreign_keys=off",
            "BEGIN",
            "CREATE TEMP TABLE t(x INT)",
        ):
            with self.subTest(script=script), self.assertRaisesRegex(CaseError, "schema"):
                check(Case(script, "SELECT 1", "SELECT 1"))
        with self.assertRaisesRegex(CaseError, "data"):
            check(Case("CREATE TABLE t(x)", "SELECT 1", "SELECT 1"), data="DROP TABLE t")

    def test_recursion_budget_and_results_cap(self):
        for what, query in [
            (
                "budget",
                "WITH RECURSIVE t(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM t) SELECT sum(x) FROM t",
            ),
            (
                "exceeds",
                "WITH RECURSIVE t(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM t) SELECT x FROM t LIMIT 2001",
            ),
        ]:
            with self.subTest(what=what), self.assertRaisesRegex(CaseError, what):
                check(Case("", query, "SELECT 1"))

    def test_strict_table_and_types(self):
        r = check(
            Case("CREATE TABLE t(x INT UNIQUE) STRICT", "SELECT x FROM t", "SELECT x FROM t"),
            domains={"t.x": [1, "word"]},
            exhaustive=2,
        )
        self.assertEqual(r.stats.checked, 2)  # Empty or one integer.
