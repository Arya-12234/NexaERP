import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { billingApi } from './api';
import SubscriptionSummary from './components/SubscriptionSummary';

jest.mock('./api', () => ({
  billingApi: {
    listReceipts: jest.fn(),
    downloadReceipt: jest.fn(),
  },
}));

const paid = {
  number: 'NX-RCP-2026-000014',
  customer_name: 'Winnie Kariuki',
  customer_email: 'winnie@example.com',
  plan: 'professional',
  plan_label: 'Professional',
  interval: 'monthly',
  interval_label: 'Monthly',
  amount_kes: '18500.00',
  currency: 'KES',
  paid_on: '2026-12-01',
  paystack_reference: 'nexa_secret_reference',
  status: 'PAID',
  coverage_start: '2026-12-01',
  coverage_end: '2026-12-31',
};

const older = {
  ...paid,
  number: 'NX-RCP-2026-000003',
  plan_label: 'Starter',
  interval_label: 'Annual',
  amount_kes: '81600.00',
  paid_on: '2026-01-15',
  paystack_reference: 'nexa_older_reference',
  coverage_start: '2026-01-15',
  coverage_end: '2027-01-14',
};

beforeEach(() => {
  billingApi.listReceipts.mockReset();
  billingApi.downloadReceipt.mockReset();
});

test('shows the latest verified receipt without email or Paystack reference', async () => {
  billingApi.listReceipts.mockResolvedValue({ data: [older, paid] });
  billingApi.downloadReceipt.mockResolvedValue(undefined);
  render(<SubscriptionSummary />);

  expect(await screen.findByText('Professional')).toBeInTheDocument();
  expect(screen.getByText('Monthly')).toBeInTheDocument();
  expect(screen.getByText('KES 18,500.00')).toBeInTheDocument();
  expect(screen.getByText('PAID')).toBeInTheDocument();
  expect(screen.getByText('1 Dec 2026')).toBeInTheDocument();
  expect(screen.getByText('1 Dec 2026 – 31 Dec 2026')).toBeInTheDocument();
  expect(screen.getByText('NX-RCP-2026-000014')).toBeInTheDocument();
  expect(screen.getByText('Receipt history')).toBeInTheDocument();
  expect(screen.getByText('NX-RCP-2026-000003')).toBeInTheDocument();
  expect(screen.queryByText('winnie@example.com')).not.toBeInTheDocument();
  expect(screen.queryByText(/nexa_secret_reference/)).not.toBeInTheDocument();
  expect(screen.queryByText(/nexa_older_reference/)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Download Receipt NX-RCP-2026-000014' }));
  await waitFor(() => expect(billingApi.downloadReceipt).toHaveBeenCalledWith('NX-RCP-2026-000014'));
});

test('does not show a paid status when the account has no verified receipt', async () => {
  billingApi.listReceipts.mockResolvedValue({
    data: [{ ...paid, status: 'pending', number: 'hold-unverified' }],
  });
  render(<SubscriptionSummary />);

  expect(await screen.findByText('No verified subscription payment yet.')).toBeInTheDocument();
  expect(screen.queryByText('PAID')).not.toBeInTheDocument();
  expect(screen.queryByText('Professional')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Download Receipt/ })).not.toBeInTheDocument();
});

test('a billing failure does not invent a payment', async () => {
  billingApi.listReceipts.mockRejectedValue(new Error('offline'));
  render(<SubscriptionSummary />);

  expect(await screen.findByText(/could not be loaded/)).toBeInTheDocument();
  expect(screen.queryByText('PAID')).not.toBeInTheDocument();
});
