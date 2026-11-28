-- Reconcile six additional players using identity-checked FC 27 Career Mode sources.
-- Preserve Transfermarkt where available; source conflicts and modelled attributes are marked in baseline_research.
WITH profile_data(source_id,baseline_age,baseline_position,baseline_overall,baseline_potential,baseline_weekly_wage,baseline_contract_end,manual_market_value,manual_market_value_source,manual_market_value_as_of,baseline_source_name,baseline_profile_source,baseline_source_url,baseline_model_version,career_mode_player_id,career_mode_positions,attributes,verified_dob,reconciliation_note,attributes_are_modelled) AS (VALUES
('Q113154245',26,'RW',74,77,20500,DATE '2030-06-30',4000000,'Transfermarkt · World Player Catalog snapshot 2026-11-19 (player valuation record dated 2026-06-22)',DATE '2026-06-22','FIFACM EA FC 27 Career Mode database · data update 2026-10-22; detailed sub-attributes cross-checked with FUTWIZ','FC 27 Career Mode database · FIFACM snapshot 2026-10-22','https://www.fifacm.com/27/player/263883','fifacm-fc27-career-2026-10-22-v1','263883',ARRAY['RW','LW','ST','RM']::text[],'{"PAC":78,"SHO":73,"PAS":69,"DRI":73,"DEF":36,"PHY":64,"CRS":68,"FIN":74,"HEA":68,"SP":70,"VOL":69,"DRB":73,"CRV":65,"FK":58,"LP":66,"BC":74,"ACC":88,"SPR":76,"AGI":78,"REA":73,"BAL":59,"SHP":76,"JMP":79,"STA":75,"STR":60,"LSH":72,"AGR":56,"INT":32,"POS":75,"VIS":75,"PEN":74,"COM":68,"AWR":29,"ST":33,"SLT":39,"DIV":12,"HAN":8,"KIC":5,"GKP":9,"REF":5}'::jsonb,DATE '2000-02-02','Exact CA Osasuna / DOB / player ID match. WPC nationality is Belgium while FIFACM displays Spain; preserved WPC nationality pending primary nationality reconciliation. OVR/POT and sub-attributes from FIFACM; six face stats cross-checked with FUTWIZ.',false),
('Q103838851',26,'CB',72,77,10500,DATE '2029-06-30',3100000,'EA SPORTS FC 27 Career Mode in-game value · FIFACM update 2026-11-12',DATE '2026-11-12','FIFACM EA FC 27 Career Mode database · data update 2026-11-12','FC 27 Career Mode database · FIFACM snapshot 2026-11-12','https://www.fifacm.com/27/player/241031','fifacm-fc27-career-2026-11-12-v1','241031',ARRAY['CB']::text[],'{"PAC":52,"SHO":37,"PAS":53,"DRI":60,"DEF":73,"PHY":76,"CRS":38,"FIN":31,"HEA":73,"SP":64,"VOL":26,"DRB":59,"CRV":36,"FK":33,"LP":60,"BC":62,"ACC":50,"SPR":54,"AGI":58,"REA":68,"BAL":48,"SHP":55,"JMP":78,"STA":68,"STR":81,"LSH":29,"AGR":74,"INT":67,"POS":43,"VIS":53,"PEN":49,"COM":70,"AWR":74,"ST":75,"SLT":73}'::jsonb,DATE '1999-09-05','Exact Deportivo Alavés / Argentina / DOB / shirt number 5 match. Source publishes outfield stats but not the five goalkeeper-only fields; those five remain from the previous SM27 goalkeeper estimate.',true),
('Q127868977',20,'GK',61,77,2000,DATE '2027-06-30',750000,'FIFA Index · FC 27 Career Mode player database (FUTWIZ independently lists a lower €275K value)',NULL::date,'FIFA Index · FC 27 Career Mode database','FC 27 Career Mode database · FIFA Index','https://fifaindex.com/players/277814-gregoire-swiderski/fc27','fifaindex-fc27-career-swiderski-2026-v1','277814',ARRAY['GK']::text[],'{"PAC":26,"SHO":15,"PAS":25,"DRI":29,"DEF":10,"PHY":35,"CRS":11,"FIN":8,"HEA":12,"SP":19,"VOL":6,"DRB":6,"CRV":14,"FK":12,"LP":18,"BC":13,"ACC":22,"SPR":30,"AGI":41,"REA":44,"BAL":37,"SHP":45,"JMP":45,"STA":19,"STR":52,"LSH":6,"AGR":24,"INT":12,"POS":61,"VIS":39,"PEN":14,"COM":33,"AWR":7,"ST":10,"SLT":11,"DIV":63,"HAN":61,"KIC":60,"GKP":62,"REF":63}'::jsonb,NULL::date,'Exact Deportivo Alavés / Canada / shirt number 31 match. FIFA Index value €750K conflicts with FUTWIZ €275K; FIFA Index value selected and conflict recorded. No DOB was present in World Player Catalog or the verified career profile. The extra legacy SPE key is retained from the SM27 goalkeeper estimate.',false),
('Q141175719',22,'CDM',66,76,6000,DATE '2031-06-30',1000000,'Transfermarkt · World Player Catalog snapshot 2026-11-19 (valuation dated 2026-10-05)',DATE '2026-10-05','FUTWIZ · FC 27 Career Mode database','FC 27 Career Mode data · FUTWIZ','https://www.futwiz.com/fc27/career-mode/player/gnangoro-bouare/35586','futwiz-fc27-career-bouare-2026-v1','35586',ARRAY['CDM','CM']::text[],'{"PAC":63,"SHO":51,"PAS":56,"DRI":63,"DEF":65,"PHY":66,"CRS":41,"FIN":46,"HEA":64,"SP":66,"VOL":30,"DRB":60,"CRV":42,"FK":36,"LP":60,"BC":67,"ACC":62,"SPR":63,"AGI":68,"REA":64,"BAL":59,"SHP":66,"JMP":69,"STA":66,"STR":66,"LSH":55,"AGR":65,"INT":67,"POS":55,"VIS":58,"PEN":42,"COM":57,"AWR":65,"ST":65,"SLT":62,"DIV":9,"HAN":9,"KIC":7,"GKP":9,"REF":7}'::jsonb,DATE '2004-06-13','Exact Rayo Vallecano / Spain / DOB match. Full six face stats and detailed attributes cross-checked with FUTWIZ; Transfermarkt value is retained instead of FUTWIZ''s game valuation.',false),
('name:4b0e79e0dac39ceefb52',19,'ST',68,81,5600,DATE '2030-06-30',3000000,'Transfermarkt · World Player Catalog snapshot 2026-11-19 (valuation dated 2026-10-05)',DATE '2026-10-05','Futship · FC 27 Career Mode database; FUTWIZ cross-check','FC 27 Career Mode data · Futship / FUTWIZ','https://www.futship.com/player/87457-yanis-kasonga-musuayi','futship-fc27-career-musuayi-2026-v1','87457',ARRAY['ST']::text[],'{"PAC":74,"SHO":67,"PAS":55,"DRI":63,"DEF":30,"PHY":72,"CRS":53,"FIN":68,"HEA":75,"SP":60,"VOL":66,"DRB":59,"CRV":47,"FK":42,"LP":51,"BC":68,"ACC":73,"SPR":74,"AGI":65,"REA":64,"BAL":54,"SHP":70,"JMP":89,"STA":63,"STR":82,"LSH":62,"AGR":55,"INT":28,"POS":67,"VIS":56,"PEN":59,"COM":72,"AWR":22,"ST":26,"SLT":21,"DIV":10,"HAN":12,"KIC":11,"GKP":10,"REF":7}'::jsonb,DATE '2007-06-26','Exact Levante UD / Belgium / full name match. DOB comes from Futship. WPC/Transfermarkt €3M value is kept; live Career Mode mirrors show differing game values (€2.9M FUTWIZ vs €4.1M Futship).',false),
('name:7bd4a18521dd951f15ea',18,'CDM',68,81,5000,DATE '2029-06-30',5100000,'FCScoutDB · FC 27 Career Mode database listing',NULL::date,'FCScoutDB · FC 27 Career Mode database (not affiliated with EA SPORTS)','FC 27 Career Mode community database · FCScoutDB','https://fcscoutdb.com/players?club=461&league=53&nat=45&pos=10%2C3','fcscoutdb-fc27-career-mayol-2026-v1','FCScoutDB:Valencia:Mayol',ARRAY['CDM','CM']::text[],'{"PAC":64,"SHO":56,"PAS":58,"DRI":63,"DEF":66,"PHY":69}'::jsonb,NULL::date,'Exact Valencia CF / Spain / age 18 / CDM-CM match. FCScoutDB supplies OVR/POT, six face stats, market value, wage and contract; the 34 detailed sub-attributes remain the validated SM27 regression estimates because this listing does not expose them. No DOB is published.',true)
)
UPDATE sm27_player_baseline_catalog b
SET date_of_birth=COALESCE(v.verified_dob,b.date_of_birth),
    baseline_age=v.baseline_age,
    baseline_position=v.baseline_position,
    baseline_overall=v.baseline_overall,
    baseline_potential=v.baseline_potential,
    baseline_market_value=v.manual_market_value,
    baseline_market_value_source=v.manual_market_value_source,
    baseline_market_value_as_of=COALESCE(v.manual_market_value_as_of,b.baseline_market_value_as_of),
    baseline_weekly_wage=v.baseline_weekly_wage,
    baseline_contract_end=v.baseline_contract_end,
    baseline_attributes=COALESCE(b.baseline_attributes,'{}'::jsonb) || v.attributes,
    baseline_profile_source=v.baseline_profile_source,
    baseline_source_name=v.baseline_source_name,
    baseline_source_url=v.baseline_source_url,
    baseline_research=COALESCE(b.baseline_research,'{}'::jsonb) || jsonb_build_object(
      'rating_source',v.baseline_profile_source,
      'potential_source',v.baseline_profile_source,
      'attributes_source',v.baseline_source_name,
      'attributes_snapshot_observed','2026-11-29',
      'attributes_are_modelled',v.attributes_are_modelled,
      'career_mode_dataset',v.baseline_source_name,
      'career_mode_player_id',v.career_mode_player_id,
      'career_mode_positions',to_jsonb(v.career_mode_positions),
      'career_mode_reconciliation_note',v.reconciliation_note,
      'market_value_source',v.manual_market_value_source,
      'wage_source',v.baseline_source_name,
      'contract_precision','Source provides contract year; stored as 30 June of that year',
      'age_reference_date','2026-07-01'
    ),
    baseline_wage_source=v.baseline_source_name,
    baseline_model_version=v.baseline_model_version,
    baseline_captured_at=COALESCE(b.baseline_captured_at,now())
FROM profile_data v
WHERE b.source_id=v.source_id
  AND b.baseline_model_version IN (
    'sm27-fc27-attribute-regression-2026-11-v1',
    'sm27-fc27-gk-regression-2026-11-v1'
  );

-- Yanis had no DOB in the World Player Catalog import; fill from the matched FC 27 profile.
UPDATE world_player_catalog
SET date_of_birth=DATE '2007-06-26'
WHERE source_id='name:4b0e79e0dac39ceefb52' AND date_of_birth IS NULL;
