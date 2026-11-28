-- Correct the Izei Hernández identity/position/value record and quarantine stale
-- Levante historical roster rows. This migration is safe to run on every startup.

-- Izei Hernández Cañas: Transfermarkt, LaLiga, Opta and FotMob agree on DOB.
-- Transfermarkt and La Preferente identify his primary role as left winger.
-- No exact EA FC 27 rating profile was found; keep OVR/POT and detailed attributes
-- explicitly classified as SM27 estimates.
UPDATE sm27_player_baseline_catalog b
SET date_of_birth = DATE '2007-02-02',
    baseline_age = 19,
    baseline_position = 'LW',
    baseline_market_value = 200000,
    baseline_market_value_as_of = DATE '2026-06-08',
    baseline_market_value_source = 'Transfermarkt · 2026-06-08',
    baseline_profile_source = 'SM27 model estimate · no exact EA FC 27 player match; identity, DOB and position researched',
    baseline_source_name = 'Transfermarkt / LaLiga / Opta / OpenFootballBase',
    baseline_source_url = 'https://www.transfermarkt.com/izei-hernandez/profil/spieler/1427912',
    baseline_research = COALESCE(b.baseline_research, '{}'::jsonb) || jsonb_build_object(
        'identity_verified', true,
        'verified_full_name', 'Izei Hernández Cañas',
        'verified_dob', '2007-02-02',
        'verified_dob_source', 'LaLiga / Transfermarkt / Opta Analyst',
        'verified_dob_source_url', 'https://www.laliga.com/jugador/izei-hernandez',
        'verified_position', 'LW',
        'verified_position_source', 'Transfermarkt / La Preferente / FotMob',
        'verified_position_source_url', 'https://www.transfermarkt.com/izei-hernandez/profil/spieler/1427912',
        'verified_market_value_eur', 200000,
        'verified_market_value_as_of', '2026-06-08',
        'market_value_source', 'Transfermarkt',
        'rating_source', 'SM27 model estimate; no exact official EA FC 27 profile match',
        'potential_source', 'SM27 deterministic potential model estimate',
        'attributes_source', 'SM27 FC27 attribute regression model',
        'attributes_are_modelled', true,
        'fc27_exact_match_found', false
    )
WHERE b.source_id = 'name:92cd6f251d86f50c2d48'
  AND b.club_source_id = 'Q223620'
  AND (
      b.date_of_birth IS DISTINCT FROM DATE '2007-02-02'
      OR b.baseline_age IS DISTINCT FROM 19
      OR b.baseline_position IS DISTINCT FROM 'LW'
      OR b.baseline_market_value IS DISTINCT FROM 200000
      OR b.baseline_market_value_source IS DISTINCT FROM 'Transfermarkt · 2026-06-08'
  );

UPDATE world_player_catalog
SET date_of_birth = DATE '2007-02-02',
    raw_data = COALESCE(raw_data, '{}'::jsonb) || jsonb_build_object(
        'identity_verified', true,
        'verified_dob_source', 'LaLiga / Transfermarkt / Opta Analyst',
        'verified_dob_source_url', 'https://www.laliga.com/jugador/izei-hernandez',
        'verified_position', 'LW',
        'verified_position_source', 'Transfermarkt / La Preferente / FotMob',
        'verified_position_source_url', 'https://www.transfermarkt.com/izei-hernandez/profil/spieler/1427912',
        'verified_market_value_eur', 200000,
        'verified_market_value_as_of', '2026-06-08',
        'rating_is_official', false
    ),
    updated_at = now()
WHERE source_id = 'name:92cd6f251d86f50c2d48'
  AND date_of_birth IS DISTINCT FROM DATE '2007-02-02';

UPDATE players p
SET birth_date = DATE '2007-02-02',
    age = 19,
    position = 'LW',
    secondary_positions = ARRAY['LM','ST']::text[],
    market_value = 200000,
    market_value_source = 'Transfermarkt',
    profile_source = 'SM27 model estimate · no exact EA FC 27 player match; identity, DOB and position researched',
    source_name = 'Transfermarkt / LaLiga / Opta / OpenFootballBase',
    source_url = 'https://www.transfermarkt.com/izei-hernandez/profil/spieler/1427912',
    data_verified_at = DATE '2026-11-29',
    original_data = COALESCE(p.original_data, '{}'::jsonb) || jsonb_build_object(
        'market_value_source', 'Transfermarkt',
        'market_value_as_of', '2026-06-08',
        'market_value_model', NULL,
        'rating_source', 'SM27 model estimate; no exact official EA FC 27 profile match',
        'rating_is_official', false,
        'research', jsonb_build_object(
            'identity_verified', true,
            'verified_full_name', 'Izei Hernández Cañas',
            'dob', '2007-02-02',
            'position', 'LW',
            'market_value_eur', 200000,
            'market_value_as_of', '2026-06-08',
            'sources', jsonb_build_array(
                'https://www.laliga.com/jugador/izei-hernandez',
                'https://www.transfermarkt.com/izei-hernandez/profil/spieler/1427912',
                'https://theanalyst.com/players/6961/izei-hernandez'
            ),
            'rating_is_official', false,
            'attributes_are_modelled', true
        ),
        'sm27_baseline',
        COALESCE(p.original_data->'sm27_baseline', '{}'::jsonb) || jsonb_build_object(
            'age', 19,
            'position', 'LW',
            'market_value', 200000,
            'market_value_source', 'Transfermarkt',
            'market_value_as_of', '2026-06-08',
            'profile_source', 'SM27 model estimate · no exact EA FC 27 player match; identity, DOB and position researched'
        )
    ),
    updated_at = now()
FROM clubs c
WHERE p.club_id = c.id
  AND p.game_state_id = '502b41a2-68f1-4a36-b766-41a00c947cca'
  AND c.game_state_id = p.game_state_id
  AND c.external_id = 'Q223620'
  AND p.external_id = 'name:92cd6f251d86f50c2d48'
  AND (
      p.birth_date IS DISTINCT FROM DATE '2007-02-02'
      OR p.age IS DISTINCT FROM 19
      OR p.position IS DISTINCT FROM 'LW'
      OR p.market_value IS DISTINCT FROM 200000
      OR p.market_value_source IS DISTINCT FROM 'Transfermarkt'
  );

-- Keep these catalog rows for traceability, but make the source problem explicit.
UPDATE sm27_player_baseline_catalog
SET baseline_research = COALESCE(baseline_research, '{}'::jsonb) || jsonb_build_object(
    'playable_roster_excluded', true,
    'roster_exclusion_reason', 'Historical Levante squad rows present in OpenFootballBase revision 176236998; not in the official 2026/27 Levante squad list',
    'official_current_squad_source', 'https://www.levanteud.com/en/news/list-of-squad-numbers-for-levante-uds-roster-for-the-current-season',
    'source_revision', 176236998
)
WHERE club_source_id = 'Q8823'
  AND source_id = ANY(ARRAY[
      'name:20a1c5feb5aa9a4e93b6',
      'name:677226a2e8345dc2a2c3',
      'name:59b0fa1cca95a873afc8',
      'Q351473',
      'name:cd040aa0174bd16f2341',
      'name:a07fa4e5747e2105b168',
      'name:86cd9b0d08e97e9468b6',
      'name:7474e1b65a2ebb10e5c5',
      'name:e675c02869e1ecff4392',
      'Q7358599',
      'name:49c83ce8b9c6ddd4eb97',
      'Q16232362',
      'Q2531122',
      'name:974b50e71a1251377260'
  ]::text[]);

-- These records have no completed-match events, player stats, disciplinary rows,
-- offers or tactical references. Delete only their instances from the one
-- verified active save; preserve all global catalog data and all fixtures.
DELETE FROM players p
USING clubs c
WHERE p.club_id = c.id
  AND p.game_state_id = '502b41a2-68f1-4a36-b766-41a00c947cca'
  AND c.game_state_id = p.game_state_id
  AND c.external_id = 'Q8823'
  AND p.external_id = ANY(ARRAY[
      'name:20a1c5feb5aa9a4e93b6',
      'name:677226a2e8345dc2a2c3',
      'name:59b0fa1cca95a873afc8',
      'Q351473',
      'name:cd040aa0174bd16f2341',
      'name:a07fa4e5747e2105b168',
      'name:86cd9b0d08e97e9468b6',
      'name:7474e1b65a2ebb10e5c5',
      'name:e675c02869e1ecff4392',
      'Q7358599',
      'name:49c83ce8b9c6ddd4eb97',
      'Q16232362',
      'Q2531122',
      'name:974b50e71a1251377260'
  ]::text[])
  AND NOT EXISTS (
      SELECT 1 FROM match_events e
      WHERE e.player_id = p.id OR e.related_player_id = p.id OR e.assist_player_id = p.id
  )
  AND NOT EXISTS (SELECT 1 FROM fixture_player_stats s WHERE s.player_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM match_player_stats s WHERE s.player_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM player_competition_discipline d WHERE d.player_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM transfer_offers o WHERE o.player_id = p.id)
  AND NOT EXISTS (
      SELECT 1 FROM tactics t
      WHERE t.captain_id = p.id OR t.corner_taker_id = p.id
         OR t.free_kick_taker_id = p.id OR t.penalty_taker_id = p.id
  );
