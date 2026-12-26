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
        IF smallest <= 0 AND e.depreciation_asset_id IS NOT NULL THEN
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

-- With a single parent per row, cycles cannot be reached from a root.
-- Follow only compatible edges. Missing, cyclic or incompatible branches
-- leave at least one node outside the reachable set.
CREATE OR REPLACE FUNCTION check_hierarchy() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE scope text := COALESCE(NEW.entity_id, OLD.entity_id);
BEGIN
    IF EXISTS (
        WITH RECURSIVE nodes AS (
            SELECT id, parent_id, classification AS grouping FROM accounts
            WHERE entity_id = scope AND TG_TABLE_NAME = 'accounts'
            UNION ALL
            SELECT id, parent_id, kind FROM categories
            WHERE entity_id = scope AND TG_TABLE_NAME = 'categories'
        ), reachable AS (
            SELECT * FROM nodes WHERE parent_id IS NULL
            UNION ALL
            SELECT child.* FROM nodes child JOIN reachable parent
              ON child.parent_id = parent.id AND child.grouping = parent.grouping
        )
        SELECT id FROM nodes EXCEPT SELECT id FROM reachable
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'ck_reference_hierarchy',
            MESSAGE = 'Hierarchy must be acyclic and compatible';
    END IF;
    RETURN NULL;
END;
$$;
