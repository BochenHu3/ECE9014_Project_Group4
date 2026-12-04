-- Daily demand per equipment category, for demand / utilization forecasting
-- (ml/train_demand.py, ml/queries.py). Safe to re-run. Creates no tables.
USE makerspace;

-- One row per (day, category) that HAS completed reservations: total hours and
-- count. Days without usage are absent; the ML code treats missing days as 0.
CREATE OR REPLACE VIEW v_demand_daily AS
SELECT
    DATE(r.StartTime)                                         AS CalDate,
    e.CategoryID,
    SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60   AS used_hours,
    COUNT(*)                                                  AS res_count
FROM Reservation r
JOIN Equipment e ON e.EquipmentID = r.EquipmentID
WHERE r.ReservationStatus = 'Completed'
GROUP BY DATE(r.StartTime), e.CategoryID;
