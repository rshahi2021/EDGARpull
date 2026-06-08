-- Loan maturity wall: balance scheduled to mature in the next 24 months.
SELECT
    DATE_TRUNC('month', maturity_date)        AS maturity_month,
    COUNT(*)                                  AS n_loans,
    ROUND(SUM(end_scheduled_balance))         AS maturing_balance
FROM loans_latest
WHERE maturity_date BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL 24 MONTH
GROUP BY 1
ORDER BY 1;
