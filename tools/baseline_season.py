"""Archived Cosmo inputs for immutable result oracles; restores caller state."""
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def cosmo_season(season=1023):
    from battlesim.starsavior import cosmo_raid
    from battlesim.starsavior.data import SRC
    previous = cosmo_raid._DATA_FILE
    cosmo_raid.use_data(Path(SRC) / 'data/cosmo_seasons' / f'{season}.json')
    try:
        yield
    finally:
        cosmo_raid.use_data(previous)


# These oracles predate the December combat changes. Never recapture their hashes.
KEEP_RULES = {'guard_1217': 'legacy', 'guard_1203': 'legacy', 'client_se_27103103': False,
              'gwen_shock_1231': 'legacy'}
