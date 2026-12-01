from datetime import date, datetime, timezone

from app.main import player_available_for_match, player_condition_modifier


def test_dynamic_overall_responds_to_form_morale_and_match_fitness():
    neutral = {"form": 50, "morale": 70, "sharpness": 85, "fatigue": 0}
    assert player_condition_modifier(neutral) == 0
    assert player_condition_modifier({**neutral, "form": 100}) > 0
    assert player_condition_modifier({**neutral, "morale": 100}) > 0
    assert player_condition_modifier({**neutral, "sharpness": 0, "fatigue": 100}) < 0


def test_dynamic_overall_is_bounded():
    assert player_condition_modifier({"form": 100, "morale": 100, "sharpness": 100, "fatigue": 0}) <= 6
    assert player_condition_modifier({"form": 0, "morale": 0, "sharpness": 0, "fatigue": 100}) >= -9


def test_missing_condition_values_are_neutral():
    assert player_condition_modifier({}) == 0
    assert player_condition_modifier(
        {"form": None, "morale": None, "sharpness": None, "fatigue": None}
    ) == 0


def test_injured_player_returns_on_the_return_date():
    player = {"injury_until": date(2026, 12, 1), "suspension_matches": 0}
    assert not player_available_for_match(player, date(2026, 11, 30))
    assert player_available_for_match(player, date(2026, 12, 1))


def test_datetime_and_iso_injury_dates_are_supported():
    player_datetime = {
        "injury_until": datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
        "suspension_matches": 0,
    }
    player_string = {"injury_until": "2026-12-01", "suspension_matches": 0}
    assert not player_available_for_match(player_datetime, date(2026, 11, 30))
    assert not player_available_for_match(player_string, date(2026, 11, 30))


def test_suspended_player_is_unavailable_even_without_an_injury():
    assert not player_available_for_match(
        {"injury_until": None, "suspension_matches": 1}, date(2026, 11, 24)
    )


def test_available_player_can_return_to_the_lineup():
    assert player_available_for_match(
        {"injury_until": None, "suspension_matches": 0}, date(2026, 11, 24)
    )


def test_form_and_morale_are_updated_from_individual_ratings_not_team_result():
    from pathlib import Path

    source = Path("app/main.py").read_text(encoding="utf-8")
    updater = source.split("def update_player_condition(", 1)[1].split(
        "def advance_position_training(", 1
    )[0]
    assert "avg(rating)::float AS average_rating" in updater
    assert "participation.average_rating" in updater
    assert 'result == "win"' not in updater
    assert 'result == "loss"' not in updater



def test_squad_endpoint_binds_date_and_season_parameters_in_sql_order():
    from pathlib import Path

    source = Path("app/main.py").read_text(encoding="utf-8")
    route = source.split('@app.get("/api/squad")', 1)[1].split(
        '@app.post("/api/players/', 1
    )[0]
    assert "AND f.match_date::date>=%s" in route
    assert "AND f.season=%s AND f.status='completed'" in route
    assert '(save["game_date"], save["season"], save["season"], save["id"], save["managed_club_id"])' in route


def test_match_development_is_batched_once_after_the_round():
    from pathlib import Path

    source = Path("app/main.py").read_text(encoding="utf-8")
    simulation = source.split("def simulate_matchday(", 1)[1].split(
        '@app.post("/api/game/advance")', 1
    )[0]
    assert simulation.count("update_players_after_matchday(") == 1
    assert "fixture_ids.append(uuid.UUID(str(fixture[\"id\"])))" in simulation
    assert "update_player_conditions_for_matchday(" in simulation
    assert "update_matchday_tables(" in simulation
    assert "if completed:" in simulation
