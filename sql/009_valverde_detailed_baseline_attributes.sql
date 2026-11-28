-- Complete the immutable Valverde baseline with the 34 detailed FC-style sub-attributes.
-- OVR/POT/market value are intentionally unchanged.
UPDATE sm27_player_baseline_catalog
SET baseline_attributes='{"BC":85,"FK":73,"LP":88,"SP":88,"ST":83,"ACC":87,"AGI":77,"AGR":82,"AWR":81,"BAL":72,"COM":84,"CRS":75,"CRV":74,"DEF":81,"DIV":6,"DRB":80,"DRI":81,"FIN":79,"GKP":15,"HAN":10,"HEA":65,"INT":84,"JMP":84,"KIC":6,"LSH":92,"PAC":90,"PAS":83,"PEN":59,"PHY":85,"POS":82,"REA":89,"REF":8,"SHO":84,"SHP":95,"SLT":84,"SPR":93,"STA":94,"STR":82,"VIS":85,"VOL":82}'::jsonb,
    baseline_research=COALESCE(baseline_research,'{}'::jsonb) || jsonb_build_object(
      'attributes_source','EA FC 27 detailed attribute dataset · LakshmiKanth11/EA_FC_ANALYSIS',
      'attributes_dataset_snapshot','2026-09-12',
      'attributes_count',40,
      'attributes_are_modelled',false,
      'attributes_reconciled_at','2026-11-29'
    ),
    baseline_model_version='sm27-valverde-ea-detailed-attributes-v2',
    baseline_captured_at=COALESCE(baseline_captured_at,now())
WHERE source_id='Q19509544'
  AND fc27_player_id=239053
  AND baseline_overall=87
  AND baseline_potential=90
  AND baseline_model_version='sm27-curated-valverde-baseline-v1'
  AND (SELECT COUNT(*) FROM jsonb_object_keys(baseline_attributes))=6;
