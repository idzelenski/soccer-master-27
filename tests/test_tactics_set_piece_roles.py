from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_tactics_exposes_only_the_five_requested_roles_and_persists_them():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    tactics = js.split("function renderTactics(", 1)[1].split("function locateTacticPlayer(", 1)[0]
    for label in ("Капитан", "Пенальти", "Штрафной", "Левый угловой", "Правый угловой"):
        assert label in tactics
    assert "<h3>Роли</h3>" in tactics
    assert "Роли игроков" not in tactics
    assert "data-player-role" not in tactics
    assert "data-set-piece-role" in tactics
    assert "set_piece_roles" in js
    assert "Исполнители стандартов должны входить в стартовый состав" in main


def test_set_piece_roles_are_used_by_match_simulation():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    lineups = main.split("def _match_lineups", 1)[1].split("def _record_match_detail", 1)[0]
    match = main.split("def _record_match_detail", 1)[1].split("def simulate_matchday", 1)[0]
    assert "t.style->'set_piece_roles'" in lineups
    assert 'role_players.get("captain")' in match
    assert 'role_players.get("penalty")' in match
    assert '"free_kick", "left_corner", "right_corner"' in match
    assert '"penalty_goal"' in match and '"penalty_miss"' in match


def test_news_names_the_winner_of_a_completed_final():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    news = main.split('@app.get("/api/news")', 1)[1].split('@app.get("/api/tournaments")', 1)[0]
    assert 'row["headline"] = winner_name + " выиграл " + tournament_name + "!"' in news
    assert 'row["winner_name"] = winner_name' in news
    assert "стал победителем турнира" in news

 
 
def test_role_assignments_are_repaired_when_the_formation_changes():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    render = js.split("function renderTactics(", 1)[1].split("function setupTacticsInteractions(", 1)[0]
    assert "preferredSetPiecePositions" in render
    assert "if (!setPiecePlayers.some(player => String(player.id) === selectedRoleId))" in render
    assert 'settings.set_piece_roles[role] = fallback ? String(fallback.id) : ""' in render
