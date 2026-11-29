-- Conservative RPL-only cap for model-derived ratings.
-- Exact EA FC 27 profiles and separately researched profiles are deliberately untouched.
WITH current_model_profiles AS (
    SELECT b.source_id,
           greatest(0, b.baseline_overall - 80)::int AS rating_delta
    FROM sm27_player_baseline_catalog b
    JOIN sm27_club_pool c ON c.source_id=b.club_source_id
    WHERE c.league_code='RUS-L1'
      AND coalesce((b.raw_data->>'rpl_roster_current')::boolean,false)
      AND b.fc27_player_id IS NULL
      AND b.baseline_profile_source ILIKE '%model estimate%'
),
adjusted_attributes AS (
    SELECT b.source_id,
           jsonb_object_agg(
               e.key,
               to_jsonb(greatest(20, e.value::integer-m.rating_delta))
           ) AS attributes
    FROM sm27_player_baseline_catalog b
    JOIN current_model_profiles m ON m.source_id=b.source_id
    CROSS JOIN LATERAL jsonb_each_text(coalesce(b.baseline_attributes,'{}'::jsonb)) e
    WHERE m.rating_delta>0
    GROUP BY b.source_id
)
UPDATE sm27_player_baseline_catalog b
SET baseline_overall=least(b.baseline_overall,80),
    baseline_potential=least(90,greatest(least(b.baseline_overall,80),coalesce(b.baseline_potential,80))),
    baseline_attributes=CASE WHEN m.rating_delta>0
                             THEN coalesce(a.attributes,b.baseline_attributes)
                             ELSE b.baseline_attributes END,
    baseline_profile_source='SM27 model estimate — RPL-calibrated ceiling 80 (not EA FC 27)',
    baseline_research=coalesce(b.baseline_research,'{}'::jsonb)
        || jsonb_build_object(
            'rpl_model_rating_ceiling',80,
            'rpl_model_potential_ceiling',90,
            'rating_type','SM27 model estimate'
        ),
    baseline_model_version='sm27-rpl-transfermarkt-calibrated-v2',
    baseline_captured_at=now()
FROM current_model_profiles m
LEFT JOIN adjusted_attributes a ON a.source_id=m.source_id
WHERE b.source_id=m.source_id
  AND (
      b.baseline_model_version IS DISTINCT FROM 'sm27-rpl-transfermarkt-calibrated-v2'
      OR b.baseline_overall>80
      OR b.baseline_potential>90
      OR b.baseline_potential<b.baseline_overall
  );

WITH club_strength AS (
    SELECT b.club_source_id,round(avg(b.baseline_overall))::int AS avg_overall
    FROM sm27_player_baseline_catalog b
    WHERE coalesce((b.raw_data->>'rpl_roster_current')::boolean,false)
    GROUP BY b.club_source_id
)
UPDATE sm27_club_pool p
SET team_strength=s.avg_overall,
    fifa_stars=greatest(0.5,least(5.0,round(((s.avg_overall-40)/5.0)::numeric)/2.0)),
    rating_basis='Transfermarkt 2026/27 + EA FC 27 / researched / calibrated SM27 model',
    updated_at=now()
FROM club_strength s
WHERE p.source_id=s.club_source_id
  AND p.league_code='RUS-L1';
