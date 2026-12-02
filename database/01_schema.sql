CREATE DATABASE IF NOT EXISTS makerspace;

USE makerspace;

-- 1. User
CREATE TABLE `User` (
    UserID INT AUTO_INCREMENT PRIMARY KEY,
    FirstName VARCHAR(50) NOT NULL,
    LastName VARCHAR(50) NOT NULL,
    Email VARCHAR(255) NOT NULL,
    Role VARCHAR(30) NOT NULL,
    RegistrationDate DATE NOT NULL
);

-- 2. EquipmentCategory
CREATE TABLE EquipmentCategory (
    CategoryID INT AUTO_INCREMENT PRIMARY KEY,
    CategoryName VARCHAR(100) NOT NULL,
    CategoryDescription VARCHAR(255)
);

-- 3. LabLocation
CREATE TABLE LabLocation (
    LocationID INT AUTO_INCREMENT PRIMARY KEY,
    BuildingName VARCHAR(100) NOT NULL,
    RoomNumber VARCHAR(30) NOT NULL,
    LocationDescription VARCHAR(255)
);

-- 4. Equipment
CREATE TABLE Equipment (
    EquipmentID INT AUTO_INCREMENT PRIMARY KEY,
    EquipmentName VARCHAR(100) NOT NULL,
    EquipmentStatus VARCHAR(30) NOT NULL,
    CategoryID INT NOT NULL,
    LocationID INT NOT NULL,
    FOREIGN KEY (CategoryID)
        REFERENCES EquipmentCategory(CategoryID),
    FOREIGN KEY (LocationID)
        REFERENCES LabLocation(LocationID)
);

-- 5. Reservation
CREATE TABLE Reservation (
    ReservationID INT AUTO_INCREMENT PRIMARY KEY,
    StartTime DATETIME NOT NULL,
    EndTime DATETIME NOT NULL,
    ReservationStatus VARCHAR(30) NOT NULL,
    UserID INT NOT NULL,
    EquipmentID INT NOT NULL,
    FOREIGN KEY (UserID)
        REFERENCES `User`(UserID),
    FOREIGN KEY (EquipmentID)
        REFERENCES Equipment(EquipmentID)
);

-- 6. Maintenance
CREATE TABLE Maintenance (
    MaintenanceID INT AUTO_INCREMENT PRIMARY KEY,
    MaintenanceStart DATETIME NOT NULL,
    MaintenanceEnd DATETIME,
    MaintenanceDescription VARCHAR(255),
    MaintenanceStatus VARCHAR(30) NOT NULL,
    EquipmentID INT NOT NULL,
    FOREIGN KEY (EquipmentID)
        REFERENCES Equipment(EquipmentID)
);

SHOW TABLES;