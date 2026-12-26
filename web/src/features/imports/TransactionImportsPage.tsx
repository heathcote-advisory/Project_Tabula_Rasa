import { FilePicker } from '../../components/FilePicker';
import { useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, ApiError, type Schemas } from '../../api/client';
import { useEntity } from '../../app/context';
import { ErrorNotice, LoadingState, SuccessNotice, Notice } from '../../components/States';
import { ActionButton, SectionHeader, TableRegion } from '../../components/VisualPrimitives';

type CsvPreview = Schemas['TransactionCsvPreview'];
type QuickBooksPreview = Schemas['QuickBooksImportPreview'];

function SourceRows({ preview, label }: { preview: CsvPreview; label: string }) {
  return <TableRegion label={label}><table><caption>{label} · showing {preview.source_rows.length} of {preview.total_rows} rows</caption>
    <thead><tr>{preview.columns.map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
    <tbody>{preview.source_rows.map((row, index) => <tr key={index}>{preview.columns.map(column => <td key={column}>{row[column]}</td>)}</tr>)}</tbody>
  </table></TableRegion>;
}

function JournalGroups({ preview }: { preview: Schemas['JournalCsvPreview'] }) {
  const statuses = { ready: 'Ready', duplicate: 'Duplicate (will skip)', blocked: 'Blocked' };
  return <>{preview.journals.map(group => {
    const first = preview.source_rows[group.postings[0].row - 2];
    const reference = group.reference || 'Missing reference';
    return <details key={group.reference}>
      <summary><strong>{reference}</strong> · {statuses[group.status]}{group.locked && ' · Closed period'}
        {' · '}{first.Date} · {first.Memo} · {group.postings.length} postings · Debits {group.debits} · Credits {group.credits}</summary>
      <TableRegion label={`Postings for ${reference}`}><table>
        <caption>{reference} in source order</caption>
        <thead><tr>{['Row', 'Type', 'Resolved account or category', 'Debit', 'Credit', 'Resolved payee', 'Description']
          .map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{group.postings.map(({ row, target, payee }) => {
          const source = preview.source_rows[row - 2];
          return <tr key={row}>
            <th scope="row">{row}
              {source.Date !== first.Date && <div>Date: {source.Date || 'missing'}</div>}
              {source.Memo !== first.Memo && <div>Memo: {source.Memo || 'blank'}</div>}
            </th><td>{source['Account type']}</td>
            <td>{target || `Unresolved (${source.Account || 'missing'})`}</td>
            <td>{source.Debit}</td><td>{source.Credit}</td>
            <td>{payee || (source.Payee && `Unresolved (${source.Payee})`)}</td><td>{source.Description}</td>
          </tr>;
        })}</tbody>
      </table></TableRegion>
    </details>;
  })}</>;
}

function Diagnostics({ title, messages }: { title: string; messages: string[] }) {
  return messages.length > 0 && <Notice severity="error" title={title}><ul>{messages.map((message, index) => <li key={index}>{message}</li>)}</ul></Notice>;
}

function ImportWorkflow({ kind = 'csv', onDirtyChange }: { kind?: 'csv' | 'quickbooks' | 'journal'; onDirtyChange: (dirty: boolean) => void }) {
  const journal = kind === 'journal';
  const quickbooks = kind === 'quickbooks';
  const session = useEntity();
  const cache = useQueryClient();
  const requestNumber = useRef(0);
  const [file, setFile] = useState<File>();
  const [autoCreate, setAutoCreate] = useState(false);
  const [preview, setPreview] = useState<CsvPreview | QuickBooksPreview | Schemas["JournalCsvPreview"]>();
  const [failure, setFailure] = useState<unknown>();
  const [result, setResult] = useState<Schemas['TransactionImportResult'] | Schemas['JournalImportResult']>();
  const [uncertain, setUncertain] = useState(false);
  const preparation = useMutation({
    mutationFn: ({ uploaded, createReferences }: { uploaded: File; createReferences: boolean }) => journal ? api.previewJournalCsv(session, uploaded) : quickbooks
      ? api.previewQuickBooksTransactions(session, uploaded, createReferences) : api.prepareTransactionCsv(session, uploaded),
    retry: false,
  });
  const mutation = useMutation({
    mutationFn: (uploaded: File) => journal ? api.importJournalCsv(session, uploaded) : quickbooks ? api.importQuickBooksTransactions(session, uploaded, autoCreate)
      : api.importTransactionCsv(session, uploaded),
    retry: false,
    onSettled: () => cache.invalidateQueries({ queryKey: ['private', session.cache_scope, session.entity.id] }),
  });
  const pending = preparation.isPending || mutation.isPending;
  const journals = preview && 'journal_count' in preview ? preview : undefined;
  const title = journal ? 'Import journal CSV' : quickbooks ? 'Import QuickBooks transactions' : 'Import Project Tabula Rasa CSV';
  const qb = quickbooks ? preview as QuickBooksPreview | undefined : undefined;
  useEffect(() => onDirtyChange(Boolean(file) && !result), [file, result, onDirtyChange]);

  async function prepare(selected: File | undefined, createReferences = autoCreate) {
    const current = ++requestNumber.current;
    setFile(selected); setPreview(undefined); setResult(undefined); setFailure(undefined);
    if (!selected) return;
    try {
      const loaded = await preparation.mutateAsync({ uploaded: selected, createReferences });
      if (current === requestNumber.current) { setPreview(loaded); setUncertain(false); }
    } catch (error) {
      if (current === requestNumber.current) setFailure(error);
    }
  }

  async function commit() {
    if (!file || !preview || pending || uncertain) return;
    setFailure(undefined);
    try {
      const imported = await mutation.mutateAsync(file);
      setResult(imported); setPreview(undefined);
    } catch (error) {
      setFailure(error);
      setUncertain(!(error instanceof ApiError && ['validation', 'reference', 'invariant', 'required',
        'conflict', 'duplicate', 'concurrent_write', 'forbidden', 'unauthorized'].includes(error.code)));
    }
  }

  const blocked = !preview || (preview.errors?.length ?? 0) > 0 || pending || uncertain || journals?.ready === 0 || (qb
    ? qb.errors.length > 0 || qb.conversion_errors.length > 0 || qb.summary.ready === 0 : preview.total_rows === 0);
  return <section className="surface editor" aria-label={title}>
    <SectionHeader title={title} description={journal
      ? 'UTF-8 columns in order: Date, Reference, Memo, Account type, Account, Debit, Credit, Payee, Description. Use YYYY-MM-DD and QBO- followed by the transaction ID. Keep each journal together.'
      : quickbooks
      ? 'Upload a QuickBooks Online Transaction Detail by Account CSV, or a QuickBooks Self-Employed General ledger XLSX or ZIP export. Review the results before importing.'
      : 'Required columns: Date, Type, Amount, Account, Category. Optional columns: Payee, Description, Reference. Type must be Income or Expense.'} />
    <p className="muted">Selected business: {session.entity.name}. Each file is limited to 25 MB and 1,000 rows; split larger sources between complete entries.</p>
    <p>Currency-free source amounts are interpreted as {session.entity.currency_code} in {session.entity.name}. Explicit source currency must match. No conversion is performed; do not import USD source books into CAD books.</p>
    {journal && <p>Use account or category and exact stored names, including optional payees. Enter one debit or credit per posting. Zero is valid. Leave the other side blank.</p>}
    <fieldset disabled={mutation.isPending || uncertain}>
      <FilePicker id={journal ? 'journal-file' : quickbooks ? 'quickbooks-transactions-file' : 'tabula-transactions-file'}
        label={journal ? 'Journal CSV file' : quickbooks ? 'QuickBooks export' : 'Transaction CSV file'} accept={quickbooks ? '.csv,.xlsx,.zip' : '.csv'}
        disabled={mutation.isPending || uncertain} onFiles={files => void prepare(files[0])} />
      {quickbooks && <><label className="checkbox"><input type="checkbox" checked={autoCreate} onChange={event => {
        setAutoCreate(event.target.checked); void prepare(file, event.target.checked);
      }} /> Automatically create missing accounts and categories</label>
      <p className="muted">New accounts use an inferred type and classification with zero opening balance. New categories infer Income or Expense from the amount.</p></>}
    </fieldset>
    {pending && <LoadingState label={preparation.isPending ? 'Preparing import.' : journal ? 'Importing journals.' : 'Importing transactions.'} />}
    {failure !== undefined && <ErrorNotice error={failure} uncertain={uncertain}
      guidance={uncertain ? <p>Import confirmation is unavailable. <Link to="/transactions">Review the transaction ledger</Link> before resubmitting. The same file retains its batch identity; no automatic retry was made.</p>
        : <p>Check the file headers, dates, amounts, and account/category references, then review the file again before importing. A failed batch is not reported as a partial import.</p>} />}
    {result && journal && <SuccessNotice>Imported {result.imported_count} journals.</SuccessNotice>}
    {result && !journal && (result.imported_count > 0 ? <SuccessNotice>Imported {result.imported_count} transactions.</SuccessNotice>
      : <Notice severity="warning" title="Review the submitted batch"><p>No new transactions were imported. This submitted batch may already be complete.</p></Notice>)}
    {preview && !quickbooks && <Diagnostics title="Fix these CSV file errors before continuing" messages={preview.errors ?? []} />}
    {journals && <>
      <dl className="metrics reportMetrics">{([['Journals', journals.journal_count], ['Postings', journals.total_rows],
        ['Debits', journals.debits], ['Credits', journals.credits], ['Ready', journals.ready],
        ['Duplicates', journals.duplicates.length]] as const).map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      {journals.conflicts.length > 0 && <p>Conflicting references: {journals.conflicts.join(', ')}</p>}
      {journals.missing_targets.length > 0 && <p>Missing targets: {journals.missing_targets.join(', ')}</p>}
      {journals.duplicates.length > 0 && <p>Identical journals will be skipped: {journals.duplicates.join(', ')}</p>}
    </>}
    {preview && !journal && !qb && preview.total_rows === 0 && !preview.errors?.length && <Notice severity="error" title="No transaction rows found">
      <p>Choose a CSV file with at least one transaction row beneath the headers.</p>
    </Notice>}
    {qb && <>
      <dl className="metrics reportMetrics">{([['Ready', qb.summary.ready], ['Duplicates', qb.summary.duplicates], ['Income', qb.summary.Income],
        ['Expenses', qb.summary.Expense], ['Transfers', qb.summary.Transfer], ['Validation errors', qb.summary.validation_errors],
        ['Conversion errors', qb.summary.conversion_errors]] as const).map(([label, count]) => <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}</dl>
      <Diagnostics title="Fix these import errors before continuing:" messages={qb.errors} />
      <Diagnostics title="Some QuickBooks rows could not be converted:" messages={qb.conversion_errors} />
      {qb.duplicate_rows.length > 0 && <Notice severity="warning" title="Duplicate rows found">
        <p>Already imported or repeated rows will be skipped: {qb.duplicate_rows.join(', ')}.</p>
        {qb.summary.ready === 0 && <p>Choose another file to import new transactions.</p>}
      </Notice>}
      {qb.summary.ready === 0 && !qb.errors.length && !qb.conversion_errors.length && !qb.duplicate_rows.length &&
        <Notice severity="error" title="No transactions ready to import"><p>Choose a QuickBooks export containing transactions to import.</p></Notice>}
      {autoCreate && (qb.new_accounts.length > 0 || qb.new_categories.length > 0) && <div className="notice neutral"><p>Will create:</p><ul>
        {qb.new_accounts.map(account => <li key={account.name}>Account: {account.name} · Classification: {account.classification} · Type: {account.type} · Opening balance: {account.opening_balance}</li>)}
        {qb.new_categories.map(category => <li key={category.kind + ':' + category.name}>{category.kind} category: {category.name}</li>)}
      </ul></div>}
    </>}
    {journals && <JournalGroups preview={journals} />}
    {preview && !journal && <SourceRows preview={preview} label={quickbooks ? 'QuickBooks source rows' : 'Tabula Rasa source rows'} />}
    {preview && <p>Import writes one confirmed batch after checking references again. {journal ? 'A conflict or invalid posting blocks the whole file.' : quickbooks ? 'Duplicate rows are skipped. Transfers do not affect income or expenses.' : 'Only Income and Expense rows are supported.'}</p>}
    <div className="actions"><ActionButton tone="primary" disabled={blocked} onClick={() => void commit()}>
      {journal ? 'Import journals' : quickbooks ? 'Import validated rows' : 'Import rows'}</ActionButton>
      {file && <ActionButton disabled={pending} onClick={() => void prepare(file)}>Review this file again</ActionButton>}
    </div>
  </section>;
}

export function TransactionImportsPage({ onDirtyChange }: { onDirtyChange?: (dirty: boolean) => void }) {
  const session = useEntity();
  const [journalDirty, setJournalDirty] = useState(false);
  const [csvDirty, setCsvDirty] = useState(false);
  const [quickBooksDirty, setQuickBooksDirty] = useState(false);
  useEffect(() => onDirtyChange?.(journalDirty || csvDirty || quickBooksDirty), [journalDirty, csvDirty, quickBooksDirty, onDirtyChange]);
  if (!session.capabilities.includes('bookkeeping:write')) return <Notice severity="error" title="Transaction imports unavailable" urgent={false}><p>Bookkeeping write access is required to prepare and import transaction files.</p></Notice>;
  return <><ImportWorkflow onDirtyChange={setCsvDirty} /><ImportWorkflow kind="quickbooks" onDirtyChange={setQuickBooksDirty} /><ImportWorkflow kind="journal" onDirtyChange={setJournalDirty} /></>;
}
