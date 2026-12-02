-- Restore sensor readings from the backup made by this import.
-- This also removes readings recorded after replacement.
START TRANSACTION;
DELETE FROM `api_sensorreading`;
INSERT INTO `api_sensorreading` SELECT * FROM `api_sensorreading_backup_20261016_1050`;
COMMIT;
