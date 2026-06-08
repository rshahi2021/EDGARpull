-- City-level aggregation of the current CMBS book.
-- Balance is attributed to each property by its allocated share of the loan,
-- so multi-property loans are not double counted.
SELECT
    state,
    city,
    COUNT(*)                                              AS n_properties,
    COUNT(DISTINCT loan_pk)                               AS n_loans,
    ROUND(SUM(end_scheduled_balance
              * COALESCE(allocated_pct_of_balance, 100) / 100.0)) AS allocated_balance,
    ROUND(SUM(sqft))                                      AS total_sqft,
    ROUND(AVG(occupancy_most_recent), 1)                  AS avg_occupancy_pct,
    ROUND(AVG(dscr_ncf_recent), 2)                        AS avg_dscr_ncf
FROM property_loan_latest
WHERE city IS NOT NULL
GROUP BY state, city
ORDER BY allocated_balance DESC NULLS LAST
LIMIT 50;
