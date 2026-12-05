-- Apply once to the existing local/demo makerspace database.
-- Requires an administrative account: global scheduler and EVENT privileges.
-- Back up before running; past confirmed reservations intentionally become Completed.
USE makerspace;

SET GLOBAL event_scheduler = ON;

-- Recreate only this named event so rerunning the script installs its latest definition.
DROP EVENT IF EXISTS auto_complete_reservations;
CREATE EVENT auto_complete_reservations
ON SCHEDULE EVERY 1 MINUTE
STARTS CURRENT_TIMESTAMP + INTERVAL 1 MINUTE
ON COMPLETION PRESERVE
ENABLE
COMMENT 'Complete expired confirmed reservations (time-based simulation)'
DO
    UPDATE Reservation
    SET ReservationStatus = 'Completed'
    WHERE ReservationStatus = 'Confirmed'
      AND EndTime <= NOW();

-- Catch up immediately instead of waiting for the first scheduled run.
UPDATE Reservation
SET ReservationStatus = 'Completed'
WHERE ReservationStatus = 'Confirmed'
  AND EndTime <= NOW();
COMMIT;

-- Verification; these statements do not change application records.
SHOW VARIABLES LIKE 'event_scheduler';
SHOW EVENTS FROM makerspace;
SELECT NOW() AS DatabaseTime, @@session.time_zone AS SessionTimeZone;
SELECT ReservationStatus, COUNT(*) AS ReservationCount
FROM Reservation
GROUP BY ReservationStatus;
