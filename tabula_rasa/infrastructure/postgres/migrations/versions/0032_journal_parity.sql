ALTER TABLE entries DROP CONSTRAINT ck_entries_journal_metadata,
    ADD CONSTRAINT ck_entries_journal_metadata CHECK (
        projection_kind <> 'journal'
        OR (payee_id IS NULL AND mixed_use_source_id IS NULL AND depreciation_asset_id IS NULL)
    );

-- Reuse the existing entry-level tag and document links for journals.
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
            AND event.scheduled_date = e.txn_date AND event.sequence <= asset.useful_life_quarters
            AND asset.expense_category_id = p1.category_id
            AND asset.accumulated_depreciation_account_id = p2.account_id
            AND offset_account.type = 'Other' AND offset_account.classification = 'Asset') THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_depreciation_entry',
            MESSAGE = 'Invalid depreciation entry relationship';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION enforce_domain_integrity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r jsonb; scope text; target record; entry_key text; source_key text;
BEGIN
    -- Repointable detail relationships recheck both roots. Identity-protected
    -- roots themselves have one key. Checks inspect final committed shape.
    FOR r IN SELECT DISTINCT row_value FROM
        (VALUES (CASE WHEN TG_OP<>'INSERT' THEN to_jsonb(OLD) END),
                (CASE WHEN TG_OP<>'DELETE' THEN to_jsonb(NEW) END)) AS rows(row_value)
        WHERE row_value IS NOT NULL
    LOOP
        scope := r->>'entity_id';
        entry_key := CASE WHEN TG_TABLE_NAME='entries' THEN r->>'id' ELSE r->>'entry_id' END;
        source_key := CASE WHEN TG_TABLE_NAME='mixed_use_sources' THEN r->>'id'
                          WHEN TG_TABLE_NAME='mixed_use_tags' THEN r->>'source_id'
                          ELSE r->>'mixed_use_source_id' END;
        IF TG_TABLE_NAME IN ('mixed_use_sources','mixed_use_tags','entries','document_links') THEN
            PERFORM check_mixed_relationship(scope,source_key);
        END IF;
        IF TG_TABLE_NAME IN ('entries','postings','entry_tags') THEN
            FOR target IN SELECT mixed_use_source_id AS id FROM entries
                WHERE entity_id=scope AND id=entry_key AND mixed_use_source_id IS NOT NULL
            LOOP PERFORM check_mixed_relationship(scope,target.id); END LOOP;
            FOR target IN SELECT schedule_id AS id FROM recurring_occurrences
                WHERE entity_id=scope AND entry_id=entry_key
            LOOP PERFORM check_schedule_relationship(scope,target.id); END LOOP;
        END IF;
        IF TG_TABLE_NAME='mixed_use_sources' THEN
            FOR target IN SELECT schedule_id AS id FROM recurring_occurrences
                WHERE entity_id=scope AND mixed_use_source_id=source_key
            LOOP PERFORM check_schedule_relationship(scope,target.id); END LOOP;
        END IF;
        IF TG_TABLE_NAME IN ('recurring_schedules','recurring_occurrences') THEN
            PERFORM check_schedule_relationship(scope,CASE WHEN TG_TABLE_NAME='recurring_schedules'
                THEN r->>'id' ELSE r->>'schedule_id' END);
        END IF;
        IF TG_TABLE_NAME IN ('fixed_assets','asset_period_overrides','depreciation_events') THEN
            PERFORM check_asset_relationship(scope,CASE WHEN TG_TABLE_NAME='fixed_assets'
                THEN r->>'id' ELSE r->>'asset_id' END);
        END IF;
        IF TG_TABLE_NAME='document_links' AND entry_key IS NOT NULL AND EXISTS
            (SELECT 1 FROM document_links l JOIN entries e ON e.entity_id=l.entity_id AND e.id=l.entry_id
             WHERE l.entity_id=scope AND l.document_id=r->>'document_id'
               AND (e.mixed_use_source_id IS NOT NULL OR e.depreciation_asset_id IS NOT NULL)) THEN
            RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_document_target', MESSAGE='Invalid document target';
        END IF;
        IF TG_TABLE_NAME='import_records' AND EXISTS
            (SELECT 1 FROM import_records i JOIN entries e ON e.entity_id=i.entity_id AND e.id=i.entry_id
             WHERE i.entity_id=scope AND i.batch_id=r->>'batch_id'
               AND i.source_position=(r->>'source_position')::integer AND e.projection_kind<>'simple') THEN
            RAISE EXCEPTION USING ERRCODE='23514', CONSTRAINT='ck_import_target', MESSAGE='Invalid import target';
        END IF;
        IF TG_TABLE_NAME='categories' THEN
            FOR target IN SELECT id FROM mixed_use_sources WHERE entity_id=scope AND category_id=r->>'id' ORDER BY id
            LOOP PERFORM check_mixed_relationship(scope,target.id); END LOOP;
            FOR target IN SELECT id FROM recurring_schedules WHERE entity_id=scope AND category_id=r->>'id' ORDER BY id
            LOOP PERFORM check_schedule_relationship(scope,target.id); END LOOP;
        END IF;
        IF TG_TABLE_NAME IN ('categories','accounts') THEN
            FOR target IN SELECT id FROM fixed_assets WHERE entity_id=scope
                AND ((TG_TABLE_NAME='categories' AND expense_category_id=r->>'id')
                 OR (TG_TABLE_NAME='accounts' AND accumulated_depreciation_account_id=r->>'id')) ORDER BY id
            LOOP PERFORM check_asset_relationship(scope,target.id); END LOOP;
        END IF;
    END LOOP;
    RETURN NULL;
END;
$$;
