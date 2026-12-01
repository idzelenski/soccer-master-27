from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]


def test_contract_buttons_call_renew_list_and_termination_apis():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert "Переподписать контракт" in js
    assert "api('/api/players/'+encodeURIComponent(player.id)+'/contract'" in js
    assert "api('/api/players/'+encodeURIComponent(player.id)+'/transfer-list'" in js
    assert "api('/api/players/'+encodeURIComponent(player.id)+'/terminate-contract'" in js
