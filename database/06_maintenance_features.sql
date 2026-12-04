-- Maintenance need prediction features: one row per (day, equipment).
-- Used by training (ml/train_maintenance.py) and by the backend at prediction
-- time (SELECT ... WHERE CalDate = CURDATE()). Safe to re-run.
-- Creates no tables: the day list is generated inside the view
-- (2024-01-01 .. 2032-03-18). Always query it with a CalDate filter.
USE makerspace;

DROP VIEW IF EXISTS v_maintenance_daily;  -- replaced by v_maintenance_features

-- Columns (all "as of the end of CalDate"):
--   in_maintenance     1 if the equipment is under maintenance that day
--   days_since_maint   days since it was last under maintenance (365 if none in 400 days)
--   has_prior_maint    1 if there was maintenance in the last 400 days
--   usage_since_maint  completed hours since the last maintenance started
--   res_since_maint    completed reservations since the last maintenance started
--   usage_7d/usage_30d completed hours in the last 7 / 30 days
--   maint_count_180d   days with a maintenance start in the last 180 days
--   prev_gap_days      days between the last two maintenance starts (365 if < 2)
--   label              1 if a maintenance starts in the next 7 days (training only;
--                      meaningless for days whose next 7 days are not over yet)
CREATE OR REPLACE VIEW v_maintenance_features AS
SELECT
    s.CalDate,
    s.EquipmentID,
    s.EquipmentName,
    s.CategoryID,
    s.LocationID,
    s.in_maintenance,
    COALESCE(DATEDIFF(s.CalDate, s.last_maint_day), 365)          AS days_since_maint,
    (s.last_maint_day IS NOT NULL)                                AS has_prior_maint,
    COALESCE((SELECT SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60
              FROM Reservation r
              WHERE r.EquipmentID = s.EquipmentID
                AND r.ReservationStatus = 'Completed'
                AND r.StartTime >= COALESCE(s.last_start, s.CalDate - INTERVAL 399 DAY)
                AND r.StartTime <  s.CalDate + INTERVAL 1 DAY), 0) AS usage_since_maint,
    (SELECT COUNT(*)
     FROM Reservation r
     WHERE r.EquipmentID = s.EquipmentID
       AND r.ReservationStatus = 'Completed'
       AND r.StartTime >= COALESCE(s.last_start, s.CalDate - INTERVAL 399 DAY)
       AND r.StartTime <  s.CalDate + INTERVAL 1 DAY)             AS res_since_maint,
    COALESCE((SELECT SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60
              FROM Reservation r
              WHERE r.EquipmentID = s.EquipmentID
                AND r.ReservationStatus = 'Completed'
                AND r.StartTime >= s.CalDate - INTERVAL 6 DAY
                AND r.StartTime <  s.CalDate + INTERVAL 1 DAY), 0) AS usage_7d,
    COALESCE((SELECT SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60
              FROM Reservation r
              WHERE r.EquipmentID = s.EquipmentID
                AND r.ReservationStatus = 'Completed'
                AND r.StartTime >= s.CalDate - INTERVAL 29 DAY
                AND r.StartTime <  s.CalDate + INTERVAL 1 DAY), 0) AS usage_30d,
    (SELECT COUNT(DISTINCT DATE(m.MaintenanceStart))
     FROM Maintenance m
     WHERE m.EquipmentID = s.EquipmentID
       AND DATE(m.MaintenanceStart) BETWEEN s.CalDate - INTERVAL 179 DAY
                                        AND s.CalDate)            AS maint_count_180d,
    COALESCE(DATEDIFF(s.last_start,
                      (SELECT MAX(DATE(m.MaintenanceStart))
                       FROM Maintenance m
                       WHERE m.EquipmentID = s.EquipmentID
                         AND DATE(m.MaintenanceStart) < s.last_start)), 365)
                                                                  AS prev_gap_days,
    EXISTS (SELECT 1 FROM Maintenance m
            WHERE m.EquipmentID = s.EquipmentID
              AND DATE(m.MaintenanceStart) BETWEEN s.CalDate + INTERVAL 1 DAY
                                               AND s.CalDate + INTERVAL 7 DAY)
                                                                  AS label
FROM (
    SELECT
        c.CalDate,
        e.EquipmentID,
        e.EquipmentName,
        e.CategoryID,
        e.LocationID,
        EXISTS (SELECT 1 FROM Maintenance m
                WHERE m.EquipmentID = e.EquipmentID
                  AND DATE(m.MaintenanceStart) <= c.CalDate
                  AND (m.MaintenanceEnd IS NULL OR DATE(m.MaintenanceEnd) >= c.CalDate))
                                                                  AS in_maintenance,
        -- last day (<= CalDate) the equipment was under maintenance
        (SELECT MAX(LEAST(COALESCE(DATE(m.MaintenanceEnd), c.CalDate), c.CalDate))
         FROM Maintenance m
         WHERE m.EquipmentID = e.EquipmentID
           AND DATE(m.MaintenanceStart) <= c.CalDate
           AND DATE(m.MaintenanceStart) >= c.CalDate - INTERVAL 400 DAY) AS last_maint_day,
        -- date the most recent maintenance (<= CalDate) started
        (SELECT MAX(DATE(m.MaintenanceStart))
         FROM Maintenance m
         WHERE m.EquipmentID = e.EquipmentID
           AND DATE(m.MaintenanceStart) <= c.CalDate
           AND DATE(m.MaintenanceStart) >= c.CalDate - INTERVAL 400 DAY) AS last_start
    FROM (
        -- every day from 2024-01-01, generated from digits (no table needed)
        SELECT DATE '2024-01-01' + INTERVAL (d1.n + 10 * d2.n + 100 * d3.n + 1000 * d4.n) DAY
                   AS CalDate
        FROM (SELECT 0 n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL
              SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL
              SELECT 8 UNION ALL SELECT 9) d1
        CROSS JOIN (SELECT 0 n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL
                    SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL
                    SELECT 8 UNION ALL SELECT 9) d2
        CROSS JOIN (SELECT 0 n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL
                    SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL
                    SELECT 8 UNION ALL SELECT 9) d3
        CROSS JOIN (SELECT 0 n UNION ALL SELECT 1 UNION ALL SELECT 2) d4
    ) c
    CROSS JOIN Equipment e
) s;
