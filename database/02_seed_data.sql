USE makerspace;

-- 1. User
INSERT INTO `User`
    (UserID, FirstName, LastName, Email, Role, RegistrationDate)
VALUES
    (1, 'John', 'Smith', 'john@example.com', 'Student', '2026-09-01'),
    (2, 'Emily', 'Brown', 'emily@example.com', 'Student', '2026-09-02'),
    (3, 'Michael', 'Wilson', 'michael@example.com', 'Faculty', '2026-09-03'),
    (4, 'Sarah', 'Lee', 'sarah@example.com', 'Staff', '2026-09-04'),
    (5, 'David', 'Chen', 'david@example.com', 'Student', '2026-09-05'),
    (6, 'Jessica', 'Taylor', 'jessica@example.com', 'Student', '2026-09-06');


-- 2. EquipmentCategory
INSERT INTO EquipmentCategory
    (CategoryID, CategoryName, CategoryDescription)
VALUES
    (1, '3D Printing', '3D printers and related equipment'),
    (2, 'Laser Cutting', 'Laser cutting and engraving equipment'),
    (3, 'Electronics', 'Electronic testing and prototyping tools'),
    (4, 'Woodworking', 'Woodworking tools and machines');


-- 3. LabLocation
INSERT INTO LabLocation
    (LocationID, BuildingName, RoomNumber, LocationDescription)
VALUES
    (1, 'Engineering Building', '101', '3D printing laboratory'),
    (2, 'Engineering Building', '102', 'Fabrication laboratory'),
    (3, 'Engineering Building', '103', 'Electronics laboratory');


-- 4. Equipment
INSERT INTO Equipment
    (EquipmentID, EquipmentName, EquipmentStatus, CategoryID, LocationID)
VALUES
    (1, '3D Printer A', 'Available', 1, 1),
    (2, '3D Printer B', 'Available', 1, 1),
    (3, 'Laser Cutter A', 'Maintenance', 2, 2),
    (4, 'Laser Cutter B', 'Available', 2, 2),
    (5, 'Oscilloscope', 'Available', 3, 3),
    (6, 'Soldering Station', 'Available', 3, 3),
    (7, 'Drill Press', 'Available', 4, 2),
    (8, 'Table Saw', 'Maintenance', 4, 2);


-- 5. Reservation
INSERT INTO Reservation
    (ReservationID, StartTime, EndTime, ReservationStatus, UserID, EquipmentID)
VALUES
    (1, '2026-11-20 09:00:00', '2026-11-20 11:00:00', 'Completed', 1, 1),
    (2, '2026-11-21 13:00:00', '2026-11-21 15:00:00', 'Completed', 2, 2),
    (3, '2026-11-22 10:00:00', '2026-11-22 12:00:00', 'Cancelled', 3, 4),
    (4, '2026-11-23 14:00:00', '2026-11-23 16:00:00', 'Completed', 1, 5),
    (5, '2026-12-02 09:00:00', '2026-12-02 11:00:00', 'Confirmed', 4, 6),
    (6, '2026-12-03 10:00:00', '2026-12-03 12:00:00', 'Confirmed', 5, 7),
    (7, '2026-12-04 13:00:00', '2026-12-04 15:00:00', 'Pending', 2, 1),
    (8, '2026-12-05 14:00:00', '2026-12-05 16:00:00', 'Pending', 5, 4);


-- 6. Maintenance
INSERT INTO Maintenance
    (MaintenanceID, MaintenanceStart, MaintenanceEnd,
     MaintenanceDescription, MaintenanceStatus, EquipmentID)
VALUES
    (1, '2026-11-10 09:00:00', '2026-11-10 12:00:00',
     'Routine inspection', 'Completed', 1),

    (2, '2026-11-15 10:00:00', '2026-11-15 14:00:00',
     'Nozzle replacement', 'Completed', 2),

    (3, '2026-11-28 09:00:00', NULL,
     'Laser alignment repair', 'In Progress', 3),

    (4, '2026-11-29 10:00:00', NULL,
     'Blade replacement', 'In Progress', 8);