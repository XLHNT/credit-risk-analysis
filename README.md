# Credit Risk Analysis

![SQL](https://img.shields.io/badge/SQL-T--SQL%20%7C%20DuckDB-blue)
![Power BI](https://img.shields.io/badge/Power%20BI-Dashboard-yellow)
![Python](https://img.shields.io/badge/Python-reproducible-yellow)
![Domain](https://img.shields.io/badge/Domain-Consumer%20Lending-orange)

I wanted to know which borrowers end up seriously delinquent within two years, and whether a few simple rules could pick them out for manual review without flooding the review team with false alarms.

**Data:** [Kaggle "Give Me Some Credit"](https://www.kaggle.com/c/GiveMeSomeCredit/data), `cs-training.csv`: 150,000 anonymised US borrowers, 10 predictors, target `SeriousDlqin2yrs` (90+ days late within 2 years). Baseline default rate: **6.68%** (10,026 borrowers).

**Tools:** SQL Server (T-SQL) for the analysis in [`sql/`](sql/); DuckDB + Python in [`analysis/verify_findings.py`](analysis/verify_findings.py), which recomputes every number on this page from the raw CSV.

![Power BI dashboard](powerbi/dashboard.png)

**Power BI:** open [`powerbi/Credit Risk Dashboard.pbip`](powerbi/Credit%20Risk%20Dashboard.pbip) in Power BI Desktop and click **Refresh**. The numbers are embedded in the file, so it needs no data download or connection.

---

## Key findings

All figures below come from `python analysis/verify_findings.py cs-training.csv`.

### 1. Credit utilisation is the strongest single signal
| Utilisation of unsecured lines | Borrowers | Default rate |
|---|---|---|
| up to 30% | 92,882 | 2.2% |
| 30–80% | 31,985 | 8.3% |
| 80–100% | 21,812 | 18.6% |
| over 100% (over limit) | 3,321 | 37.2% |

Borrowers above 80% utilisation (25,133) default at **21.1%**, which is **3.2× the baseline**. Utilisation alone ranks borrowers with an AUC of **0.78**.

A sensible first rule: review the credit limit once utilisation passes 80%, and put over-limit accounts at the top of the collections list.

### 2. The 5-flag rule works as a review queue
Five yes/no flags (utilisation > 80%, any 90-day late, debt ratio > 50%, more than two 30-day lates, income < $2k or missing):

| Flags | Borrowers | Default rate | Share of all defaults |
|---|---|---|---|
| 0 | 71,255 | 2.4% | 17.3% |
| 1 | 33,794 | 8.6% | 28.9% |
| 2 | 36,779 | 8.0% | 29.3% |
| 3 | 6,450 | 24.5% | 15.8% |
| 4 | 1,580 | 48.9% | 7.7% |
| 5 | 142 | 66.2% | 0.9% |

Used as a review rule:

| Rule | Accounts flagged | Defaulters caught (recall) | Flagged who default (precision) | Good borrowers flagged |
|---|---|---|---|---|
| 1+ flags | 78,745 | 82.7% | 10.5% | 50.3% |
| 2+ flags | 44,951 | 53.7% | 12.0% | 28.3% |
| **3+ flags** | **8,172** | **24.4%** | **29.9%** | **4.1%** |

Accuracy is misleading here. The 3+ rule is 91.1% "accurate", but flagging nobody at all scores 93.3%, because 93% of borrowers never default. Recall, precision and the false-positive rate are the numbers a review team should look at.

So I would send 3+ flag accounts (5.4% of the book) to manual review, where roughly one in three defaults, about 4.5× the base rate. Auto-declining on 1–2 flags would turn away half of all good borrowers.

### 3. Payment history ranks risk as well as utilisation does
A weighted late-payment score (30-day × 1, 60-day × 2, 90-day × 3) has an AUC of **0.78**, against **0.64** for age and **0.58** for income. The worst quartile defaults at **19.3%**, the best at **1.0%**.

Weighted late-payment counts are worth using in place of a yes/no "ever late" flag.

### 4. Missing income is itself a warning sign
Among borrowers aged 18–29, those with **no reported income default at 14.6%**, above every income band (12.0% under $3k, 10.4% at $3k–6k, 8.5% at $6k+). Income only weakly separates risk once it is known.

Income verification should be required at approval.

### 5. Thin files are the riskiest; many credit lines are not
Borrowers with **0 open credit lines default at 25.6%**, and 1–3 lines at 9.3%. From 4 lines upwards the rate settles near baseline (5.5–6.4%), so "too many lines" should not be an automatic decline reason.

### 6. Where to set the approval cut-off
A lender has to decide how many applicants to approve, not just who is risky. I combined the two strongest drivers into one score (the average percentile rank of utilisation and the late-payment score) and tested cut-offs on half the data that played no part in choosing them ([`analysis/credit_policy.py`](analysis/credit_policy.py), [output](results/credit_policy_output.txt)).

- **The combined score ranks risk better than the flag count:** AUC **0.844** against 0.705 on the test half.
- **At the same approval rate as the 3+ flag rule (94.8%)**, the score approves **555 fewer bad loans** out of 74,855 applicants: a bad rate of 4.55% against 5.33%. It swaps out 2,205 approvals and brings in 2,242 better ones.
- **Approval rate vs bad rate:**

| Approve | Bad rate among approved | Bad loans turned away | Profit per 1,000 applicants* |
|---|---|---|---|
| 70% | 1.88% | 80.1% | ₦25.6M |
| 80% | 2.64% | 68.0% | ₦28.3M |
| 90% | 3.53% | 52.1% | **₦30.3M** |
| 95% | 4.62% | 33.8% | ₦30.1M |

\*Profit uses stated assumptions, not data from the file: ₦200,000 average loan, 20% earned on loans that repay, 70% lost on loans that default. With those numbers profit peaks at about a 90% approval rate; beyond that each extra approval brings in more bad loans than the margin covers. A lender would rerun this with its own loan sizes, pricing and recovery rates.

---

## Data quality notes
- `MonthlyIncome` missing for **19.8%** of rows; kept and treated as a risk flag rather than dropped.
- **269 rows** carry the codes 96/98 in the late-payment columns. These are dataset sentinel codes, not real counts, so they are excluded from the payment score.
- 13 borrowers are over 100 years old and 1 has age 0; flagged, not removed.
- Utilisation above 100% occurs in 3,321 rows. Some are genuine over-limit accounts and some are data errors (values in the thousands).

## What this analysis cannot say
The dataset has no balances, loan amounts, revenue or dates. So it supports no dollar-impact estimates from the data itself (the profit figures in finding 6 rest on stated assumptions) and no "months before default" timing claims. Any business case would need the lender's own exposure data.

---

## Repository structure
```
credit-risk-analysis/
├── Credit Risk Analysis.sql         # all queries in one script (T-SQL)
├── sql/                             # the same work split by topic
│   ├── 01_data_quality_assessment.sql
│   ├── 02_exploratory_analysis.sql
│   ├── 03_risk_segmentation.sql     # 5-flag model
│   ├── 04_payment_behavior_analysis.sql
│   ├── 05_cohort_analysis.sql
│   ├── 06_feature_engineering.sql
│   └── 07_executive_dashboard.sql
├── analysis/verify_findings.py      # DuckDB port: reproduces every README number
├── analysis/credit_policy.py        # approval cut-offs, bad rate, profit, swap-set vs the flag rule
├── results/insights.md
├── references/data_dictionary.md
└── documentation/query_index.md
```

## How to reproduce
1. Download `cs-training.csv` from the [Kaggle competition page](https://www.kaggle.com/c/GiveMeSomeCredit/data).
2. `pip install duckdb`
3. `python analysis/verify_findings.py path/to/cs-training.csv`
4. `python analysis/credit_policy.py path/to/cs-training.csv` (finding 6)

To run the T-SQL version, import the CSV into SQL Server as table `[Credit Risk Analysis].dbo.[training$]` (the default name from the SQL Server Import Wizard) and run the files in `sql/` in order.

## SQL techniques used
CTEs, window functions (`NTILE`, `ROW_NUMBER`, running totals), conditional aggregation, z-score outlier detection, multi-factor scoring, and a rank-based AUC calculated in pure SQL.

## Ethics
Age and income segmentation in real lending decisions must comply with fair-lending law (e.g. the US ECOA), and any scoring rule should be audited for disparate impact before use.

---

**Analyst:** Isuekebho Excel · [GitHub](https://github.com/XLHNT)
Other projects: [MTN Nigeria Churn](https://github.com/XLHNT/MTN-Nigeria-Customer-Churn-Analysis) · [ER Wait Times](https://github.com/XLHNT/ER-Wait-Time-Analysis) · [Global Cancer Analysis](https://github.com/XLHNT/GLOBAL-CANCER-ANALYSIS)

MIT License.
