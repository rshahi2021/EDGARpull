-- Property-type mix of the current book, by allocated balance.
SELECT
    COALESCE(property_type, 'Unknown')                    AS property_type,
    COUNT(*)                                              AS n_properties,
    ROUND(SUM(end_scheduled_balance
              * COALESCE(allocated_pct_of_balance, 100) / 100.0)) AS allocated_balance,
    ROUND(100.0 * SUM(end_scheduled_balance
              * COALESCE(allocated_pct_of_balance, 100) / 100.0)
          / SUM(SUM(end_scheduled_balance
              * COALESCE(allocated_pct_of_balance, 100) / 100.0)) OVER (), 1) AS pct_of_book,
    ROUND(AVG(occupancy_most_recent), 1)                  AS avg_occupancy_pct
FROM property_loan_latest
GROUP BY 1
ORDER BY allocated_balance DESC NULLS LAST;
