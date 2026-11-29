-- Safe reconciliation of exact EA FC 27 identity matches in the four non-Russian leagues.
-- Source rows and career records are never deleted or renamed. Re-runnable.
BEGIN;

WITH matches(source_id,ea_player_id) AS (
    VALUES
        ('Q105955025',279806),
        ('Q129102512',74450),
        ('Q55357077',242003),
        ('Q19888442',228699),
        ('Q104521915',251537),
        ('Q101210609',259586),
        ('Q99527572',263496),
        ('Q105725355',261312),
        ('Q105067194',276813),
        ('Q66124949',252489),
        ('Q102215143',259043),
        ('Q123865135',279667),
        ('Q27281906',246185),
        ('Q20993931',221350),
        ('Q104833399',264280),
        ('Q133881359',82789),
        ('Q121946144',70726),
        ('Q713895',199434),
        ('Q22007007',231240),
        ('Q59728235',258500),
        ('Q130424922',79029),
        ('Q97209711',76746),
        ('Q111817123',268927),
        ('Q133202897',74337),
        ('Q136693320',81605),
        ('Q47465664',259114),
        ('Q115920013',270475),
        ('Q73149048',252383),
        ('Q135880981',80588),
        ('Q110543507',266339),
        ('Q20972384',233098),
        ('Q56253139',246826),
        ('Q131196266',79814),
        ('Q97386372',259921),
        ('Q130390369',85627),
        ('Q113463914',275418),
        ('Q105956253',264450),
        ('Q65262790',256738),
        ('Q109497193',72863),
        ('Q28561087',243401),
        ('Q135395349',79305),
        ('Q107745637',258687),
        ('Q134463020',78642),
        ('Q58756067',245238),
        ('Q124311910',80598),
        ('name:bc719d77ce15fb3b7c06',80521),
        ('Q134460087',77337),
        ('Q66685057',252470),
        ('Q113517508',254244),
        ('Q18127780',227890),
        ('Q109553241',76992),
        ('Q41547628',235955),
        ('Q794914',212213),
        ('Q136677136',82746),
        ('Q65956786',245278),
        ('Q135616267',80154),
        ('Q136500545',70125),
        ('Q114350307',271576),
        ('Q117061559',274219),
        ('Q14774514',215323),
        ('Q140288725',75811),
        ('Q116604758',271676),
        ('Q111805571',270863),
        ('Q130235116',74981),
        ('Q24450472',246562),
        ('Q62274353',254692),
        ('Q113626508',273100),
        ('Q16934893',221989),
        ('Q17612369',220620),
        ('Q30303400',235570),
        ('Q112963287',273564),
        ('Q64733000',251136),
        ('Q3191617',207790),
        ('Q25935566',235088),
        ('Q107139948',263477),
        ('Q110885436',70937),
        ('Q16730286',244709),
        ('Q6002866',214718),
        ('Q55819463',241821),
        ('Q48569991',244486),
        ('Q17180964',219950),
        ('Q108513776',269899),
        ('Q138003295',84016),
        ('Q26706999',241094),
        ('Q18217954',234171),
        ('Q137705440',83008),
        ('Q87137355',253714),
        ('Q53858110',251894),
        ('Q15620192',223710),
        ('Q130217611',74480),
        ('Q29578211',231526),
        ('Q64364360',266616),
        ('Q56043430',239892)
)
UPDATE world_player_catalog wp
SET fc27_player_id=m.ea_player_id,
    updated_at=now()
FROM matches m
WHERE wp.source_id=m.source_id
  AND wp.fc27_player_id IS NULL
  AND EXISTS (
      SELECT 1
      FROM world_club_catalog wc
      WHERE wc.source_id=wp.club_source_id
        AND wc.league_code IN ('BEL-PL','NLD-ED','PRT-PL','TUR-SL')
  )
  AND EXISTS (
      SELECT 1 FROM fc27_player_catalog fc
      WHERE fc.ea_player_id=m.ea_player_id
  );

-- Refresh only captured model-only baselines that now have an exact EA source link.
WITH source_rows AS (
    SELECT b.source_id,
           fc.position,
           fc.overall,
           COALESCE(fc.attributes,'{}'::jsonb) AS attributes,
           fc.alternate_positions,
           GREATEST(COALESCE(b.baseline_potential,fc.overall),fc.overall)::numeric AS potential,
           COALESCE(b.baseline_age,24)::integer AS age,
           LEAST(100,GREATEST(10,COALESCE(cp.team_strength,50)))::numeric AS reputation,
           (COALESCE(fc.attributes,'{}'::jsonb) ?| ARRAY['DIV','HAN','REF','POS']) AS keeper,
           fc.ea_player_id,
           fc.source_url
    FROM sm27_player_baseline_catalog b
    JOIN world_player_catalog wp ON wp.source_id=b.source_id
    JOIN world_club_catalog wc ON wc.source_id=wp.club_source_id
    JOIN sm27_club_pool cp ON cp.source_id=wp.club_source_id
    JOIN fc27_player_catalog fc ON fc.ea_player_id=wp.fc27_player_id
    WHERE wc.league_code IN ('BEL-PL','NLD-ED','PRT-PL','TUR-SL')
      AND b.baseline_captured_at IS NOT NULL
      AND b.baseline_profile_source='SM27 model estimate · no EA FC 27 player match'
),
trait_rows AS (
    SELECT s.*,
           COALESCE((
               SELECT AVG((s.attributes->>k)::numeric)
               FROM unnest(
                   CASE WHEN s.keeper
                     THEN ARRAY['DIV','HAN','REF','POS','KIC','SPE']
                     ELSE ARRAY['PAC','SHO','PAS','DRI','DEF','PHY']
                   END
               ) AS k
               WHERE NULLIF(s.attributes->>k,'') IS NOT NULL
           ),s.overall::numeric) AS trait_average
    FROM source_rows s
),
factors AS (
    SELECT t.*,
       CASE
         WHEN age<=19 THEN 1.58 WHEN age<=21 THEN 1.45 WHEN age<=23 THEN 1.28
         WHEN age<=25 THEN 1.12 WHEN age<=29 THEN 1.0 WHEN age=30 THEN 0.88
         WHEN age=31 THEN 0.76 WHEN age=32 THEN 0.64 WHEN age=33 THEN 0.52
         WHEN age<=35 THEN 0.40 ELSE 0.28
       END::numeric AS value_age_factor,
       CASE
         WHEN age<=22 THEN 0.55 WHEN age<=25 THEN 0.75 WHEN age<=29 THEN 1.0
         WHEN age<=34 THEN 1.20 WHEN age<=37 THEN 1.45 WHEN age<=40 THEN 0.90
         ELSE 0.25
       END::numeric AS wage_age_factor
    FROM trait_rows t
),
calculated AS (
    SELECT f.*,
       LEAST(200000000::numeric,GREATEST(10000::numeric,
         ROUND((
           25000*EXP((overall-45)*0.16)*0.86*value_age_factor*
           LEAST(1.16,GREATEST(0.82,0.78+trait_average/280))*
           (1+GREATEST(0,potential-overall)*CASE WHEN age>=27 THEN 0.018 ELSE 0.026 END)
         )/10000)*10000
       ))::bigint AS estimated_market_value,
       LEAST(1500000::numeric,GREATEST(250::numeric,
         ROUND(600*EXP((overall-60)*0.21)*wage_age_factor*(0.70+reputation*0.0175)/100)*100
       ))::bigint AS estimated_weekly_wage
    FROM factors f
)
UPDATE sm27_player_baseline_catalog b
SET fc27_player_id=c.ea_player_id,
    fc27_position=c.position,
    fc27_overall=c.overall,
    fc27_potential=NULL,
    fc27_attributes=c.attributes,
    baseline_position=c.position,
    baseline_overall=c.overall,
    baseline_potential=c.potential::smallint,
    baseline_market_value=c.estimated_market_value,
    baseline_market_value_as_of=NULL,
    baseline_market_value_source='SM27 estimate',
    baseline_weekly_wage=c.estimated_weekly_wage,
    baseline_attributes=c.attributes,
    baseline_profile_source='EA SPORTS FC 27 official ratings database',
    baseline_source_name='EA FC 27',
    baseline_source_url=c.source_url,
    baseline_research=COALESCE(b.baseline_research,'{}'::jsonb) || jsonb_build_object(
        'rating_source','EA SPORTS FC 27 official OVR and attributes',
        'potential_source','SM27 deterministic potential estimate',
        'market_value_source','SM27 estimated market value',
        'wage_source','SM27 career wage model',
        'fc27_alternate_positions',to_jsonb(c.alternate_positions)
    ),
    baseline_wage_source='SM27 career wage model',
    baseline_model_version='sm27-full-catalog-baseline-v1'
FROM calculated c
WHERE b.source_id=c.source_id
  AND b.baseline_profile_source='SM27 model estimate · no EA FC 27 player match';

-- Three source rows are historical duplicate club affiliations, not current roster links.
-- Keep their catalog records but remove the reused EA association and restore labelled estimates.
UPDATE world_player_catalog
SET fc27_player_id=NULL,
    raw_data=COALESCE(raw_data,'{}'::jsonb) || jsonb_build_object(
        'fc27_match_rejected',true,
        'fc27_match_rejection_reason','Duplicate same-name source record at a different club; EA record is linked to the other current-club row'
    ),
    updated_at=now()
WHERE (source_id='name:be40a0942fcdb95d8c1d' AND club_source_id='Q618620' AND fc27_player_id=80122)
   OR (source_id='name:1cec4ad827726dbd1242' AND club_source_id='Q740637' AND fc27_player_id=70971)
   OR (source_id='Q104840449' AND club_source_id='Q622432' AND fc27_player_id=271576);

UPDATE sm27_player_baseline_catalog
SET fc27_player_id=NULL,fc27_position=NULL,fc27_overall=NULL,fc27_potential=NULL,
    fc27_attributes='{}'::jsonb,
    baseline_position=fix.position,baseline_overall=fix.overall,baseline_potential=fix.potential,
    baseline_market_value=fix.market_value,baseline_market_value_as_of=NULL,
    baseline_market_value_source='SM27 estimate',
    baseline_weekly_wage=fix.weekly_wage,baseline_attributes=fix.attributes,
    baseline_profile_source='SM27 model estimate · no EA FC 27 player match',
    baseline_source_name='OpenFootballBase',baseline_source_url=NULL,
    baseline_research=jsonb_build_object(
        'rating_source','SM27 deterministic model estimate',
        'potential_source','SM27 deterministic potential model',
        'market_value_source','SM27 estimate'
    ),
    baseline_wage_source='SM27 career wage model',
    baseline_model_version='sm27-full-catalog-baseline-v1'
FROM (VALUES
    ('name:be40a0942fcdb95d8c1d','CB',66,70,780000,3000,'{"PAC":65,"SHO":59,"PAS":66,"DRI":62,"DEF":73,"PHY":70}'::jsonb),
    ('name:1cec4ad827726dbd1242','CF',64,66,530000,2000,'{"PAC":67,"SHO":70,"PAS":61,"DRI":69,"DEF":52,"PHY":65}'::jsonb),
    ('Q104840449','CB',63,65,400000,2100,'{"PAC":62,"SHO":56,"PAS":63,"DRI":59,"DEF":70,"PHY":67}'::jsonb)
) AS fix(source_id,position,overall,potential,market_value,weekly_wage,attributes)
WHERE sm27_player_baseline_catalog.source_id=fix.source_id;

COMMIT;
