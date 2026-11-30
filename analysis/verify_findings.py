"""Recompute every headline number in README.md from the public dataset.

Data: Kaggle "Give Me Some Credit" cs-training.csv (150,000 rows).
  https://www.kaggle.com/c/GiveMeSomeCredit/data
Run:  pip install duckdb
      python analysis/verify_findings.py path/to/cs-training.csv
The SQL is the same logic as sql/03-05, ported from T-SQL to DuckDB.
"""
import sys
import duckdb

csv = sys.argv[1] if len(sys.argv) > 1 else "data/cs-training.csv"
db = duckdb.connect()
db.sql(f"""
CREATE TABLE credit AS
SELECT * FROM read_csv_auto('{csv}', nullstr='NA')
""")
db.sql("""
CREATE TABLE scored AS
SELECT *,
  SeriousDlqin2yrs AS y,
  (CASE WHEN RevolvingUtilizationOfUnsecuredLines > 0.80 THEN 1 ELSE 0 END
 + CASE WHEN NumberOfTimes90DaysLate > 0 THEN 1 ELSE 0 END
 + CASE WHEN DebtRatio > 0.5 THEN 1 ELSE 0 END
 + CASE WHEN "NumberOfTime30-59DaysPastDueNotWorse" > 2 THEN 1 ELSE 0 END
 + CASE WHEN MonthlyIncome < 2000 OR MonthlyIncome IS NULL THEN 1 ELSE 0 END) AS flags,
  -- weighted payment score from sql/04 (30d x1, 60d x2, 90d x3); 96/98 are dataset sentinel codes
  CASE WHEN NumberOfTimes90DaysLate >= 96 THEN NULL ELSE
    "NumberOfTime30-59DaysPastDueNotWorse" + 2 * "NumberOfTime60-89DaysPastDueNotWorse"
    + 3 * NumberOfTimes90DaysLate END AS pay_score
FROM credit
""")


def show(title, sql):
    print(f"\n## {title}")
    rel = db.sql(sql)
    print(" | ".join(rel.columns))
    for row in rel.fetchall():
        print(" | ".join(str(v) for v in row))
    return rel


show("Baseline", """
SELECT COUNT(*) AS customers, SUM(y) AS defaulters, ROUND(100*AVG(y),2) AS default_rate_pct,
       ROUND(100*AVG((MonthlyIncome IS NULL)::INT),1) AS income_missing_pct,
       SUM((age > 100)::INT) AS age_over_100, SUM((age < 18)::INT) AS age_under_18,
       SUM((NumberOfTimes90DaysLate >= 96)::INT) AS sentinel_96_98_rows
FROM scored""")

show("Finding 1: utilization bands", """
SELECT CASE WHEN RevolvingUtilizationOfUnsecuredLines <= 0.3 THEN '1: <=30%'
            WHEN RevolvingUtilizationOfUnsecuredLines <= 0.8 THEN '2: 30-80%'
            WHEN RevolvingUtilizationOfUnsecuredLines <= 1.0 THEN '3: 80-100%'
            ELSE '4: >100% (over limit / data error)' END AS band,
       COUNT(*) AS customers, ROUND(100*AVG(y),1) AS default_rate_pct
FROM scored GROUP BY 1 ORDER BY 1""")

show("Finding 1: utilization above 80% vs baseline", """
SELECT COUNT(*) FILTER (RevolvingUtilizationOfUnsecuredLines > 0.8) AS customers_over_80pct,
       ROUND(100*AVG(y) FILTER (RevolvingUtilizationOfUnsecuredLines > 0.8),1) AS default_rate_pct,
       ROUND(AVG(y) FILTER (RevolvingUtilizationOfUnsecuredLines > 0.8) / AVG(y),1) AS times_baseline
FROM scored""")

show("Finding 2: count of risk flags", """
SELECT flags, COUNT(*) AS customers, ROUND(100.0*COUNT(*)/SUM(COUNT(*)) OVER (),1) AS pct_customers,
       SUM(y) AS defaulters, ROUND(100*AVG(y),1) AS default_rate_pct,
       ROUND(100.0*SUM(y)/SUM(SUM(y)) OVER (),1) AS pct_of_all_defaults
FROM scored GROUP BY flags ORDER BY flags""")

show("Finding 2: flag threshold as a review rule", """
SELECT t AS min_flags,
       COUNT(*) FILTER (flags >= t) AS flagged,
       ROUND(100.0*COUNT(*) FILTER (flags >= t AND y=1)/SUM(y),1) AS recall_pct,
       ROUND(100.0*COUNT(*) FILTER (flags >= t AND y=1)/COUNT(*) FILTER (flags >= t),1) AS precision_pct,
       ROUND(100.0*COUNT(*) FILTER (flags >= t AND y=0)/SUM(1-y),1) AS false_positive_rate_pct,
       ROUND(100*AVG(((flags >= t) = (y=1))::INT),1) AS accuracy_pct,
       ROUND(100*AVG((y=0)::INT),1) AS accuracy_if_flag_nobody_pct
FROM scored, (VALUES (1),(2),(3)) v(t) GROUP BY t ORDER BY t""")

show("Finding 3: age 18-29 by income", """
SELECT CASE WHEN MonthlyIncome IS NULL THEN '0: unknown'
            WHEN MonthlyIncome < 3000 THEN '1: <3k'
            WHEN MonthlyIncome < 6000 THEN '2: 3k-6k' ELSE '3: 6k+' END AS income,
       COUNT(*) AS customers, ROUND(100*AVG(y),1) AS default_rate_pct
FROM scored WHERE age BETWEEN 18 AND 29 GROUP BY 1 ORDER BY 1""")

# AUC = probability a random defaulter scores higher than a random non-defaulter (ties count half)
show("Finding 4: ranking power (AUC) of single variables", """
WITH s AS (SELECT y, 'payment score' AS v, pay_score AS x FROM scored WHERE pay_score IS NOT NULL
           UNION ALL SELECT y, 'age (younger = riskier)', -age FROM scored
           UNION ALL SELECT y, 'income (lower = riskier)', -MonthlyIncome FROM scored WHERE MonthlyIncome IS NOT NULL
           UNION ALL SELECT y, 'utilization', RevolvingUtilizationOfUnsecuredLines FROM scored
           UNION ALL SELECT y, 'flag count', flags FROM scored),
r AS (SELECT v, y, AVG(rn) OVER (PARTITION BY v, x) AS rk
      FROM (SELECT v, y, x, ROW_NUMBER() OVER (PARTITION BY v ORDER BY x) AS rn FROM s))
SELECT v AS variable,
       ROUND((SUM(rk) FILTER (y=1) - COUNT(*) FILTER (y=1)*(COUNT(*) FILTER (y=1)+1)/2.0)
             / (COUNT(*) FILTER (y=1) * COUNT(*) FILTER (y=0)), 3) AS auc
FROM r GROUP BY v ORDER BY auc DESC""")

show("Finding 4: payment score quartiles", """
SELECT q AS quartile, COUNT(*) AS customers, ROUND(100*AVG(y),1) AS default_rate_pct
FROM (SELECT y, NTILE(4) OVER (ORDER BY pay_score, RevolvingUtilizationOfUnsecuredLines) AS q
      FROM scored WHERE pay_score IS NOT NULL) GROUP BY q ORDER BY q""")

show("Finding 5: open credit lines", """
SELECT CASE WHEN NumberOfOpenCreditLinesAndLoans = 0 THEN '0'
            WHEN NumberOfOpenCreditLinesAndLoans <= 3 THEN '1-3'
            WHEN NumberOfOpenCreditLinesAndLoans <= 6 THEN '4-6'
            WHEN NumberOfOpenCreditLinesAndLoans <= 10 THEN '7-10' ELSE '11+' END AS open_lines,
       COUNT(*) AS customers, ROUND(100*AVG(y),1) AS default_rate_pct
FROM scored GROUP BY 1 ORDER BY MIN(NumberOfOpenCreditLinesAndLoans)""")

# self-check: flag buckets must add back to the full table
assert db.sql("SELECT COUNT(*) FROM scored").fetchall()[0][0] == db.sql(
    "SELECT SUM(c) FROM (SELECT COUNT(*) c FROM scored GROUP BY flags)").fetchall()[0][0]
print("self-check passed")
