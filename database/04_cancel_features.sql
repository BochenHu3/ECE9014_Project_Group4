-- Feature view for reservation cancellation prediction (ml/train_cancel.py, ml/predictor.py).
-- Safe to re-run (CREATE OR REPLACE).
USE makerspace;

-- --------------------------------------------------------------------------
-- Cancellation prediction features: one row per reservation.
-- History features only look at the same user's EARLIER reservations whose
-- outcome is known (Completed / Cancelled), so there is no label leakage.
-- label: 1 = Cancelled, 0 = Completed, NULL = not resolved yet (to predict).
-- --------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_cancel_features AS
SELECT
    r.ReservationID,
    r.UserID,
    r.EquipmentID,
    r.StartTime,
    r.ReservationStatus,
    u.Role,
    DATEDIFF(r.StartTime, u.RegistrationDate)                     AS days_since_register,
    DAYOFWEEK(r.StartTime)                                        AS dow,          -- 1 = Sunday
    HOUR(r.StartTime)                                             AS start_hour,
    MONTH(r.StartTime)                                            AS start_month,
    TIMESTAMPDIFF(MINUTE, r.StartTime, r.EndTime) / 60            AS duration_h,
    e.CategoryID,
    e.LocationID,
    COALESCE(SUM(r.ReservationStatus IN ('Completed', 'Cancelled')) OVER w_prev, 0)
                                                                  AS prev_resolved,
    COALESCE(SUM(r.ReservationStatus = 'Cancelled') OVER w_prev, 0)
                                                                  AS prev_cancelled,
    DATEDIFF(r.StartTime,
             LAG(r.StartTime) OVER w_order)                       AS days_since_prev_res,
    COUNT(*) OVER w_30d - 1                                       AS res_last_30d,
    CASE r.ReservationStatus
        WHEN 'Cancelled' THEN 1
        WHEN 'Completed' THEN 0
    END                                                           AS label
FROM Reservation r
JOIN `User` u    ON u.UserID = r.UserID
JOIN Equipment e ON e.EquipmentID = r.EquipmentID
WINDOW
    w_order AS (PARTITION BY r.UserID ORDER BY r.StartTime, r.ReservationID),
    w_prev  AS (PARTITION BY r.UserID ORDER BY r.StartTime, r.ReservationID
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),
    w_30d   AS (PARTITION BY r.UserID ORDER BY r.StartTime
                RANGE BETWEEN INTERVAL 30 DAY PRECEDING AND CURRENT ROW);
