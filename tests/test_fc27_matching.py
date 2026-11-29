from scripts.import_fc27_ratings import alpha3, choose_match


def test_localized_nationalities_normalize_to_matching_ea_codes():
    assert alpha3("Vlag van België") == "BEL"
    assert alpha3("Pays-Bas") == "NLD"
    assert alpha3("Türkiye") == "TUR"
    assert alpha3("NGR") == "NGA"
    assert alpha3("ROM") == "ROU"
    assert alpha3("JAP") == "JPN"


def test_broad_source_position_can_match_verified_ea_position_at_same_club():
    candidate = {
        "ea_player_id": 242003,"nationality_code": "BEL","position": "LM",
        "club_name": "Royal Antwerp FC","overall": 72,
    }
    result = choose_match("Daam Foulon","Vlag van België","Royal Antwerp FC","DF",{
        "daamfoulon":[candidate],
    })
    assert result == candidate


def test_specific_source_position_does_not_allow_cross_group_match():
    candidate = {
        "ea_player_id": 242003,"nationality_code": "BEL","position": "LM",
        "club_name": "Royal Antwerp FC","overall": 72,
    }
    assert choose_match("Daam Foulon","Vlag van België","Royal Antwerp FC","CB",{
        "daamfoulon":[candidate],
    }) is None


def test_exact_name_with_conflicting_nationality_is_rejected():
    candidate = {
        "ea_player_id": 242003,"nationality_code": "BEL","position": "LM",
        "club_name": "Royal Antwerp FC","overall": 72,
    }
    assert choose_match("Daam Foulon","France","Royal Antwerp FC","DF",{
        "daamfoulon":[candidate],
    }) is None
