# seed

One-off scripts for the initial historical load, used when the database is created. Scripts that load or update data on
an ongoing basis live in [scripts/etl](../../scripts/etl/). Sources and licenses: [DATA_SOURCES.md](../../DATA_SOURCES.md).

`../../../db/seed/bulk_load.py` loads the club leagues and cups of OpenFootball: countries, competitions, seasons, clubs and matches.
National teams and players are a separate step (not written yet).

## Load

The cluster must be up and migrated (`make up`, `make migrate`). You need `git`, the password of `etl_writer` in `.env`,
and inside the virtual environment:

```bash
pip install -r requirements.txt
make seed
```

`make seed` clones the repositories into `db/seed/.openfootball/` (not committed), checks out the commits of
[sources.lock](../../../db/seed/sources.lock) and loads everything. A part of the data, or only the plan without a database:

```bash
make seed SEED_ARGS="--only en.1,de.1"
make seed SEED_ARGS="--only en.1 --season 2024-25"
make seed SEED_ARGS="--dry-run"
```

`python db/seed/bulk_load.py --help` lists the other options (host, port, database, `.env` file, source directory).

At the end the loader prints, per table, how many rows it read, inserted, updated and skipped (already there with the
same values). Before that it lists what it does not load: lines written twice in the source, matches with a team that is
not known yet, goal lines, and lines the parser did not understand.

## How it behaves

- It connects as `etl_writer` through the write endpoint (`:5000`), that is through PgBouncer in transaction mode. The
  role needs `SELECT`, `INSERT` and `UPDATE`, no more; the loader checks this first and says what is missing.
- Rows go with `COPY` into a temporary table and from there with `INSERT ... ON CONFLICT` into the target table.
- A second run on the same commits inserts and updates nothing. Sequence values are still used up.
- Countries, competitions, seasons and clubs are one transaction, then every season of matches is one transaction. After
  an interrupted run, start it again.
- The plan is always built from all files, so a partial load uses the same club keys and names as a full one.

## Rules

| Topic | Rule |
|---|---|
| Keys | clubs: country and name; competitions: country, type, name; matches: season, home, away, date |
| Club | a country and a normalised name; the name is the one of the latest season, all spellings are in `external_ref.names` |
| Same key in one season | two different clubs: their names are compared strictly (`CD Ibiza`, `UD Ibiza`) |
| Other spellings | joined only if listed in [club_aliases.csv](../../../db/seed/club_aliases.csv) |
| Competition name | the title of its latest season |
| Status | `awarded` is loaded as `finished`, `abandoned` and `walkover` as `cancelled`; the original is in `external_ref.status` |
| Time | the time of the source stored as UTC; without one 00:00 and `external_ref.time_known = false` |
| Score | at the end of play, extra time included; full time, half time, extra time and shoot-out are in `external_ref` |
| Countries | ISO 3166-1 alpha-3; `ENG`, `SCO`, `WAL`, `NIR` for the British nations, `XKX` for Kosovo |

## Known limits

- A match that a newer commit of the source moves to another date is loaded as a second match: the date is part of the
  key, and `etl_writer` cannot delete.
- A competition that gets a new title in a newer commit is loaded as a new competition.
- A club that plays in the competitions of another country (Welsh clubs in English leagues) is a second club there.
- Wimbledon FC and AFC Wimbledon are one club.

## Code

- `../../../db/seed/bulk_load.py`: builds the plan from the files and loads it.
- `footballtxt.py`: reads one Football.TXT file and returns its matches. The notation of the scores is explained in its
  docstring. It reports every line it did not understand instead of dropping it.
- `sources.py`: which files of the cloned repositories hold matches, which competition and country each is, and which
  file wins when two hold the same competition and season. Also the table of countries and their codes.
- [scripts/lib/pitchdb.py](../../scripts/lib/pitchdb.py): connection, upsert and club name matching, shared with the
  recurring ETL.

Tests (no database and no network), inside the virtual environment:

```bash
make seed-test
```

## What the parser was checked against

On the selected files (487 files, 159,455 matches): the number of matches equals the `# Matches` line of every file
except two files of England with 12 lines written twice in the source. The same files in `football.json` at
`e6744429ee`, which OpenFootball generates from them, give the same total for the four national repositories (59,381
matches). In 37 of them the JSON has less than the TXT (30 have no result in the JSON, the others lack the half time);
in no match do both files hold a value and disagree, except one kick-off time (the TXT says 20:40, the JSON 20:30). The
dates are equal except 419 matches that the JSON dates a year early. Details and the other properties of the data are in
the "Known quirks" section of DATA_SOURCES.md.
