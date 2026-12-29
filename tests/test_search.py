"""Integration tests with real SQLite statements, including the documented examples."""

import json
import unittest
from dataclasses import replace
from pathlib import Path

from counterrow import Case, CaseError, check
from counterrow.model import size
from counterrow.output import fixture_sql

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example(name, after="after.sql"):
    folder = EXAMPLES / name
    return Case(
        *(
            (folder / file).read_text(encoding="utf-8")
            for file in ("schema.sql", "before.sql", after)
        ),
        name,
    )


class BillingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = EXAMPLES / "billing"
        cls.domains = json.loads((cls.folder / "domains.json").read_text())
        cls.finite = json.loads((cls.folder / "finite.json").read_text())
        cls.failure = check(example("billing"), domains=cls.domains)

    def test_first_failure_and_row_effects(self):
        r = self.failure
        self.assertEqual(r.stats.initial_size, 6)
        self.assertEqual(size(r.fixture), 4)
        self.assertEqual(r.stats.reduction, "minimum subset")
        self.assertEqual(r.comparison.before.rows, ((101, 4900),))
        self.assertEqual(r.comparison.after.rows, ((101, 9800),))
        self.assertEqual(len(r.removals), 4)
        for removed in r.removals:
            name = r.tables[removed.table].name
            if name == "orders":
                self.assertIsNone(removed.outcome)
            else:
                self.assertIsNone(removed.outcome.reason)
                self.assertEqual(
                    removed.outcome.after.rows, () if name == "payments" else ((101, 4900),)
                )

    def test_a_fix_that_only_passes_the_first_regression(self):
        bad_fix = example("billing", "almost.sql")
        self.assertFalse(check(bad_fix, data=fixture_sql(self.failure)).different)
        r = check(bad_fix, exhaustive=5, domains=self.finite)
        self.assertEqual(size(r.fixture), 4)
        self.assertEqual(r.stats.reduction, "minimum in domain")
        self.assertEqual(r.comparison.before.rows, ((101, 9800),))
        self.assertEqual(r.comparison.after.rows, ((101, 4900),))

    def test_count_exhaustive_search_independently(self):
        r = check(example("billing", "fixed.sql"), exhaustive=5, domains=self.finite)
        self.assertFalse(r.different)
        # No order means only the empty database. With the order, each item
        # has two states and each payment has four values or is absent.
        self.assertEqual(r.stats.checked, 1 + 2**2 * 5**2)
        self.assertEqual(r.stats.attempted, 4368)
        self.assertEqual(r.stats.max_rows, (2, 1, 2))

    def test_reduces_existing_data_and_replays(self):
        case = example("billing")
        r = check(case, data=(self.folder / "incident.sql").read_text())
        self.assertEqual(r.stats.initial_size, 15)
        self.assertEqual(size(r.fixture), 4)
        self.assertEqual(r.comparison.before.rows, ((4003, 3800),))
        self.assertEqual(r.comparison.after.rows, ((4003, 7600),))
        self.assertEqual(check(case, data=fixture_sql(r)).comparison, r.comparison)
        self.assertFalse(check(example("billing", "fixed.sql"), data=fixture_sql(r)).different)


class SearchTests(unittest.TestCase):
    def test_null_in_not_in(self):
        domains = json.loads((EXAMPLES / "refunds/domains.json").read_text())
        r = check(example("refunds"), domains=domains, exhaustive=4)
        self.assertEqual(r.fixture, (((None,),), ((1,),)))
        self.assertEqual(r.comparison.changed(), ([0], []))
        fixed = check(example("refunds", "fixed.sql"), domains=domains, exhaustive=4)
        self.assertEqual(fixed.stats.checked, 35)
        self.assertFalse(fixed.different)

    def test_outer_join_retains_parent(self):
        r = check(example("outer-join"))
        self.assertEqual(r.fixture, (((1,),), ()))
        self.assertEqual(r.comparison.before.rows, ((1, 0),))
        self.assertEqual(r.comparison.after.rows, ())

    def test_mines_timestamp_boundaries(self):
        case = example("boundary")
        first = check(case)
        self.assertEqual(first.fixture, (((1735776000,),),))
        self.assertEqual(first, check(case))

    def test_hints_for_quoted_strings_in_lists_and_likes(self):
        for predicate, value in [
            ("s = 'Alice''s'", "Alice's"),
            ("s IN ('Edinburgh', 'Dublin')", "Edinburgh"),
            ("s LIKE 'paid_%'", "paidaa"),
        ]:
            with self.subTest(predicate=predicate):
                case = Case(
                    "CREATE TABLE t(s TEXT)",
                    f"SELECT s FROM t WHERE {predicate}",
                    "SELECT s FROM t WHERE 0",
                )
                self.assertEqual(check(case, trials=2).fixture, (((value,),),))

    def test_custom_values_replace_defaults(self):
        case = Case(
            "CREATE TABLE t (x INT NOT NULL)", "SELECT x FROM t WHERE x>1", "SELECT x FROM t"
        )
        self.assertFalse(check(case, domains={"t.x": [100, 200]}, trials=30).different)
        self.assertTrue(check(case, domains={"t.x": [1]}).different)

    def test_exhaustive_includes_repeated_rows_and_empty(self):
        case = Case("CREATE TABLE t(x INT)", "SELECT x FROM t", "SELECT DISTINCT x FROM t")
        domains = {"t.x": [1, 2, None]}
        self.assertFalse(check(case, domains=domains, exhaustive=1).different)
        self.assertEqual(check(case, domains=domains, exhaustive=2).fixture, (((1,), (1,)),))
        complete = check(case, domains=domains, exhaustive=3, mode="set")
        self.assertEqual(complete.stats.checked, 20)
        self.assertFalse(complete.different)

    def test_no_silent_sampling_when_exhaustion_is_impossible(self):
        case = Case("CREATE TABLE t(x INTEGER, y INTEGER)", "SELECT 1", "SELECT 1")
        for domain, reason in [
            ({"t.x": [1]}, "t.y"),
            ({"t.x": list(range(100)), "t.y": list(range(100))}, "exceeds"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(CaseError, reason):
                check(case, domains=domain, exhaustive=3)
        for bad in (-1, 33):
            with self.assertRaisesRegex(CaseError, "between"):
                check(case, domains={"t.x": [0], "t.y": [0]}, exhaustive=bad)

    def test_malformed_domains_and_options(self):
        case = Case("CREATE TABLE t(x INTEGER)", "SELECT 1", "SELECT 1")
        for bad in (
            {"t.y": [1]},
            {"t.x": []},
            {"t.x": "3"},
            {"t.x": [True]},
            {"t.x": [2**64]},
            {"t.x": [float("nan")]},
            {"t.x": [{}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(CaseError):
                check(case, domains=bad)
        for bad in ({"data": "", "exhaustive": 1}, {"trials": 0}, {"mode": "loose"}):
            with self.subTest(bad=bad), self.assertRaises(CaseError):
                check(case, **bad)

    def test_invalid_inputs_do_not_count_as_agreement(self):
        case = Case("CREATE TABLE t(x INT CHECK(x>0))", "SELECT x FROM t", "SELECT x FROM t")
        with self.assertRaisesRegex(CaseError, "Only empty"):
            check(case, domains={"t.x": [0]}, trials=12)
        r = check(case, domains={"t.x": [0, 1]}, exhaustive=2)
        self.assertEqual((r.stats.checked, r.stats.attempted), (3, 6))

    def test_reduction_does_not_need_monotonic_failure(self):
        case = Case("CREATE TABLE t(x INT)", "SELECT COUNT(*) IN (2,4) FROM t", "SELECT 0")
        result = check(case, data="INSERT INTO t VALUES (1),(2),(3),(4)")
        self.assertEqual(size(result.fixture), 2)

    def test_large_minimal_fixture(self):
        case = Case("CREATE TABLE t(x INT)", "SELECT COUNT(*)>10 FROM t", "SELECT 0")
        data = "INSERT INTO t VALUES " + ",".join(f"({i})" for i in range(11))
        r = check(case, data=data)
        self.assertEqual(size(r.fixture), 11)
        self.assertEqual(r.stats.reduction, "single-row minimal")

    def test_duplicate_input_accounting(self):
        c = Case("CREATE TABLE t(x INT CHECK(x > 0))", "SELECT x FROM t", "SELECT x FROM t")
        r = check(c, domains={"t.x": [1]}, trials=100)
        self.assertGreater(r.stats.repeated, 0)
        self.assertEqual(r.stats.checked + r.stats.repeated, 100)
        self.assertEqual(r.stats.invalid, 0)
        self.assertLessEqual(r.stats.checked, 5)

    def test_first_shapes_satisfy_strict_check(self):
        report = check(example("billing"), trials=3)
        self.assertTrue(report.different)
        self.assertEqual(report.stats.invalid, 0)

    def test_seed_and_repetition(self):
        c = replace(example("boundary"), after="SELECT COUNT(*) FROM events WHERE 0")
        self.assertEqual(check(c, seed=779), check(c, seed=779))
