from app.catalog_exclusions import (
    HISTORICAL_ROSTER_EXCLUSIONS,
    is_historical_roster_excluded,
)


def test_levante_historical_exclusions_are_complete_and_unique():
    excluded = HISTORICAL_ROSTER_EXCLUSIONS["Q8823"]
    assert len(excluded) == 14
    assert len(set(excluded)) == 14
    assert "Q351473" in excluded
    assert "Q7358599" in excluded


def test_historical_exclusion_is_scoped_to_levante():
    assert is_historical_roster_excluded("Q8823", "Q351473")
    assert not is_historical_roster_excluded("Q8701", "Q351473")
    assert not is_historical_roster_excluded("Q8823", "Q116908746")
    assert not is_historical_roster_excluded(None, "Q351473")
    assert not is_historical_roster_excluded("Q8823", None)
