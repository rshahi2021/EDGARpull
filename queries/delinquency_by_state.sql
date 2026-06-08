-- Delinquency share of the current book by property state.
-- CREFC payment status codes 1/2/3 = 30/60/90+ days delinquent, 5 = non-performing.
SELECT
    state,
    ROUND(SUM(bal))                                              AS total_balance,
    ROUND(SUM(CASE WHEN payment_status_code IN ('1','2','3','5')
                   THEN bal ELSE 0 END))                         AS delinquent_balance,
    ROUND(100.0 * SUM(CASE WHEN payment_status_code IN ('1','2','3','5')
                   THEN bal ELSE 0 END) / NULLIF(SUM(bal), 0), 2) AS delinquent_pct
FROM (
    SELECT state, payment_status_code,
           end_scheduled_balance * COALESCE(allocated_pct_of_balance, 100) / 100.0 AS bal
    FROM property_loan_latest
)
WHERE state IS NOT NULL
GROUP BY state
ORDER BY delinquent_pct DESC NULLS LAST;
