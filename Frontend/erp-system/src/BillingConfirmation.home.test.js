import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import BillingConfirmation from './components/BillingConfirmation';
import Home from './components/Home';
import { billingApi } from './api';

jest.mock('./api', () => ({
  billingApi: {
    listReceipts: jest.fn(),
    verifyCheckout: jest.fn(),
    downloadReceipt: jest.fn(),
  },
}));

jest.mock('axios', () => ({
  post: () => Promise.resolve({ data: {} }),
  create: () => ({
    get: () => Promise.resolve({ data: {} }),
    post: () => Promise.resolve({ data: {} }),
    interceptors: { request: { use() {} }, response: { use() {} } },
  }),
}));

const paid = {
  number: 'NX-RCP-2026-000014',
  plan_label: 'Professional',
  interval_label: 'Monthly',
  amount_kes: '8500.00',
  paid_on: '2026-03-01',
  status: 'PAID',
  customer_name: 'Winnie',
  customer_email: 'winnie@example.com',
  paystack_reference: 'ref_123',
  coverage_start: '2026-03-01',
  coverage_end: '2026-04-01',
};

beforeAll(() => {
  if (typeof globalThis.IntersectionObserver !== 'function') {
    globalThis.IntersectionObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

beforeEach(() => {
  billingApi.listReceipts.mockReset();
  billingApi.verifyCheckout.mockReset();
  billingApi.downloadReceipt.mockReset();
  billingApi.listReceipts.mockResolvedValue({ data: [paid] });
});

test('the signed-in Home page does not show verified receipts', () => {
  render(
    <MemoryRouter initialEntries={['/home']}>
      <Home signedIn sessionPending={false} />
    </MemoryRouter>,
  );

  expect(screen.queryByText('Verified receipts')).not.toBeInTheDocument();
  expect(screen.queryByText('NX-RCP-2026-000014')).not.toBeInTheDocument();
  expect(screen.queryByText('No verified receipts yet.')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Download Receipt/ })).not.toBeInTheDocument();
  expect(screen.queryByText('Billing')).not.toBeInTheDocument();
  expect(billingApi.listReceipts).not.toHaveBeenCalled();
});

test('a Paystack return still confirms the payment without listing receipt history', async () => {
  billingApi.verifyCheckout.mockResolvedValue({ data: { status: 'success', receipt: paid } });
  render(
    <MemoryRouter initialEntries={['/home?reference=ref_123']}>
      <BillingConfirmation signedIn sessionPending={false} />
    </MemoryRouter>,
  );

  expect(await screen.findByText('Payment confirmed')).toBeInTheDocument();
  expect(screen.queryByText('Verified receipts')).not.toBeInTheDocument();
  expect(billingApi.verifyCheckout).toHaveBeenCalledWith('ref_123');
  expect(billingApi.listReceipts).not.toHaveBeenCalled();
});
