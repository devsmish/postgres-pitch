-- Verify pitch:natural_keys on pg

-- The three unique indexes exist on the right columns and are valid (on a
-- partitioned table an index is valid only when every partition has its part),
-- the one on competitions treats NULLs as equal, and every partition of matches
-- has its part of the matches index.
DO $$
BEGIN
    ASSERT (
        SELECT count(*)
        FROM pg_index AS i
        INNER JOIN pg_class AS c ON i.indexrelid = c.oid
        WHERE
            c.relname = 'uq_clubs_country_name'
            AND i.indrelid = 'public.clubs'::regclass
            AND i.indisunique AND i.indisvalid
            AND pg_get_indexdef(c.oid) LIKE '%(country_id, name)'
    ) = 1, 'uq_clubs_country_name should be a valid unique index on clubs (country_id, name)';

    ASSERT (
        SELECT count(*)
        FROM pg_index AS i
        INNER JOIN pg_class AS c ON i.indexrelid = c.oid
        WHERE
            c.relname = 'uq_competitions_country_type_name'
            AND i.indrelid = 'public.competitions'::regclass
            AND i.indisunique AND i.indisvalid AND i.indnullsnotdistinct
            AND pg_get_indexdef(c.oid) LIKE '%(country_id, type, name) NULLS NOT DISTINCT'
    ) = 1, 'uq_competitions_country_type_name should be a valid unique index on competitions (country_id, type, name), NULLS NOT DISTINCT';

    ASSERT (
        SELECT count(*)
        FROM pg_index AS i
        INNER JOIN pg_class AS c ON i.indexrelid = c.oid
        WHERE
            c.relname = 'uq_matches_natural_key'
            AND i.indrelid = 'public.matches'::regclass
            AND i.indisunique AND i.indisvalid
            AND pg_get_indexdef(c.oid) LIKE '%(season_id, home_club_id, away_club_id, match_date)'
    ) = 1, 'uq_matches_natural_key should be a valid unique index on matches (season_id, home_club_id, away_club_id, match_date)';

    ASSERT NOT EXISTS (
        SELECT 1
        FROM pg_inherits AS h
        WHERE
            h.inhparent = 'public.matches'::regclass
            AND NOT EXISTS (
                SELECT 1
                FROM pg_index AS ci
                INNER JOIN pg_inherits AS ih ON ci.indexrelid = ih.inhrelid
                WHERE
                    ci.indrelid = h.inhrelid
                    AND ih.inhparent = 'public.uq_matches_natural_key'::regclass
            )
    ), 'every partition of matches should have its part of uq_matches_natural_key';
END
$$;
