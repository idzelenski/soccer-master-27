-- Reconcile two more confirmed La Liga FC 27 Career Mode players.
-- Full source fields replace only matching sub-attributes; unreported keeper values for Morante remain model estimates.
UPDATE sm27_player_baseline_catalog
SET baseline_age=21,
    baseline_position='ST',
    baseline_overall=60,
    baseline_potential=74,
    baseline_market_value=600000,
    baseline_market_value_source='EA SPORTS FC 27 Career Mode in-game value · FIFACM Athletic Club snapshot 2026-11-23',
    baseline_market_value_as_of=DATE '2026-11-23',
    baseline_weekly_wage=4600,
    baseline_contract_end=DATE '2028-06-30',
    baseline_profile_source='EA SPORTS FC 27 Career Mode data · FIFACM Athletic Club squad snapshot 2026-11-23',
    baseline_source_name='FIFACM · EA FC 27 team squad snapshot 2026-11-23',
    baseline_source_url='https://www.fifacm.com/updates?order=asc&page=1&sort=overallrating&teams=448&vid=440',
    baseline_research=COALESCE(baseline_research,'{}'::jsonb) || jsonb_build_object(
      'rating_source','FIFACM · EA FC 27 Career Mode team listing',
      'potential_source','FIFACM · EA FC 27 Career Mode team listing',
      'attributes_source','SM27 position-aware ridge regression from verified EA FC 27 detailed profiles',
      'attributes_are_modelled',true,
      'career_mode_reconciliation_note','Exact Athletic Club / Spain / Asier Hierro identity. FIFACM lists age 20 in the 23 Nov squad snapshot; WPC DOB 2005-05-06 gives career-start age 21 on 2026-07-01. Kept DOB-derived age 21 and documented the one-year snapshot difference.',
      'attributes_snapshot_observed','2026-11-23',
      'career_mode_player_id','FIFACM:Asier-Hierro',
      'market_value_source','EA SPORTS FC 27 Career Mode in-game value',
      'wage_source','FIFACM · EA FC 27 squad snapshot 2026-11-23',
      'contract_precision','Source provides contract year; stored as 30 June 2028',
      'age_reference_date','2026-07-01'
    ),
    baseline_wage_source='FIFACM · EA FC 27 squad snapshot 2026-11-23',
    baseline_model_version='fifacm-fc27-career-hierro-2026-11-23-v1',
    baseline_captured_at=COALESCE(baseline_captured_at,now())
WHERE source_id='Q123738735'
  AND baseline_model_version='sm27-fc27-attribute-regression-2026-11-v1'
  AND baseline_overall=73 AND baseline_potential=75;

UPDATE sm27_player_baseline_catalog
SET baseline_position='LW',
    baseline_overall=66,
    baseline_potential=83,
    baseline_market_value=2200000,
    baseline_market_value_source='EA SPORTS FC 27 Career Mode in-game value · FIFACM data update 2026-11-12',
    baseline_market_value_as_of=DATE '2026-11-12',
    baseline_weekly_wage=6400,
    baseline_contract_end=DATE '2030-06-30',
    baseline_attributes=COALESCE(baseline_attributes,'{}'::jsonb) || '{"PAC":78,"SHO":62,"PAS":61,"DRI":67,"DEF":25,"PHY":48,"CRS":60,"FIN":63,"HEA":35,"SP":63,"VOL":50,"DRB":68,"CRV":58,"FK":48,"LP":56,"BC":66,"ACC":82,"SPR":74,"AGI":73,"REA":63,"BAL":61,"SHP":63,"JMP":48,"STA":56,"STR":41,"LSH":65,"AGR":53,"INT":26,"POS":63,"VIS":65,"PEN":50,"COM":59,"AWR":24,"ST":23,"SLT":20,"DIV":9,"HAN":9,"KIC":10,"GKP":9,"REF":9}'::jsonb,
    baseline_profile_source='EA SPORTS FC 27 Career Mode data · FIFACM player profile snapshot 2026-11-12',
    baseline_source_name='FIFACM · EA SPORTS FC 27 Career Mode · update 2026-11-12',
    baseline_source_url='https://www.fifacm.com/player/79482/morante',
    baseline_research=COALESCE(baseline_research,'{}'::jsonb) || jsonb_build_object(
      'rating_source','FIFACM · EA SPORTS FC 27 Career Mode',
      'potential_source','FIFACM · EA SPORTS FC 27 Career Mode',
      'attributes_source','FIFACM · EA SPORTS FC 27 Career Mode',
      'attributes_are_modelled',true,
      'attributes_snapshot_observed','2026-11-12',
      'attributes_count',40,
      'career_mode_player_id','79482',
      'career_mode_positions',to_jsonb(ARRAY['LW','RW','LM','RM']::text[]),
      'career_mode_reconciliation_note','Exact José Antonio Morante Antúnez / Real Betis / Spain identity. 35 detailed source stats recorded; five goalkeeper-only fields retained from previous SM27 regression estimates because FIFACM does not publish them. Position set to source primary position LW.',
      'market_value_source','EA SPORTS FC 27 Career Mode in-game value',
      'wage_source','FIFACM · EA FC 27 Career Mode',
      'contract_precision','Source says contract through 2030; stored as 30 June 2030',
      'age_reference_date','2026-07-01'
    ),
    baseline_wage_source='FIFACM · EA SPORTS FC 27 Career Mode',
    baseline_model_version='fifacm-fc27-career-morante-2026-11-12-v1',
    baseline_captured_at=COALESCE(baseline_captured_at,now())
WHERE source_id='Q138993965'
  AND baseline_model_version='sm27-fc27-attribute-regression-2026-11-v1'
  AND baseline_overall=71 AND baseline_potential=80;
