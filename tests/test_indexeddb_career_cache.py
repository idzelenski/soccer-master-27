from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")


def test_persistent_cache_is_scoped_to_the_current_manager_and_save():
    scope = APP_JS.split("function careerApiCacheScope()", 1)[1].split(
        "function careerApiCacheTtl", 1
    )[0]
    assert "state.manager?.id" in scope
    assert "state.save?.id" in scope
    assert "String(managerId) + ':' + String(saveId)" in scope


def test_cache_allowlist_contains_only_short_lived_read_models():
    policy = APP_JS.split("function careerApiCacheTtl(url)", 1)[1].split(
        "function openCareerApiCache", 1
    )[0]
    assert "'/api/dashboard'" in policy
    assert "'/api/squad'" in policy
    assert "'/api/tactics'" in policy
    assert "'/api/fixtures'" in policy
    assert "'/api/tournaments'" in policy
    assert "'/api/news'" in policy
    assert "'/api/season/awards'" in policy
    assert "'/api/market/options'" in policy
    assert "/api/me" not in policy
    assert "/api/market/players" not in policy
    assert "/api/market/transfers" not in policy
    assert "/api/market/watchlist" not in policy


def test_successful_mutations_clear_memory_and_persistent_cache():
    api = APP_JS.split("async function api(url, options = {})", 1)[1].split(
        "function loadTabData", 1
    )[0]
    assert "if (method !== 'GET')" in api
    assert "state.cacheEpoch += 1" in api
    assert "state.tabCache = {}" in api
    assert "await clearCareerApiCache()" in api
    assert "writeCareerApiCache(url, data)" in api


def test_manual_career_tab_invalidation_also_clears_indexeddb():
    invalidate = APP_JS.split("function invalidateCareerTabs()", 1)[1].split(
        "async function preloadCareerTabs", 1
    )[0]
    assert "state.cacheEpoch += 1" in invalidate
    assert "state.tabCache = {}" in invalidate
    assert "void clearCareerApiCache()" in invalidate
