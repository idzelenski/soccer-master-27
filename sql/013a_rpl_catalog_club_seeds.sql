-- Catalog parent rows required by curated RPL roster/value migrations 014 and 016.
-- The main catalog import runs after migrate(), so these stable source IDs must exist
-- before those migrations insert players. Later importer upserts canonical metadata.
-- Existing catalog/pool rows are preserved unchanged.

INSERT INTO public.world_club_catalog
    (source_id,name,league_code,league_name,country,continent,source_name,raw_data)
VALUES
    ('Q240444','Akhmat Grozny','RUS-L1','Russian Premier League','Russia','UEFA',
     'SM27 RPL bootstrap seed',
     '{"seed_reason":"parent row for curated Akhmat 2026/27 roster migration","source_identity":"Wikidata Q240444"}'::jsonb),
    ('sm27:rus:akron','Akron Tolyatti','RUS-L1','Russian Premier League','Russia','UEFA',
     'SM27 RPL bootstrap seed',
     '{"seed_reason":"parent row for curated Transfermarkt 2026/27 roster migration","transfermarkt_club":"Akron Tolyatti"}'::jsonb),
    ('sm27:rus:orenburg','FC Orenburg','RUS-L1','Russian Premier League','Russia','UEFA',
     'SM27 RPL bootstrap seed',
     '{"seed_reason":"parent row for curated Transfermarkt 2026/27 roster migration","transfermarkt_club":"FC Orenburg"}'::jsonb),
    ('sm27:rus:rodina','Rodina Moscow','RUS-L1','Russian Premier League','Russia','UEFA',
     'SM27 RPL bootstrap seed',
     '{"seed_reason":"parent row for curated Transfermarkt 2026/27 roster migration","transfermarkt_club":"Rodina Moscow"}'::jsonb)
ON CONFLICT (source_id) DO NOTHING;

INSERT INTO public.sm27_club_pool
    (source_id,club_name,country,country_iso,continent,league_name,league_code,
     league_level,division,city,has_squad,squad_count,source_release,source_snapshot,sort_rank)
VALUES
    ('Q240444','Akhmat Grozny','Russia','RU','UEFA','Russian Premier League','RUS-L1',
     1,1,'Grozny',false,0,'SM27 RPL 2026/27 bootstrap',DATE '2026-11-21',10001),
    ('sm27:rus:akron','Akron Tolyatti','Russia','RU','UEFA','Russian Premier League','RUS-L1',
     1,1,'Tolyatti',false,0,'SM27 RPL 2026/27 bootstrap',DATE '2026-11-21',10002),
    ('sm27:rus:orenburg','FC Orenburg','Russia','RU','UEFA','Russian Premier League','RUS-L1',
     1,1,'Orenburg',false,0,'SM27 RPL 2026/27 bootstrap',DATE '2026-11-21',10003),
    ('sm27:rus:rodina','Rodina Moscow','Russia','RU','UEFA','Russian Premier League','RUS-L1',
     1,1,'Moscow',false,0,'SM27 RPL 2026/27 bootstrap',DATE '2026-11-21',10004)
ON CONFLICT (source_id) DO NOTHING;
