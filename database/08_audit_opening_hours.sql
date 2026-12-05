-- READ ONLY. Diagnose existing reservations that do not fit the shared calendar.
-- Calendar mirrors common/opening_hours.py; this diagnostic does not change any data.
USE makerspace;

SELECT ReservationID, EquipmentID, UserID, StartTime, EndTime, ReservationStatus,
       CASE
         WHEN EndTime <= StartTime THEN 'Invalid duration'
         WHEN DATE(StartTime) <> DATE(EndTime) THEN 'Cross-day reservation'
         WHEN (MONTH(StartTime) = 12 AND DAY(StartTime) >= 24)
           OR (MONTH(StartTime) = 1 AND DAY(StartTime) <= 2) THEN 'Closed day'
         ELSE 'Outside daily opening hours'
       END AS AuditReason
FROM Reservation
WHERE ReservationStatus IN ('Pending', 'Confirmed', 'Completed')
  AND (
       EndTime <= StartTime
       OR DATE(StartTime) <> DATE(EndTime)
       OR (MONTH(StartTime) = 12 AND DAY(StartTime) >= 24)
       OR (MONTH(StartTime) = 1 AND DAY(StartTime) <= 2)
       OR (WEEKDAY(StartTime) < 5 AND (TIME(StartTime) < '08:00:00' OR TIME(EndTime) > '22:00:00'))
       OR (WEEKDAY(StartTime) >= 5 AND (TIME(StartTime) < '10:00:00' OR TIME(EndTime) > '18:00:00'))
  )
ORDER BY StartTime, ReservationID;
