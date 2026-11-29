-- Reconcile Transfermarkt metadata for the seven hand-curated RPL clubs.
-- Actual player membership is derived from world_player_catalog; this does not
-- invent squads or modify live career saves.
UPDATE world_club_catalog AS w
SET raw_data = COALESCE(w.raw_data,'{}'::jsonb) || jsonb_build_object(
        'transfermarkt_id',v.transfermarkt_id,
        'transfermarkt_url',v.transfermarkt_url,
        'transfermarkt_season','2026/27'
    ),
    updated_at = now()
FROM (VALUES
    ('sm27:rus:akron','71985','https://www.transfermarkt.com/akron-togliatti/kader/verein/71985/saison_id/2026'),
    ('sm27:rus:baltika','2741','https://www.transfermarkt.com/baltika-kaliningrad/kader/verein/2741/saison_id/2026'),
    ('sm27:rus:dynamo-makhachkala','75231','https://www.transfermarkt.com/dinamo-makhachkala/kader/verein/75231/saison_id/2026'),
    ('sm27:rus:fakel','1124','https://www.transfermarkt.com/fakel-voronez/kader/verein/1124/saison_id/2026'),
    ('sm27:rus:orenburg','14589','https://www.transfermarkt.com/fk-orenburg/kader/verein/14589/saison_id/2026'),
    ('Q274778','2696','https://www.transfermarkt.com/krylya-sovetov-samara/kader/verein/2696/saison_id/2026'),
    ('sm27:rus:rodina','59024','https://www.transfermarkt.com/rodina-moskau/kader/verein/59024/saison_id/2026')
) AS v(source_id,transfermarkt_id,transfermarkt_url)
WHERE w.source_id=v.source_id
  AND (
      w.raw_data->>'transfermarkt_id' IS DISTINCT FROM v.transfermarkt_id
      OR w.raw_data->>'transfermarkt_url' IS DISTINCT FROM v.transfermarkt_url
      OR w.raw_data->>'transfermarkt_season' IS DISTINCT FROM '2026/27'
  );

-- Counts must reflect catalog rows, not source-reported booleans. This corrects
-- Akhmat's existing 23-player squad without touching any saved career.
WITH squad_counts AS (
    SELECT c.source_id,count(w.source_id)::int AS squad_count
    FROM sm27_club_pool c
    LEFT JOIN world_player_catalog w ON w.club_source_id=c.source_id
    WHERE c.league_code='RUS-L1'
    GROUP BY c.source_id
)
UPDATE sm27_club_pool p
SET has_squad=(s.squad_count>0),
    squad_count=s.squad_count,
    updated_at=now()
FROM squad_counts s
WHERE p.source_id=s.source_id
  AND (p.has_squad IS DISTINCT FROM (s.squad_count>0)
       OR p.squad_count IS DISTINCT FROM s.squad_count);
