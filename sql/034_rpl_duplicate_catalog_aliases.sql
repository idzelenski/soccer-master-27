-- Keep the three synthetic seed rows for provenance, but exclude them from
-- the active RPL pool: OpenFootballBase provides canonical Wikidata rows for
-- the same Transfermarkt clubs. This leaves 16 unique 2026/27 participants.
-- No catalog/player rows are deleted.

WITH duplicate_rows(source_id, canonical_source_id) AS (
    VALUES
        ('sm27:rus:akron', 'Q65124755'),
        ('sm27:rus:orenburg', 'Q2095484'),
        ('sm27:rus:rodina', 'Q66210522')
)
UPDATE sm27_club_pool AS p
SET league_code = 'RUS-L1-ALIAS',
    league_name = 'Russian Premier League (catalog alias)',
    has_squad = false,
    squad_count = 0,
    updated_at = now()
FROM duplicate_rows AS d
WHERE p.source_id = d.source_id
  AND p.league_code = 'RUS-L1';

WITH duplicate_rows(source_id, canonical_source_id) AS (
    VALUES
        ('sm27:rus:akron', 'Q65124755'),
        ('sm27:rus:orenburg', 'Q2095484'),
        ('sm27:rus:rodina', 'Q66210522')
)
UPDATE world_club_catalog AS c
SET league_code = 'RUS-L1-ALIAS',
    league_name = 'Russian Premier League (catalog alias)',
    raw_data = COALESCE(c.raw_data, '{}'::jsonb) || jsonb_build_object(
        'catalog_status', 'alias',
        'superseded_by', d.canonical_source_id,
        'superseded_reason', 'Duplicate Transfermarkt identity represented by canonical Wikidata club'
    ),
    updated_at = now()
FROM duplicate_rows AS d
WHERE c.source_id = d.source_id
  AND c.league_code = 'RUS-L1';

-- Retain historical baseline rows, but make clear they are not current
-- registrations. The live importer can still match/reconcile these rows.
WITH duplicate_rows(source_id, canonical_source_id) AS (
    VALUES
        ('sm27:rus:akron', 'Q65124755'),
        ('sm27:rus:orenburg', 'Q2095484'),
        ('sm27:rus:rodina', 'Q66210522')
)
UPDATE world_player_catalog AS w
SET raw_data = COALESCE(w.raw_data, '{}'::jsonb) || jsonb_build_object(
        'rpl_roster_current', false,
        'rpl_roster_season', '2026/27',
        'rpl_roster_superseded_by', d.canonical_source_id
    ),
    updated_at = now()
FROM duplicate_rows AS d
WHERE w.club_source_id = d.source_id;

WITH duplicate_rows(source_id, canonical_source_id) AS (
    VALUES
        ('sm27:rus:akron', 'Q65124755'),
        ('sm27:rus:orenburg', 'Q2095484'),
        ('sm27:rus:rodina', 'Q66210522')
)
UPDATE sm27_player_baseline_catalog AS b
SET raw_data = COALESCE(b.raw_data, '{}'::jsonb) || jsonb_build_object(
        'rpl_roster_current', false,
        'rpl_roster_season', '2026/27',
        'rpl_roster_superseded_by', d.canonical_source_id
    )
FROM duplicate_rows AS d
WHERE b.club_source_id = d.source_id;
