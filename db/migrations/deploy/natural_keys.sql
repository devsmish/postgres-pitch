-- Deploy pitch:natural_keys to pg
-- requires: clubs_competitions_seasons
-- requires: matches_and_events

BEGIN;

-- Unique keys on what identifies a row in the data. The loader writes with
-- INSERT ... ON CONFLICT, which needs a unique index on those columns, and the
-- tables had only their serial id, so loading twice would have duplicated every
-- club, competition and match.

-- A club is identified by its country and its name.
CREATE UNIQUE INDEX uq_clubs_country_name ON clubs (country_id, name);

-- country_id is NULL for international competitions. By default NULLs are all
-- different in a unique index, so two such rows with the same name would not
-- conflict; NULLS NOT DISTINCT (PostgreSQL 15+) makes them conflict.
CREATE UNIQUE INDEX uq_competitions_country_type_name ON competitions (country_id, type, name) NULLS NOT DISTINCT;

-- A match is identified by its season, the two clubs and the date. matches is
-- partitioned by match_date, so a unique index has to contain it; created on
-- the partitioned table, the index exists on every partition, also on the ones
-- created later (create_year_partitions).
CREATE UNIQUE INDEX uq_matches_natural_key ON matches (season_id, home_club_id, away_club_id, match_date);

COMMIT;
