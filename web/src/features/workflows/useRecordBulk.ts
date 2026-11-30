import { useState } from 'react';

export function useRecordBulk<R extends { id: string }>({ rows, scope, revision, refresh }: {
  rows: R[]; scope: string; revision: number | string; refresh: () => Promise<{ isError: boolean; error: unknown }>;
}) {
  const [active, setActive] = useState(false);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState<unknown>();
  const [result, setResult] = useState<string>();
  const [selection, setSelection] = useState({ scope, revision, ids: [] as string[] });
  const [submitted, setSubmitted] = useState<R[]>();
  const viewChanged = selection.scope !== scope;
  if (viewChanged || (!submitted && selection.revision !== revision)) {
    setSelection({ scope, revision, ids: [] });
    if (viewChanged) setSubmitted(undefined);
  }
  const ids = viewChanged || (!submitted && selection.revision !== revision) ? [] : selection.ids;
  const selected = (!viewChanged && submitted) || rows.filter(row => ids.includes(row.id));

  async function toggleMode() {
    if (active) {
      setActive(false);
      setSelection({ scope, revision, ids: [] });
      setSubmitted(undefined);
      return;
    }
    setLoading(true);
    setResult(undefined);
    setFailure(undefined);
    try {
      const refreshed = await refresh();
      if (refreshed.isError) throw refreshed.error;
      setActive(true);
    } catch (error) {
      setFailure(error);
    } finally {
      setLoading(false);
    }
  }

  function toggle(id: string) {
    setSelection({ scope, revision, ids: ids.includes(id) ? ids.filter(other => other !== id) : [...ids, id] });
  }

  function applied(message: string) {
    setResult(message);
    setActive(false);
    setSelection({ scope, revision, ids: [] });
    setSubmitted(undefined);
  }

  return { active, loading, failure, result, ids, selected, locked: Boolean(submitted),
    toggleMode, toggle, submit: () => setSubmitted(selected), applied };
}

export type RecordBulkState<R extends { id: string }> = ReturnType<typeof useRecordBulk<R>>;
