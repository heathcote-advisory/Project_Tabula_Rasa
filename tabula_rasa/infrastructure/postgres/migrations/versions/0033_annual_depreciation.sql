ALTER TABLE fixed_assets ALTER COLUMN useful_life_quarters DROP NOT NULL,
    ADD COLUMN useful_life_years numeric(9,6),
    ADD COLUMN depreciation_convention text,
    ADD COLUMN rounding_unit text,
    ADD COLUMN short_tax_years text,
    ADD CONSTRAINT ck_annual_terms CHECK (
        (useful_life_quarters IS NOT NULL AND num_nonnulls(useful_life_years,depreciation_convention,rounding_unit,short_tax_years)=0)
        OR (useful_life_quarters IS NULL AND num_nonnulls(useful_life_years,depreciation_convention,rounding_unit,short_tax_years)=4
            AND useful_life_years>0 AND useful_life_years<=100 AND rounding_unit IN ('cents','dollars')
            AND depreciation_convention IN ('actual','mid_month','half_year')
            AND jsonb_typeof(short_tax_years::jsonb)='array'));
ALTER TABLE asset_period_overrides ADD COLUMN editor text, ADD COLUMN edited_at timestamptz,
    ADD CONSTRAINT ck_override_editor CHECK ((editor IS NULL) = (edited_at IS NULL));
-- Negative event identities are adjustment journals. Their target is always an original event.
ALTER TABLE depreciation_events DROP CONSTRAINT ck_depreciation_events_sequence,
    DROP CONSTRAINT ck_depreciation_events_amount,
    ADD COLUMN applies_to_sequence integer,
    ADD FOREIGN KEY (entity_id,asset_id,applies_to_sequence)
        REFERENCES depreciation_events(entity_id,asset_id,sequence) DEFERRABLE INITIALLY DEFERRED,
    ADD CONSTRAINT ck_event_direction CHECK (
        (sequence>0 AND applies_to_sequence IS NULL AND amount>=0)
        OR (sequence<0 AND applies_to_sequence IS NOT NULL AND applies_to_sequence>0 AND amount<>0));
ALTER TABLE entries DROP CONSTRAINT ck_entries_journal_metadata,
    ADD CONSTRAINT ck_entries_journal_metadata CHECK (
        projection_kind <> 'journal' OR (payee_id IS NULL AND mixed_use_source_id IS NULL));

-- Preserve the digest of pre-migration rows without rewriting private audit history.
CREATE OR REPLACE FUNCTION audit_row_digest(value jsonb, table_name text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT md5((value - CASE
        WHEN table_name='recurring_schedules' THEN ARRAY['updated_at','attention_code','attention_at']
        WHEN table_name='fixed_assets' AND value->>'useful_life_years' IS NULL
            THEN ARRAY['updated_at','useful_life_years','depreciation_convention','short_tax_years','rounding_unit']
        WHEN table_name='asset_period_overrides' AND value->>'editor' IS NULL THEN ARRAY['updated_at','editor','edited_at']
        WHEN table_name='depreciation_events' AND value->>'applies_to_sequence' IS NULL THEN ARRAY['updated_at','applies_to_sequence']
        ELSE ARRAY['updated_at'] END)::text);
$$;

CREATE OR REPLACE FUNCTION check_asset_relationship(scope text, asset_key text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE a fixed_assets%ROWTYPE;
BEGIN
    SELECT * INTO a FROM fixed_assets WHERE entity_id=scope AND id=asset_key FOR UPDATE;
    IF NOT FOUND THEN RETURN; END IF;
    IF (a.expense_category_id IS NOT NULL AND NOT EXISTS
          (SELECT 1 FROM categories WHERE entity_id=scope AND id=a.expense_category_id AND kind='Expense'))
       OR (a.accumulated_depreciation_account_id IS NOT NULL AND NOT EXISTS
          (SELECT 1 FROM accounts WHERE entity_id=scope AND id=a.accumulated_depreciation_account_id
           AND type='Other' AND classification='Asset'))
       OR EXISTS (SELECT 1 FROM asset_period_overrides WHERE entity_id=scope AND asset_id=asset_key
                  AND sequence>a.useful_life_quarters)
       OR EXISTS (SELECT 1 FROM entries WHERE entity_id=scope AND id=a.source_entry_id
                  AND projection_kind<>'simple')
       OR EXISTS (SELECT 1 FROM depreciation_events d JOIN entries e
                  ON e.entity_id=d.entity_id AND e.id=d.entry_id
                  WHERE d.entity_id=scope AND d.asset_id=asset_key
                  AND (e.depreciation_asset_id IS DISTINCT FROM asset_key
                       OR (d.sequence>0 AND a.retired_date IS NOT NULL AND d.scheduled_date>a.retired_date))) THEN
        RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_asset_relationship', MESSAGE='Invalid asset relationship';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION protect_committed_history() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE scope text := COALESCE(NEW.entity_id,OLD.entity_id); asset_key text;
        has_events boolean; fields text[]; target record;
BEGIN
    IF TG_TABLE_NAME='recurring_schedules' AND TG_OP='UPDATE'
        AND to_jsonb(NEW)->'source_kind' IS DISTINCT FROM to_jsonb(OLD)->'source_kind' THEN
        RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_recurring_identity', MESSAGE='Immutable schedule source kind';
    ELSIF TG_TABLE_NAME='recurring_occurrences' AND TG_OP='UPDATE' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_recurring_identity', MESSAGE='Immutable occurrence provenance';
    ELSIF TG_TABLE_NAME='depreciation_events' THEN
        RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_depreciation_history', MESSAGE='Immutable depreciation event';
    ELSIF TG_TABLE_NAME='fixed_assets' THEN
        asset_key := OLD.id;
        has_events := EXISTS (SELECT 1 FROM depreciation_events WHERE entity_id=scope AND asset_id=asset_key);
        IF has_events
           OR EXISTS (SELECT 1 FROM asset_period_overrides WHERE entity_id=scope AND asset_id=asset_key) THEN
            fields := ARRAY['cost_basis','salvage_value','depreciation_start_date',
                            'useful_life_quarters','depreciation_method','useful_life_years',
                            'depreciation_convention','short_tax_years','rounding_unit'];
            IF has_events THEN
                fields := fields || ARRAY['expense_category_id','accumulated_depreciation_account_id'];
            END IF;
            IF TG_OP='DELETE' OR EXISTS (SELECT 1 FROM unnest(fields) AS field
                WHERE to_jsonb(NEW)->field IS DISTINCT FROM to_jsonb(OLD)->field) THEN
                RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_asset_history', MESSAGE='Asset terms have saved history';
            END IF;
        END IF;
    ELSIF TG_TABLE_NAME='asset_period_overrides' THEN
        asset_key := COALESCE(NEW.asset_id,OLD.asset_id);
        -- History checks must see a posting that committed while this caller
        -- waited; take the same root guard before reading saved events.
        PERFORM 1 FROM fixed_assets WHERE entity_id=scope AND id=asset_key FOR UPDATE;
        IF TG_OP='UPDATE' AND (OLD.entity_id,OLD.asset_id,OLD.sequence,OLD.created_at)
            IS DISTINCT FROM (NEW.entity_id,NEW.asset_id,NEW.sequence,NEW.created_at) THEN
            RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_asset_history', MESSAGE='Immutable override identity';
        END IF;
        IF EXISTS (SELECT 1 FROM fixed_assets WHERE entity_id=scope AND id=asset_key AND useful_life_years IS NOT NULL) THEN
            IF TG_OP<>'DELETE' AND (NEW.editor IS NULL OR btrim(NEW.editor)='') THEN
                RAISE EXCEPTION 'Annual overrides require an editor' USING ERRCODE='23514';
            END IF;
            RETURN COALESCE(NEW,OLD);
        END IF;
        IF (EXISTS (SELECT 1 FROM depreciation_events WHERE entity_id=scope AND asset_id=asset_key)
            OR EXISTS (SELECT 1 FROM asset_period_overrides WHERE entity_id=scope AND asset_id=asset_key
                       AND sequence>COALESCE(OLD.sequence,NEW.sequence)))
            AND (TG_OP<>'UPDATE' OR (to_jsonb(NEW)-'updated_at') IS DISTINCT FROM (to_jsonb(OLD)-'updated_at')) THEN
            RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_asset_history', MESSAGE='Override has committed history';
        END IF;
    ELSIF TG_TABLE_NAME IN ('entries','postings','entry_tags') THEN
        -- Repointable tag rows must preserve both the old and new owner,
        -- including their separate entity scopes. Root/posting identities
        -- themselves remain protected by the canonical migration.
        FOR target IN SELECT DISTINCT r->>'entity_id' AS entity_id,
            CASE WHEN TG_TABLE_NAME='entries' THEN r->>'id' ELSE r->>'entry_id' END AS entry_id
            FROM (VALUES (CASE WHEN TG_OP<>'INSERT' THEN to_jsonb(OLD) END),
                         (CASE WHEN TG_OP<>'DELETE' THEN to_jsonb(NEW) END)) AS rows(r)
            WHERE r IS NOT NULL
        LOOP
            IF EXISTS (SELECT 1 FROM depreciation_events WHERE entity_id=target.entity_id AND entry_id=target.entry_id)
               AND (TG_OP<>'UPDATE' OR (to_jsonb(NEW)-ARRAY['version','updated_at'])
                     IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['version','updated_at'])) THEN
                RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_depreciation_history', MESSAGE='Immutable posted depreciation';
            END IF;
        END LOOP;
    END IF;
    RETURN COALESCE(NEW,OLD);
END;
$$;

CREATE OR REPLACE FUNCTION check_entry(scope text, entry_key text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE e entries%ROWTYPE; p1 postings%ROWTYPE; p2 postings%ROWTYPE;
        n bigint; largest integer; total numeric; smallest numeric;
BEGIN
    SELECT * INTO e FROM entries WHERE entity_id = scope AND id = entry_key FOR UPDATE;
    IF NOT FOUND THEN RETURN; END IF;
    SELECT count(*), max(position),
        sum(CASE side WHEN 'Debit' THEN amount ELSE -amount END), min(amount)
        INTO n, largest, total, smallest FROM postings
        WHERE entity_id = scope AND entry_id = entry_key;
    IF n < 2 OR largest <> n OR total <> 0 THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_entry_balance',
            MESSAGE = 'Incomplete or unbalanced entry';
    END IF;
    IF e.projection_kind = 'journal' THEN
        IF smallest <= 0 THEN
            RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_journal_shape',
                MESSAGE = 'Invalid journal shape';
        END IF;
        IF e.depreciation_asset_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM depreciation_events d JOIN fixed_assets a ON (a.entity_id,a.id)=(d.entity_id,d.asset_id)
            JOIN postings expense ON (expense.entity_id,expense.entry_id)=(d.entity_id,d.entry_id) AND expense.position=1
            JOIN postings offset_line ON (offset_line.entity_id,offset_line.entry_id)=(d.entity_id,d.entry_id) AND offset_line.position=2
            WHERE d.entity_id=scope AND d.entry_id=entry_key AND d.asset_id=e.depreciation_asset_id
                AND a.useful_life_years IS NOT NULL AND d.sequence<0 AND d.scheduled_date=e.txn_date
                AND n=2 AND expense.category_id=a.expense_category_id
                AND offset_line.account_id=a.accumulated_depreciation_account_id
                AND d.amount=CASE WHEN expense.side='Debit' THEN expense.amount ELSE -expense.amount END) THEN
            RAISE EXCEPTION 'Invalid depreciation adjustment' USING ERRCODE='23514';
        END IF;
        RETURN;
    END IF;
    SELECT * INTO p1 FROM postings WHERE entity_id = scope AND entry_id = entry_key AND position = 1;
    SELECT * INTO p2 FROM postings WHERE entity_id = scope AND entry_id = entry_key AND position = 2;
    IF n <> 2 OR p1.id <> entry_key || ':1' OR p2.id <> entry_key || ':2'
       OR p1.side <> 'Debit' OR p2.side <> 'Credit' OR p1.amount <> p2.amount
       OR p1.payee_id IS NOT NULL OR p2.payee_id IS NOT NULL
       OR p1.description <> '' OR p2.description <> ''
       OR (smallest <= 0 AND e.depreciation_asset_id IS NULL)
       OR (e.simple_kind = 'Income' AND (p1.account_id IS NULL OR p2.category_id IS NULL))
       OR (e.simple_kind = 'Expense' AND (p1.category_id IS NULL OR p2.account_id IS NULL))
       OR (e.simple_kind = 'Transfer' AND
           (p1.account_id IS NULL OR p2.account_id IS NULL OR p1.account_id = p2.account_id)) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_simple_shape',
            MESSAGE = 'Invalid simple entry shape';
    END IF;
    IF e.simple_kind IN ('Income','Expense') AND NOT EXISTS (
        SELECT 1 FROM categories WHERE entity_id = scope
        AND id = COALESCE(p1.category_id,p2.category_id) AND kind = e.simple_kind) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_simple_category',
            MESSAGE = 'Invalid simple category kind';
    END IF;
    IF e.depreciation_asset_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM depreciation_events event JOIN fixed_assets asset
            ON asset.entity_id = event.entity_id AND asset.id = event.asset_id
        JOIN accounts offset_account ON offset_account.entity_id = asset.entity_id
            AND offset_account.id = asset.accumulated_depreciation_account_id
        WHERE event.entity_id = scope AND event.entry_id = entry_key
            AND event.asset_id = e.depreciation_asset_id AND event.amount = p1.amount
            AND event.scheduled_date = e.txn_date AND event.sequence > 0
            AND (asset.useful_life_years IS NOT NULL OR event.sequence <= asset.useful_life_quarters)
            AND asset.expense_category_id = p1.category_id
            AND asset.accumulated_depreciation_account_id = p2.account_id
            AND offset_account.type = 'Other' AND offset_account.classification = 'Asset') THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_depreciation_entry',
            MESSAGE = 'Invalid depreciation entry relationship';
    END IF;
END;
$$;
