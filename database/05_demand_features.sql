-- Daily demand per equipment category, for demand / utilization forecasting
-- (ml/train_demand.py, ml/predictor.py). Safe to re-run.
USE makerspace;

-- --------------------------------------------------------------------------
-- Calendar: one row per day. Needed so that days with no reservations still
-- appear (demand = 0) instead of being missing.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS Calendar (
    CalDate DATE PRIMARY KEY
);

SET SESSION cte_max_recursion_depth = 5000;
INSERT IGNORE INTO Calendar (CalDate)
WITH RECURSIVE days (d) AS (
    SELECT DATE '2024-01-01'
    UNION ALL
    SELECT d + INTERVAL 1 DAY FROM days WHERE d < DATE '2028-12-31'
)
SELECT d FROM days;

-- --------------------------------------------------------------------------
-- One row per (day, category): completed reservation hours and count.
-- Cancelled reservations are not usage. Future days show 0 (not happened yet).
-- --------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_demand_daily AS
SELECT
    c.CalDate,
    cat.CategoryID,
    cat.CategoryName,
    (SELECT COUNT(*) FROM Equipment e WHERE e.CategoryID = cat.CategoryID) AS n_equipment,
    COALESCE(a.used_hours, 0)                                              AS used_hours,
    COALESCE(a.res_count, 0)                                               AS res_count
FROM Calendar c
CROSS JOIN EquipmentCategory cat
LEFT JOIN (
    SELECT DATE(r.StartTime)                                       AS d,
           e.CategoryID,
           SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60 AS used_hours,
           COUNT(*)                                                AS res_count
    FROM Reservation r
    JOIN Equipment e ON e.EquipmentID = r.EquipmentID
    WHERE r.ReservationStatus = 'Completed'
    GROUP BY DATE(r.StartTime), e.CategoryID
) a ON a.d = c.CalDate AND a.CategoryID = cat.CategoryID;
