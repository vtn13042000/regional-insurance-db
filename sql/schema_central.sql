-- Centralised schema of Topic 5 (Figure 5.1): exactly ten tables, their primary keys and
-- foreign keys. Column names, types and order follow the figure and the generator's CSV
-- headers (`make load` compares every CSV header with these column lists before loading).
--
-- The reference database applies this file only. Each station applies it, then
-- station_constraints.sql. Nothing here is station-specific.

CREATE TABLE plan (
    plan_code   text,
    name        text,
    line        text,
    CONSTRAINT plan_pkey PRIMARY KEY (plan_code)
);

CREATE TABLE office (
    office_id   integer,
    name        text,
    region      text,
    CONSTRAINT office_pkey PRIMARY KEY (office_id)
);

CREATE TABLE policyholder (
    holder_id   integer,
    full_name   text,
    birth_year  smallint,
    home_region text,
    CONSTRAINT policyholder_pkey PRIMARY KEY (holder_id)
);

CREATE TABLE policy (
    policy_id   integer,
    holder_id   integer,
    plan_code   text,
    start_date  date,
    end_date    date,
    premium     numeric,
    CONSTRAINT policy_pkey PRIMARY KEY (policy_id),
    CONSTRAINT policy_holder_id_fkey FOREIGN KEY (holder_id) REFERENCES policyholder (holder_id),
    CONSTRAINT policy_plan_code_fkey FOREIGN KEY (plan_code) REFERENCES plan (plan_code)
);

CREATE TABLE claim (
    claim_id    integer,
    policy_id   integer,
    office_id   integer,
    claim_date  date,
    claim_type  text,
    amount      numeric,
    status      text,
    detail      jsonb,
    CONSTRAINT claim_pkey PRIMARY KEY (claim_id),
    CONSTRAINT claim_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES policy (policy_id),
    CONSTRAINT claim_office_id_fkey FOREIGN KEY (office_id) REFERENCES office (office_id)
);

CREATE TABLE claim_motor (
    claim_id     integer,
    plate        text,
    damage_level text,
    garage       text,
    CONSTRAINT claim_motor_pkey PRIMARY KEY (claim_id),
    CONSTRAINT claim_motor_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES claim (claim_id)
);

CREATE TABLE claim_motor_part (
    claim_id    integer,
    part        text,
    CONSTRAINT claim_motor_part_pkey PRIMARY KEY (claim_id, part),
    CONSTRAINT claim_motor_part_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES claim_motor (claim_id)
);

CREATE TABLE claim_health (
    claim_id       integer,
    hospital       text,
    days_inpatient smallint,
    CONSTRAINT claim_health_pkey PRIMARY KEY (claim_id),
    CONSTRAINT claim_health_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES claim (claim_id)
);

CREATE TABLE claim_health_item (
    claim_id    integer,
    code        text,
    cost        numeric,
    CONSTRAINT claim_health_item_pkey PRIMARY KEY (claim_id, code),
    CONSTRAINT claim_health_item_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES claim_health (claim_id)
);

CREATE TABLE claim_property (
    claim_id        integer,
    damaged_area_m2 numeric,
    cause           text,
    photos_count    smallint,
    CONSTRAINT claim_property_pkey PRIMARY KEY (claim_id),
    CONSTRAINT claim_property_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES claim (claim_id)
);
