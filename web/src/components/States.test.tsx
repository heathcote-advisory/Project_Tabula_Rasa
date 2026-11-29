import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import { ErrorNotice, Notice } from './States';

it('renders an urgent failure with a non-color indicator and keyboard-accessible recovery', async () => {
  const review = vi.fn();
  render(<ErrorNotice error={new ApiError('period_closed')} onReview={review} />);
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent('This accounting month is closed.');
  expect(alert.closest('.notice')).toHaveClass('error');
  expect(alert.closest('.notice')?.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  const reload = within(alert).getByRole('button', { name: 'Review latest record' });
  await userEvent.tab();
  expect(reload).toHaveFocus();
  await userEvent.keyboard('{Enter}');
  expect(review).toHaveBeenCalledOnce();
});

it('distinguishes a nonurgent review from one urgent uncertain-outcome announcement', () => {
  const { rerender } = render(<Notice severity="warning" title="Review the route" details={<p>12.4 mi</p>}>
    <p>Check the recorded locations.</p>
  </Notice>);
  const status = screen.getByRole('status');
  expect(status).toHaveTextContent('Review the route');
  expect(status).not.toHaveTextContent('12.4 mi');
  expect(status.closest('.notice')).toHaveClass('warning');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();

  rerender(<ErrorNotice error={new ApiError('unavailable')} uncertain guidance={<p>Inspect the ledger before retrying.</p>} />);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent('Inspect the ledger before retrying.');
  expect(screen.getByRole('alert').closest('.notice')).toHaveClass('warning');
});
