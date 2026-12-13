-- Fragment constraints of one station (plan 1.1, 1.4). Applied after schema_central.sql and
-- BEFORE the fragment rows are loaded, so every loaded row is validated by them.
-- The station name is the psql variable :'station' (north | central | south);
-- `make load` substitutes it, or by hand:  psql -v station=north -f station_constraints.sql
--
-- Only CHECK constraints are added: no table or column is added, removed or renamed.

-- Primary horizontal fragment: a station accepts only holders of its own region.
ALTER TABLE policyholder ADD CONSTRAINT policyholder_region_ck
    CHECK (home_region IS NOT NULL AND home_region = :'station');

-- Derived fragments. The chain FKs are real local FKs (schema_central.sql); a NULL FK value
-- would satisfy the FK while belonging to no fragment, so it is forbidden here.
ALTER TABLE policy ADD CONSTRAINT policy_holder_nn_ck CHECK (holder_id IS NOT NULL);
ALTER TABLE claim  ADD CONSTRAINT claim_policy_nn_ck  CHECK (policy_id IS NOT NULL);

-- Shape of claim.detail, selected by claim_type (Figure 5.2). COALESCE(..., false) makes a
-- missing key (NULL from ->) or an unknown claim_type fail instead of passing as SQL NULL.
-- Array members are checked with jsonb_path_exists, which is immutable and so allowed here:
-- each path selects the members that are NOT well formed, and the CHECK requires none.
-- strict mode is used where lax mode would unwrap a nested array (["a"] would pass as "a");
-- its 4th argument (silent) turns a structural error into NULL, which COALESCE rejects.
-- Key presence inside items[] uses lax mode, where a missing key is an empty result
-- (in strict mode it is an error, and exists() would be unknown instead of false).
ALTER TABLE claim ADD CONSTRAINT claim_detail_ck CHECK (COALESCE(
    CASE claim_type
    WHEN 'motor' THEN
            jsonb_typeof(detail) = 'object'
        AND jsonb_typeof(detail -> 'plate') = 'string'
        AND jsonb_typeof(detail -> 'damage_level') = 'string'
        AND detail ->> 'damage_level' IN ('light', 'medium', 'heavy')
        AND jsonb_typeof(detail -> 'garage') = 'string'
        AND jsonb_typeof(detail -> 'parts') = 'array'
        AND NOT jsonb_path_exists(detail, 'strict $.parts[*] ? (@.type() != "string")', '{}', true)
    WHEN 'health' THEN
            jsonb_typeof(detail) = 'object'
        AND jsonb_typeof(detail -> 'hospital') = 'string'
        AND jsonb_typeof(detail -> 'days_inpatient') = 'number'
        AND jsonb_typeof(detail -> 'items') = 'array'
        AND NOT jsonb_path_exists(detail, 'strict $.items[*] ? (@.type() != "object")', '{}', true)
        AND NOT jsonb_path_exists(detail,
              'lax $.items[*] ? (!(exists(@.code)) || !(exists(@.cost))
                                 || @.code.type() != "string" || @.cost.type() != "number")')
    WHEN 'property' THEN
            jsonb_typeof(detail) = 'object'
        AND jsonb_typeof(detail -> 'damaged_area_m2') = 'number'
        AND jsonb_typeof(detail -> 'photos_count') = 'number'
        AND jsonb_typeof(detail -> 'cause') = 'string'
    END, false));
