from pathlib import Path

from app.engine import (
    calculate_season_development,
    develop_attributes_for_season,
    morale_overall_modifier,
    player_match_fitness_modifier,
    apply_match_attribute_progress,
    overall_from_attribute_delta,
    calculate_team_hype_percentage,
    player_market_performance_multiplier,
)
from app.main import player_baseline_snapshot, contract_year_limit_for_age


def test_dynamic_overall_morale_penalty_is_capped_at_minus_three():
    assert morale_overall_modifier(0) == -3
    assert morale_overall_modifier(70) == 0
    assert morale_overall_modifier(100) == 2


def test_match_fitness_can_affect_match_performance_without_changing_dynamic_overall():
    exhausted = {"morale": 70, "sharpness": 0, "fatigue": 100}
    assert morale_overall_modifier(exhausted["morale"]) == 0
    assert player_match_fitness_modifier(exhausted) == -2
    assert player_match_fitness_modifier({"sharpness": 85, "fatigue": 0}) == 0


def test_young_player_with_minutes_and_strong_performances_develops():
    delta, remainder = calculate_season_development(
        overall=70, potential=90, age=20, minutes_played=2_400,
        team_matches=34, average_rating=7.6, form=80, morale=80,
    )
    assert 1 <= delta <= 8
    assert -1 < remainder < 1


def test_season_development_is_capped_and_never_crosses_overall_bounds():
    upward, _ = calculate_season_development(
        overall=99, potential=100, age=18, minutes_played=3_000,
        team_matches=34, average_rating=8.0, form=100, morale=100,
        growth_progress=0.9,
    )
    downward, _ = calculate_season_development(
        overall=41, potential=50, age=40, minutes_played=0,
        team_matches=34, average_rating=5.0, form=0, morale=0,
    )
    assert upward <= 1
    assert 40 <= 41 + downward
    assert -8 <= upward <= 8
    assert -8 <= downward <= 8


def test_unused_player_does_not_accumulate_a_large_single_season_drop():
    delta, _ = calculate_season_development(
        overall=72, potential=80, age=19, minutes_played=0,
        team_matches=38, average_rating=None, form=50, morale=70,
    )
    assert -3 <= delta <= 1


def test_attribute_development_changes_role_relevant_stats_and_keeps_bounds():
    before = {"PAC": 80, "SHO": 80, "PAS": 80, "DRI": 80, "DEF": 80, "PHY": 80}
    after = develop_attributes_for_season("ST", before, 3, "2026/27")
    assert after != before
    assert all(1 <= value <= 99 for value in after.values())
    assert sum(after.values()) == sum(before.values()) + 3


def test_career_baseline_snapshot_captures_all_original_player_values():
    attributes = {"PAC": 81, "SHO": 76, "PAS": 70, "DRI": 78, "DEF": 42, "PHY": 74}
    snapshot = player_baseline_snapshot(82, 88, 42_000_000, attributes)
    assert snapshot == {
        "overall": 82,
        "potential": 88,
        "market_value": 42_000_000,
        "attributes": attributes,
        "captured_at_creation": True,
    }


def test_career_reset_recreates_players_from_catalogs_without_mutating_sources():
    source = Path("app/main.py").read_text(encoding="utf-8")
    reset = source.split('@app.post("/api/saves/restart")', 1)[1].split(
        '@app.get("/api/dashboard")', 1
    )[0]
    creation = source.split('@app.post("/api/saves")', 1)[1].split(
        '@app.post("/api/saves/restart")', 1
    )[0]
    progression = source.split("def update_player_season_development(", 1)[1].split(
        "def _allocate_integer(", 1
    )[0]

    assert "DELETE FROM game_states WHERE manager_id=%s RETURNING id" in reset
    assert "world_player_catalog" not in reset
    assert "fc27_player_catalog" not in reset
    assert "FROM sm27_player_baseline_catalog b" in creation
    assert "FROM world_player_catalog wp" not in creation
    assert "LEFT JOIN fc27_player_catalog fc" not in creation
    assert "baseline_overall=coalesce(baseline_overall,%s)" in creation
    assert '"sm27_baseline": player_baseline_snapshot(' in creation
    assert "team['source_id']" in creation
    assert "UPDATE players" in progression
    assert "UPDATE world_player_catalog" not in progression
    assert "UPDATE fc27_player_catalog" not in progression



def test_match_stats_immediately_change_attributes_and_base_ovr():
    before = {
        "PAC": 80, "SHO": 78, "PAS": 72, "DRI": 76, "DEF": 40, "PHY": 70,
        "FIN": 78, "POS": 77, "VIS": 72, "COM": 70, "ACC": 81, "SPR": 80,
    }
    updated = apply_match_attribute_progress(
        "ST", before,
        {"minutes_played": 90, "rating": 8.5, "goals": 2, "assists": 1,
         "shots": 5, "shots_on_target": 4, "is_mvp": True},
        growth_multiplier=1.05,
    )
    assert updated["SHO"] > before["SHO"]
    assert updated["FIN"] > before["FIN"]
    assert updated["PAS"] > before["PAS"]
    assert overall_from_attribute_delta("ST", 78, before, updated) >= 78


def test_ovr_can_exceed_potential_but_never_exceeds_game_scale():
    before = {"PAC": 70, "SHO": 70, "PAS": 70, "DRI": 70, "DEF": 35, "PHY": 65}
    after = {**before, "PAC": 99, "SHO": 99, "PAS": 95, "DRI": 99, "PHY": 95}
    assert overall_from_attribute_delta("ST", 75, before, after) > 78
    assert overall_from_attribute_delta("ST", 75, before, after) <= 100


def test_team_results_only_add_small_market_hype():
    assert calculate_team_hype_percentage(0, 0) == 0
    assert calculate_team_hype_percentage(5, 0) <= 0.02
    assert calculate_team_hype_percentage(0, 5) < calculate_team_hype_percentage(5, 0)


def test_individual_stats_change_market_multiplier():
    neutral = player_market_performance_multiplier(6.5)
    strong = player_market_performance_multiplier(7.7, goals=4, assists=2)
    poor = player_market_performance_multiplier(5.5)
    assert strong > neutral
    assert poor < neutral
    assert 0.97 <= poor <= 1.05
    assert 0.97 <= strong <= 1.05



def test_regular_young_performers_receive_visible_season_growth():
    delta, _ = calculate_season_development(
        overall=70, potential=90, age=20, minutes_played=2_400,
        team_matches=34, average_rating=6.8, form=65, morale=75,
    )
    assert 2 <= delta <= 3


def test_ageing_regulars_are_not_forced_to_decline_after_average_performances():
    delta, _ = calculate_season_development(
        overall=80, potential=81, age=33, minutes_played=2_400,
        team_matches=34, average_rating=6.7, form=55, morale=75,
    )
    assert delta >= 0


def test_bench_only_young_players_cannot_gain_multiple_ovr_points():
    delta, _ = calculate_season_development(
        overall=70, potential=90, age=20, minutes_played=0,
        team_matches=34, average_rating=None, form=50, morale=70,
    )
    assert delta <= 1


def test_average_match_performance_can_accumulate_positive_skill_growth():
    before = {"PAC": 70, "SHO": 70, "PAS": 70, "DRI": 70, "DEF": 70, "PHY": 70}
    after = apply_match_attribute_progress(
        "CM", before, {"minutes_played": 90, "rating": 6.7},
        growth_multiplier=1.0,
    )
    assert after["PAS"] > before["PAS"]


def test_contract_duration_limits_shorten_with_player_age():
    assert contract_year_limit_for_age(20) == 5
    assert contract_year_limit_for_age(25) == 4
    assert contract_year_limit_for_age(30) == 3
    assert contract_year_limit_for_age(33) == 2
    assert contract_year_limit_for_age(36) == 1


def test_matchday_conditions_do_not_penalise_bench_form_for_every_fixture():
    source = Path("app/main.py").read_text(encoding="utf-8")
    block = source.split("def update_player_conditions_for_matchday(", 1)[1].split(
        "def update_player_condition(", 1
    )[0]
    assert "-2*(cg.games-coalesce(pm.appearances,0))" not in block
    assert "+coalesce(cg.wins,0)::int" in block
    assert "- participation.games" in block
    assert "count(*) FILTER (WHERE points=3)::int AS wins" in block



def test_contract_extension_helper_preserves_unrequested_option_state():
    from app.main import contract_extension_option_accepted

    assert contract_extension_option_accepted(25, False) is False
    assert contract_extension_option_accepted(36, True) is False
    assert contract_extension_option_accepted(25, True) is True
