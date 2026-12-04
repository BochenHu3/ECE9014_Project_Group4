-- Daily usage and maintenance state per piece of equipment, for maintenance
-- need prediction (ml/train_maintenance.py, ml/predictor.py). Safe to re-run.
-- Requires the Calendar table from 05_demand_features.sql.
USE makerspace;

-- One row per (day, equipment). Always query it with a CalDate range.
--   used_hours / res_count : completed reservations that day
--   maint_start            : 1 if a maintenance record starts that day
--   in_maintenance         : 1 if the equipment is under maintenance that day
--                            (open-ended for records with no end yet)
CREATE OR REPLACE VIEW v_maintenance_daily AS
SELECT
    c.CalDate,
    e.EquipmentID,
    e.EquipmentName,
    e.CategoryID,
    e.LocationID,
    COALESCE(u.used_hours, 0) AS used_hours,
    COALESCE(u.res_count, 0)  AS res_count,
    EXISTS (SELECT 1 FROM Maintenance m
            WHERE m.EquipmentID = e.EquipmentID
              AND DATE(m.MaintenanceStart) = c.CalDate)          AS maint_start,
    EXISTS (SELECT 1 FROM Maintenance m
            WHERE m.EquipmentID = e.EquipmentID
              AND DATE(m.MaintenanceStart) <= c.CalDate
              AND (m.MaintenanceEnd IS NULL
                   OR DATE(m.MaintenanceEnd) >= c.CalDate))      AS in_maintenance
FROM Calendar c
CROSS JOIN Equipment e
LEFT JOIN (
    SELECT DATE(r.StartTime)                                        AS d,
           r.EquipmentID,
           SUM(TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime)) / 60  AS used_hours,
           COUNT(*)                                                 AS res_count
    FROM Reservation r
    WHERE r.ReservationStatus = 'Completed'
    GROUP BY DATE(r.StartTime), r.EquipmentID
) u ON u.d = c.CalDate AND u.EquipmentID = e.EquipmentID;
