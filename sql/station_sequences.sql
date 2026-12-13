-- Per-station key sequences (plan 1.2). Applied by `make load` after the fragments are loaded.
-- Each station draws new keys from residue class (key mod 3) = its offset
-- (north 0, central 1, south 2), starting above the generator's maximum key, with INCREMENT 3.
-- Values issued by different stations therefore never collide, and never collide with a
-- generator ID. The entry application calls nextval('<name>') explicitly: no column DEFAULT
-- is added, so the schema of Figure 5.1 is unchanged. OWNED BY only ties the sequence's
-- lifetime to the table (dropped with it on the next `make load`).
-- Variables (integers, substituted by `make load`): :holder_start :policy_start :claim_start

CREATE SEQUENCE policyholder_holder_id_seq AS integer
    INCREMENT BY 3 MINVALUE :holder_start START WITH :holder_start NO CYCLE
    OWNED BY policyholder.holder_id;

CREATE SEQUENCE policy_policy_id_seq AS integer
    INCREMENT BY 3 MINVALUE :policy_start START WITH :policy_start NO CYCLE
    OWNED BY policy.policy_id;

CREATE SEQUENCE claim_claim_id_seq AS integer
    INCREMENT BY 3 MINVALUE :claim_start START WITH :claim_start NO CYCLE
    OWNED BY claim.claim_id;
