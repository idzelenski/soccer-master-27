-- Correct Jorge Domínguez Lituba's primary position using club and Transfermarkt sources.
-- Keep his OVR/POT, value and detailed attributes explicitly classified as model estimates.
-- Safe to rerun: values are only reconciled when the verified position/source differs.

UPDATE sm27_player_baseline_catalog b
SET baseline_position = 'CB',
    baseline_profile_source = 'SM27 model estimate · identity and CB position verified; no exact EA FC 27 profile match',
    baseline_source_name = 'Atlético de Madrid / Transfermarkt / OpenFootballBase',
    baseline_source_url = 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961',
    baseline_research = COALESCE(b.baseline_research, '{}'::jsonb) || jsonb_build_object(
        'identity_verified', true,
        'verified_full_name', 'Jorge Domínguez Lituba',
        'verified_dob', '2009-12-21',
        'verified_dob_source', 'Atlético de Madrid official profile / Transfermarkt',
        'verified_dob_source_url', 'https://www.atleticodemadrid.com/jugadores/jorge-dominguez-2026-2027',
        'verified_position', 'CB',
        'verified_position_source', 'Atlético de Madrid squad page / Transfermarkt',
        'verified_position_source_url', 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961',
        'verified_height_cm', 192,
        'verified_preferred_foot', 'right',
        'rating_source', 'SM27 deterministic model estimate; no exact official EA FC 27 profile match',
        'potential_source', 'SM27 deterministic potential model estimate',
        'attributes_source', 'SM27 position-aware regression model; not an imported EA FC 27 player profile',
        'attributes_are_modelled', true,
        'market_value_source', 'SM27 estimate',
        'fc27_exact_match_found', false
    )
WHERE b.source_id = 'Q139892525'
  AND b.club_source_id = 'Q8701'
  AND (
      b.baseline_position IS DISTINCT FROM 'CB'
      OR b.baseline_source_url IS DISTINCT FROM 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961'
      OR b.baseline_profile_source IS DISTINCT FROM 'SM27 model estimate · identity and CB position verified; no exact EA FC 27 profile match'
  );

UPDATE world_player_catalog
SET raw_data = COALESCE(raw_data, '{}'::jsonb) || jsonb_build_object(
        'identity_verified', true,
        'verified_full_name', 'Jorge Domínguez Lituba',
        'verified_dob', '2009-12-21',
        'verified_dob_source_url', 'https://www.atleticodemadrid.com/jugadores/jorge-dominguez-2026-2027',
        'verified_position', 'CB',
        'verified_position_source_url', 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961',
        'verified_height_cm', 192,
        'verified_preferred_foot', 'right',
        'rating_is_official', false
    ),
    updated_at = now()
WHERE source_id = 'Q139892525'
  AND COALESCE(raw_data->>'verified_position','') IS DISTINCT FROM 'CB';

UPDATE players p
SET position = 'CB',
    profile_source = 'SM27 model estimate · identity and CB position verified; no exact EA FC 27 profile match',
    source_name = 'Atlético de Madrid / Transfermarkt / OpenFootballBase',
    source_url = 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961',
    data_verified_at = DATE '2026-11-29',
    original_data = COALESCE(p.original_data, '{}'::jsonb) || jsonb_build_object(
        'rating_source', 'SM27 estimate; no exact official EA FC 27 player match',
        'rating_is_official', false,
        'market_value_source', 'SM27 estimate',
        'research', jsonb_build_object(
            'identity_verified', true,
            'verified_full_name', 'Jorge Domínguez Lituba',
            'dob', '2009-12-21',
            'position', 'CB',
            'height_cm', 192,
            'preferred_foot', 'right',
            'sources', jsonb_build_array(
                'https://www.atleticodemadrid.com/jugadores/jorge-dominguez-2026-2027',
                'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961'
            ),
            'rating_is_official', false,
            'attributes_are_modelled', true
        ),
        'sm27_baseline',
        COALESCE(p.original_data->'sm27_baseline', '{}'::jsonb) || jsonb_build_object(
            'position', 'CB',
            'profile_source', 'SM27 model estimate · identity and CB position verified; no exact EA FC 27 profile match'
        )
    ),
    updated_at = now()
FROM clubs c
WHERE p.club_id = c.id
  AND p.game_state_id = '502b41a2-68f1-4a36-b766-41a00c947cca'
  AND c.game_state_id = p.game_state_id
  AND c.external_id = 'Q8701'
  AND p.external_id = 'Q139892525'
  AND (
      p.position IS DISTINCT FROM 'CB'
      OR p.source_url IS DISTINCT FROM 'https://www.transfermarkt.com/jorge-dominguez/profil/spieler/1460961'
      OR p.profile_source IS DISTINCT FROM 'SM27 model estimate · identity and CB position verified; no exact EA FC 27 profile match'
  );
