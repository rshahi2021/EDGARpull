-- Every reported datapoint is preserved in the `raw` JSON column, so you can
-- reach fields that aren't promoted to a typed column without re-downloading.
--
-- List which raw keys exist on loans (handy for discovering extra fields):
SELECT DISTINCT unnest(json_keys(raw)) AS raw_field
FROM loans
ORDER BY 1;

-- Pull a specific raw field by its SEC element name, e.g. the originator:
-- (json_extract_string returns text; cast as needed)
SELECT
    deal_name,
    loan_number,
    json_extract_string(raw, '$.originatorName')        AS originator,
    json_extract_string(raw, '$.paymentFrequencyCode')  AS payment_frequency
FROM loans_latest
LIMIT 25;
