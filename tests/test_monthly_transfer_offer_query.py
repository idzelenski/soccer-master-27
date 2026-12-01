from pathlib import Path


def test_monthly_transfer_offer_counter_is_a_complete_query_using_career_date():
    main=(Path(__file__).resolve().parents[1]/"app"/"main.py").read_text(encoding="utf-8")
    block=main.split("month_offer_count = conn.execute(",1)[1].split("offers_needed =",1)[0]
    assert "END >= %s" in block and "END < %s" in block
    assert "(game_state_id,managed_club_id,month_start,month_next)" in block
    assert "p.transfer_listed,p.transfer_list_min_fee" in main
    assert "coalesce(target.league_level,1)::int AS buyer_league_level" in main
