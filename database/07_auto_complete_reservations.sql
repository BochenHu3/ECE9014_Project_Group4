USE makerspace;

SET GLOBAL event_scheduler = ON;

DROP EVENT IF EXISTS auto_complete_reservations;

DELIMITER $$

CREATE EVENT auto_complete_reservations
ON SCHEDULE EVERY 1 MINUTE
STARTS CURRENT_TIMESTAMP + INTERVAL 1 MINUTE
ON COMPLETION PRESERVE
ENABLE
DO
BEGIN

    UPDATE Reservation
    SET ReservationStatus = 'Confirmed'
    WHERE ReservationStatus = 'Pending'
      AND StartTime <= NOW()
      AND EndTime > NOW();

    UPDATE Reservation
    SET ReservationStatus = 'Completed'
    WHERE ReservationStatus IN ('Pending', 'Confirmed')
      AND EndTime <= NOW();

END$$

DELIMITER ;

-- Immediately update existing reservations
SET @old_safe_updates = @@SESSION.SQL_SAFE_UPDATES;
SET SESSION SQL_SAFE_UPDATES = 0;

UPDATE Reservation
SET ReservationStatus = 'Confirmed'
WHERE ReservationStatus = 'Pending'
  AND StartTime <= NOW()
  AND EndTime > NOW();

UPDATE Reservation
SET ReservationStatus = 'Completed'
WHERE ReservationStatus IN ('Pending', 'Confirmed')
  AND EndTime <= NOW();

COMMIT;

SET SESSION SQL_SAFE_UPDATES = @old_safe_updates;