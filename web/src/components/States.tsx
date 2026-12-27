import type { ReactNode } from 'react';
import { ApiError } from '../api/client';

type Severity = 'error' | 'warning';

export function NoticeIcon({ severity }: { severity: Severity }) {
  return <svg className="noticeIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    {severity === 'warning' ? <path d="M12 3 2 21h20L12 3Z" /> : <circle cx="12" cy="12" r="10" />}
    <path d="M12 9v4m0 4h.01" />
  </svg>;
}

export function Notice({ severity, title, children, details, urgent = severity === 'error', announce = true, className = '' }: {
  severity: Severity; title: string; children: ReactNode; details?: ReactNode; urgent?: boolean; announce?: boolean; className?: string;
}) {
  return <div className={`notice actionableNotice ${severity} ${className}`.trim()}>
    <NoticeIcon severity={severity} />
    <div className="noticeBody">
      <div role={announce ? (urgent ? 'alert' : 'status') : undefined}>
        <p className="noticeTitle">{title}</p>
        {children}
      </div>
      {details}
    </div>
  </div>;
}

export function TableWarning({ children }: { children: ReactNode }) {
  return <span className="tableWarning"><NoticeIcon severity="warning" /><span>{children}</span></span>;
}

export function FieldError({ id, children }: { id: string; children: ReactNode }) {
  return <p id={id} role="alert" className="fieldError"><NoticeIcon severity="error" /><span>{children}</span></p>;
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return <p role="status" aria-live="polite" className="notice neutral">{label}</p>;
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return <section className="empty"><h2>{title}</h2>{children && <p>{children}</p>}</section>;
}

export function SuccessNotice({ children }: { children: ReactNode }) {
  return <p role="status" className="notice success">{children}</p>;
}

const accountDeleteConflicts = {
  account_balance: 'Cannot delete this account. The opening balance is not zero.',
  account_children: 'Cannot delete this account. There are still child accounts, which may be inactive.',
  account_schedule: 'Cannot delete this account. A recurring schedule uses this account.',
  account_mixed_use: 'Cannot delete this account. A mixed-use expense uses this account.',
  account_asset: 'Cannot delete this account. A fixed asset uses this account.',
  account_history: 'Cannot delete this account. Transaction or journal history exists, even if the balance is zero.',
};

const messages = {
  validation: 'Review the inputs and try again.',
  conflict: 'This record changed or conflicts with another record. Your draft is preserved.',
  period_closed: 'This accounting month is closed. Your draft is preserved. Use an authorized reversal in an open month or ask the Owner to unlock it.',
  identity: 'Business access is unavailable. Sign in again or check your membership.',
  read: 'The requested data could not be loaded. Reload to try again.',
  unexpected: 'The request could not be completed. Your draft is preserved. Check the latest record before trying a save again.',
};

export function ErrorNotice({ error, onReview, operation = 'write', reauthenticationPath, guidance, duplicateMessage, uncertain = false }: {
  error: unknown; onReview?: () => void; operation?: 'read' | 'write'; reauthenticationPath?: '/invitations';
  guidance?: ReactNode; duplicateMessage?: string; uncertain?: boolean;
}) {
  const failure = error instanceof ApiError ? error : new ApiError('unexpected');
  const accountBlocked = Object.hasOwn(accountDeleteConflicts, failure.code);
  const conflict = accountBlocked || ['stale', 'conflict', 'duplicate', 'concurrent_write', 'period_closed', 'recurring_in_use'].includes(failure.code);
  const validation = ['validation', 'reference', 'invariant', 'required', 'baseline_required', 'baseline_invalid'].includes(failure.code);
  const identity = ['unauthorized', 'forbidden'].includes(failure.code);
  const invitationMessages: Record<string, string> = {
    ...(duplicateMessage && { duplicate: duplicateMessage }),
    ...accountDeleteConflicts,
    recurring_in_use: 'This schedule no longer has only its original occurrence. Reload to inspect it, or End the schedule to stop future generation while retaining history.',
    reauthentication_required: 'Sign in again to continue. Re-enter any invitation credential after login.',
    invitation_invalid: 'This invitation is unavailable for this account. Check the invited email with your administrator.',
    invitation_used: 'This invitation was already redeemed, declined or revoked. Ask your administrator for a new one.',
    invitation_expired: 'This invitation expired. Ask your administrator for a new one.',
  };
  const blocked = accountBlocked || ['period_closed', 'recurring_in_use'].includes(failure.code);
  const severity = uncertain || (conflict && !blocked) ? 'warning' : 'error';
  const title = uncertain ? 'Confirmation unavailable' : severity === 'warning' ? 'Review needed'
    : validation ? 'Check your entries' : operation === 'read' ? 'Loading failed' : 'Action unsuccessful';
  return <Notice severity={severity} title={title} urgent>
    {!uncertain && <p>{failure.code === 'period_closed' ? messages.period_closed : invitationMessages[failure.code] ?? messages[conflict ? 'conflict' : validation ? 'validation' : identity ? 'identity' : operation === 'read' ? 'read' : 'unexpected']}</p>}
    {guidance}
    {failure.fields.length > 0 && <ul>{failure.fields.map(field =>
      <li key={field.field}>{field.field}: Check this value.</li>)}</ul>}
    {failure.requestId && <p className="muted">Request reference: {failure.requestId}</p>}
    {failure.code === 'reauthentication_required' && <a href={reauthenticationPath ? '/api/v1/auth/login?return_path=' + reauthenticationPath : '/api/v1/auth/login'}>Sign in again</a>}
    {onReview && <button type="button" onClick={event => { event.currentTarget.focus(); onReview(); }}>{conflict ? 'Review latest record' : 'Reload'}</button>}
  </Notice>;
}

export function Field({ id, label, error, children }: { id: string; label: string; error?: string; children: ReactNode }) {
  return <div className="field"><label htmlFor={id}>{label}</label>{children}
    {error && <FieldError id={id + '-error'}>{error}</FieldError>}
  </div>;
}
