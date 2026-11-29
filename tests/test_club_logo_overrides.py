from scripts.import_catalog import club_logo_data


def test_annecy_uses_transparent_current_footylogos_crest():
    logo, license_text, source, override = club_logo_data({
        "source_id": "Q1140695",
        "logo_url": None,
        "logo_commons_url": "https://commons.wikimedia.org/wiki/Special:FilePath/Logo_annecy.png",
        "logo_license": "Fair use",
    })

    assert logo == "https://assets.footylogos.com/logos/fc-annecy/fc-annecy-logo-footylogos.svg"
    assert logo.endswith(".svg")
    assert "attribution" in license_text.casefold()
    assert source == "FootyLogos"
    assert override["attribution"] == "FootyLogos.com"


def test_barcelona_uses_official_club_crest_asset():
    logo, license_text, source, override = club_logo_data({
        "source_id": "Q7156",
        "logo_url": None,
        "logo_commons_url": "https://commons.wikimedia.org/wiki/Special:FilePath/Football_Club_Barcelona_Color_Update.png",
        "logo_license": "Public domain",
    })

    assert logo == "https://sportstomorrow.fcbarcelona.com/wp-content/uploads/2020/05/cropped-escudo_fcb.png"
    assert logo.startswith("https://sportstomorrow.fcbarcelona.com/")
    assert source == "FC Barcelona official website"
    assert "trademarked" in license_text.casefold()
    assert override["attribution"] == "FC Barcelona"
