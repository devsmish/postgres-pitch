# seed

One-off scripts for the initial historical load, used when the database is created (OpenFootball, international_results,
Fjelstul World Cup Database, Wikidata; planned: `bulk_load.py`). See [DATA_SOURCES.md](../../DATA_SOURCES.md). Scripts that load or update
data on an ongoing basis live in [scripts/etl](../../scripts/etl/).

## What is here

- `../../../db/seed/footballtxt.py`: reads one Football.TXT file of OpenFootball and returns its matches (date, time, teams, the scores
  full time / half time / extra time / shoot-out, status, round, stadium). The notation of the scores is explained in its
  docstring. It reports every line it did not understand instead of dropping it.
- `../../../db/seed/sources.py`: which files of the cloned repositories (`england`, `deutschland`, `espana`, `italy`, `europe`) hold matches,
  which competition and country each is, and which file wins when two hold the same competition and season (the main
  repository over `deutschland/openliga`). Also the table of countries and their codes.

Tests (standard `unittest`, no database and no network), inside the virtual environment:

```bash
make seed-test
```

## What the parser was checked against

On the selected files (487 files, 159,455 matches): the number of matches equals the `# Matches` line of every file
except two files of England with 12 lines written twice in the source. The same files in `football.json`, which OpenFootball
generates from them, give the same total for the four national repositories (59,381 matches). In 37 of them the JSON has
less than the TXT (30 have no result in the JSON, the others lack the half time); in no match do both files hold a value
and disagree, except one kick-off time (the TXT says 20:40, the JSON 20:30). The dates are equal except 419 matches
that the JSON dates a year early. Details and the other properties of the data are in the "Known quirks" section of
DATA_SOURCES.md.
