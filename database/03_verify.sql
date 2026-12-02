USE makerspace;

-- Verify the number of records
SELECT 'User' AS TableName, COUNT(*) AS TotalRows FROM `User`
UNION ALL
SELECT 'EquipmentCategory', COUNT(*) FROM EquipmentCategory
UNION ALL
SELECT 'LabLocation', COUNT(*) FROM LabLocation
UNION ALL
SELECT 'Equipment', COUNT(*) FROM Equipment
UNION ALL
SELECT 'Reservation', COUNT(*) FROM Reservation
UNION ALL
SELECT 'Maintenance', COUNT(*) FROM Maintenance;


SHOW CREATE TABLE `User`;
SHOW CREATE TABLE EquipmentCategory;
SHOW CREATE TABLE LabLocation;
SHOW CREATE TABLE Equipment;
SHOW CREATE TABLE Reservation;
SHOW CREATE TABLE Maintenance;