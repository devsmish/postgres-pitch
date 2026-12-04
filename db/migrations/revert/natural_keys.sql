-- Revert pitch:natural_keys from pg

BEGIN;

DROP INDEX uq_matches_natural_key;
DROP INDEX uq_competitions_country_type_name;
DROP INDEX uq_clubs_country_name;

COMMIT;
