"""Credit policy: where to set the approval cut-off, and what it does to bad rate and profit.

Run:  python analysis/credit_policy.py path/to/cs-training.csv
Writes results/credit_policy_output.txt.

Method
- Risk score = average percentile rank (0-1) of revolving utilisation and the weighted late-payment
  score (the two strongest single drivers in the main analysis, AUC 0.78 each).
- Borrowers are split in half by row order: odd rows ("build") set the cut-offs, even rows
  ("test") report every result, so no number is measured on the data that chose it.
- The 269 rows with sentinel codes 96/98 in the late-payment fields are left out (data errors).
- Profit uses stated assumptions (below), not data from the file: change them to a lender's own.
"""
import sys
from pathlib import Path

import duckdb

LOAN_NGN = 200_000            # assumed average loan
MARGIN_ON_GOOD = 0.20         # assumed net interest and fees earned on a loan that repays
LOSS_ON_BAD = 0.70            # assumed loss given default, as a share of the loan

csv = sys.argv[1] if len(sys.argv) > 1 else "data/cs-training.csv"
out_lines = []
db = duckdb.connect()
db.sql(f"CREATE TABLE raw AS SELECT row_number() OVER () AS rid, * FROM read_csv_auto('{csv}', nullstr='NA')")
db.sql("""
CREATE TABLE base AS
SELECT rid, SeriousDlqin2yrs AS y, (rid % 2 = 0) AS is_test,
       RevolvingUtilizationOfUnsecuredLines AS util,
       "NumberOfTime30-59DaysPastDueNotWorse" + 2 * "NumberOfTime60-89DaysPastDueNotWorse" + 3 * NumberOfTimes90DaysLate AS pay_score,
       (CASE WHEN RevolvingUtilizationOfUnsecuredLines > 0.80 THEN 1 ELSE 0 END
      + CASE WHEN NumberOfTimes90DaysLate > 0 THEN 1 ELSE 0 END
      + CASE WHEN DebtRatio > 0.5 THEN 1 ELSE 0 END
      + CASE WHEN "NumberOfTime30-59DaysPastDueNotWorse" > 2 THEN 1 ELSE 0 END
      + CASE WHEN MonthlyIncome < 2000 OR MonthlyIncome IS NULL THEN 1 ELSE 0 END) AS flags
FROM raw WHERE NumberOfTimes90DaysLate < 96
""")
# Score: percentile ranks of the two drivers. The rank uses no default labels, so ranking all rows
# together leaks nothing; the cut-offs are still chosen on the build half only.
db.sql("""
CREATE TABLE scored AS
SELECT *, (PERCENT_RANK() OVER (ORDER BY util) + PERCENT_RANK() OVER (ORDER BY pay_score)) / 2 AS risk_score
FROM base
""")


def show(title, sql):
    rel = db.sql(sql)
    lines = [f"\n## {title}", " | ".join(rel.columns)] + [" | ".join(str(v) for v in r) for r in rel.fetchall()]
    print("\n".join(lines)); out_lines.extend(lines)
    return rel


def auc(col):  # rank-based AUC (Mann-Whitney) on the test half, ties counted half
    return f"""
    WITH t AS (SELECT {col} AS s, y FROM scored WHERE is_test),
         r AS (SELECT y, AVG(rk) OVER (PARTITION BY s) AS rk FROM (SELECT s, y, ROW_NUMBER() OVER (ORDER BY s) AS rk FROM t))
    SELECT ROUND((SUM(rk) FILTER (y = 1) - COUNT(*) FILTER (y = 1) * (COUNT(*) FILTER (y = 1) + 1) / 2.0)
                 / (COUNT(*) FILTER (y = 1) * COUNT(*) FILTER (y = 0)), 3) FROM r"""


show("Data used", """
SELECT COUNT(*) AS borrowers, COUNT(*) FILTER (is_test) AS test_half, ROUND(100 * AVG(y), 2) AS bad_rate_pct
FROM scored""")
show("Ranking power on the test half (AUC)",
     f"SELECT ({auc('risk_score')}) AS combined_score, ({auc('flags')}) AS flag_count")

# Cut-offs: approve the lowest-risk X% of applicants (cut-off chosen on the build half).
RATES = list(range(50, 100, 5))
qs = db.sql(f"SELECT QUANTILE_CONT(risk_score, {[r / 100 for r in RATES]}) FROM scored WHERE NOT is_test").fetchall()[0][0]
db.sql("CREATE TABLE cutoffs (approval_rate_pct INT, cutoff DOUBLE)")
db.executemany("INSERT INTO cutoffs VALUES (?, ?)", list(zip(RATES, qs)))
show(f"Cut-off table on the test half (profit per 1,000 applicants: loan NGN {LOAN_NGN:,}, "
     f"{MARGIN_ON_GOOD:.0%} margin on goods, {LOSS_ON_BAD:.0%} loss on bads)", f"""
WITH t AS (SELECT * FROM scored WHERE is_test), n AS (SELECT COUNT(*) AS n, SUM(y) AS bads FROM t)
SELECT c.approval_rate_pct,
       ROUND(100.0 * COUNT(*) FILTER (t.risk_score <= c.cutoff) / ANY_VALUE(n.n), 1) AS actual_approval_pct,
       ROUND(100.0 * AVG(t.y) FILTER (t.risk_score <= c.cutoff), 2) AS bad_rate_approved_pct,
       ROUND(100.0 * SUM(t.y) FILTER (t.risk_score > c.cutoff) / ANY_VALUE(n.bads), 1) AS bads_declined_pct,
       ROUND((SUM(1 - t.y) FILTER (t.risk_score <= c.cutoff) * {LOAN_NGN * MARGIN_ON_GOOD}
            - SUM(t.y) FILTER (t.risk_score <= c.cutoff) * {LOAN_NGN * LOSS_ON_BAD}) * 1000.0 / ANY_VALUE(n.n) / 1e6, 1) AS profit_m_ngn_per_1000
FROM t, cutoffs c, n GROUP BY c.approval_rate_pct ORDER BY c.approval_rate_pct""")

rule_appr = db.sql("SELECT AVG((flags < 3)::INT) FROM scored WHERE is_test").fetchall()[0][0]
rule_cut = db.sql(f"SELECT QUANTILE_CONT(risk_score, {rule_appr}) FROM scored WHERE NOT is_test").fetchall()[0][0]
show("Swap-set: the score vs the 3+ flag rule at the same approval rate (test half)", f"""
SELECT ROUND(100 * {rule_appr}, 1) AS approval_rate_pct,
       ROUND(100.0 * AVG(y) FILTER (flags < 3), 2) AS bad_rate_flag_rule_pct,
       ROUND(100.0 * AVG(y) FILTER (risk_score <= {rule_cut}), 2) AS bad_rate_score_pct,
       SUM(y) FILTER (flags < 3) - SUM(y) FILTER (risk_score <= {rule_cut}) AS fewer_bads_approved_by_score,
       COUNT(*) FILTER (flags < 3 AND risk_score > {rule_cut}) AS swapped_out,
       COUNT(*) FILTER (flags >= 3 AND risk_score <= {rule_cut}) AS swapped_in
FROM scored WHERE is_test""")

# Self-checks
assert db.sql("SELECT COUNT(*) FROM scored").fetchall()[0][0] == 150000 - 269
assert db.sql("SELECT MIN(risk_score) >= 0 AND MAX(risk_score) <= 1 FROM scored").fetchall()[0][0]
Path("results").mkdir(exist_ok=True)
Path("results/credit_policy_output.txt").write_text("\n".join(out_lines) + "\nself-check passed\n", encoding="utf-8")
print("\nself-check passed; wrote results/credit_policy_output.txt")
