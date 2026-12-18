import { render, screen, fireEvent } from '@testing-library/react';
import { financeApi, payrollApi, assetsApi, apApi, arApi } from './api';
import Finance from './components/Finance';

jest.mock('recharts', () => {
  const React = require('react');
  const Pass = ({ children }) => React.createElement('div', null, children);
  const Empty = () => null;
  return {
    ResponsiveContainer: Pass,
    AreaChart: Pass,
    Area: Empty,
    BarChart: Pass,
    Bar: Empty,
    XAxis: Empty,
    YAxis: Empty,
    CartesianGrid: Empty,
    Tooltip: Empty,
    PieChart: Pass,
    Pie: Empty,
    Cell: Empty,
    Legend: Empty,
    RadialBarChart: Pass,
    RadialBar: Empty,
    ComposedChart: Pass,
    Line: Empty,
  };
});

jest.mock('./api', () => ({
  financeApi: {
    getTrialBalance: jest.fn(),
    getAccounts: jest.fn(),
    getJournalEntries: jest.fn(),
    createAccount: jest.fn(),
    updateAccount: jest.fn(),
    deleteAccount: jest.fn(),
    createJournalEntry: jest.fn(),
    postJournalEntry: jest.fn(),
  },
  payrollApi: {
    getRuns: jest.fn(),
    getEmployees: jest.fn(),
    getSummary: jest.fn(),
  },
  assetsApi: { getSummary: jest.fn(), getAssets: jest.fn() },
  apApi: { getDashboard: jest.fn(), getAging: jest.fn() },
  arApi: { getDashboard: jest.fn(), getAging: jest.fn() },
}));

const cash = {
  id: 7,
  code: '1000',
  name: 'Cash',
  account_type: 'Asset',
  description: 'Operating cash',
  is_active: true,
  balance: '15.00',
};

const rent = {
  id: 8,
  code: '6100',
  name: 'Rent',
  account_type: 'Expense',
  description: '',
  is_active: true,
  balance: '0.00',
};

const denied = {
  response: {
    status: 403,
    data: { detail: 'You do not have permission to perform this action.' },
  },
};

function resolveEmpty(fn, data = {}) {
  fn.mockResolvedValue({ data });
}

beforeEach(() => {
  jest.clearAllMocks();
  resolveEmpty(financeApi.getTrialBalance, { accounts: [] });
  resolveEmpty(financeApi.getAccounts, { results: [cash, rent] });
  resolveEmpty(financeApi.getJournalEntries, { results: [] });
  resolveEmpty(payrollApi.getRuns, { results: [] });
  resolveEmpty(payrollApi.getEmployees, { results: [] });
  resolveEmpty(payrollApi.getSummary, {});
  resolveEmpty(assetsApi.getSummary, {});
  resolveEmpty(assetsApi.getAssets, { results: [] });
  resolveEmpty(apApi.getDashboard, {});
  resolveEmpty(apApi.getAging, {});
  resolveEmpty(arApi.getDashboard, {});
  resolveEmpty(arApi.getAging, {});
});

async function openLedger() {
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'General Ledger' }));
  expect(await screen.findByText('Chart of Accounts')).toBeInTheDocument();
  expect(await screen.findByText('Cash')).toBeInTheDocument();
}

function fillAccount({ code, name, type, description }) {
  fireEvent.change(screen.getByLabelText('Account code'), { target: { value: code } });
  fireEvent.change(screen.getByLabelText('Account name'), { target: { value: name } });
  if (type) fireEvent.change(screen.getByLabelText('Account type'), { target: { value: type } });
  if (description !== undefined) {
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: description } });
  }
}

test('creating an account posts the chart fields and refreshes the list', async () => {
  financeApi.createAccount.mockResolvedValue({ data: { id: 20 } });
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Add Account' }));
  fillAccount({ code: ' 6400 ', name: ' Insurance ', type: 'Expense', description: 'Annual cover' });
  financeApi.getAccounts.mockResolvedValue({
    data: {
      results: [
        cash,
        rent,
        { id: 20, code: '6400', name: 'Insurance', account_type: 'Expense', description: 'Annual cover', balance: '0.00' },
      ],
    },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }));

  expect(await screen.findByText('Account 6400 was added.')).toBeInTheDocument();
  expect(await screen.findByText('Insurance')).toBeInTheDocument();
  expect(financeApi.createAccount).toHaveBeenCalledTimes(1);
  expect(financeApi.createAccount).toHaveBeenCalledWith({
    code: '6400',
    name: 'Insurance',
    account_type: 'Expense',
    description: 'Annual cover',
  });
});

test('editing an account keeps its id and refreshes the chart', async () => {
  financeApi.updateAccount.mockResolvedValue({ data: { id: 7 } });
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Edit 1000' }));
  expect(screen.getByLabelText('Account code')).toHaveValue('1000');
  expect(screen.getByLabelText('Account name')).toHaveValue('Cash');
  expect(screen.getByLabelText('Account type')).toHaveValue('Asset');
  expect(screen.getByLabelText('Description')).toHaveValue('Operating cash');
  fireEvent.change(screen.getByLabelText('Account name'), { target: { value: 'Cash on hand' } });
  financeApi.getAccounts.mockResolvedValue({
    data: { results: [{ ...cash, name: 'Cash on hand' }, rent] },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save account' }));

  expect(await screen.findByText('Account 1000 was updated.')).toBeInTheDocument();
  expect(await screen.findByText('Cash on hand')).toBeInTheDocument();
  expect(financeApi.updateAccount).toHaveBeenCalledWith(7, {
    code: '1000',
    name: 'Cash on hand',
    account_type: 'Asset',
    description: 'Operating cash',
  });
});

test('deactivating a non-zero account requires confirmation and leaves the active chart', async () => {
  financeApi.deleteAccount.mockResolvedValue({ data: { detail: 'Account deactivated.' } });
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Deactivate 1000' }));
  expect(financeApi.deleteAccount).not.toHaveBeenCalled();
  expect(screen.getByRole('alertdialog', { name: 'Confirm deactivation' })).toHaveTextContent(
    'historical balance remains on the trial balance'
  );
  financeApi.getAccounts.mockResolvedValue({ data: { results: [rent] } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm deactivation' }));

  expect(await screen.findByText('Account 1000 was deactivated. Posted journals were kept.')).toBeInTheDocument();
  expect(financeApi.deleteAccount).toHaveBeenCalledTimes(1);
  expect(financeApi.deleteAccount).toHaveBeenCalledWith(7);
  expect(screen.queryByText('Cash')).not.toBeInTheDocument();
  expect(screen.getByText('Rent')).toBeInTheDocument();
});

test('cancel leaves the account active', async () => {
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Deactivate 6100' }));
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(financeApi.deleteAccount).not.toHaveBeenCalled();
  expect(screen.getByText('Rent')).toBeInTheDocument();
});

test('a duplicate account code shows the API error and does not refresh', async () => {
  financeApi.createAccount.mockRejectedValue({
    response: { status: 400, data: { code: ['account with this code already exists.'] } },
  });
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Add Account' }));
  fillAccount({ code: '1000', name: 'Second cash', type: 'Asset' });
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('account with this code already exists.');
  expect(financeApi.getAccounts).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Cash')).toBeInTheDocument();
});

test('permission denied responses stay on the chart for create, edit, and deactivate', async () => {
  financeApi.createAccount.mockRejectedValue(denied);
  financeApi.updateAccount.mockRejectedValue(denied);
  financeApi.deleteAccount.mockRejectedValue(denied);
  await openLedger();

  fireEvent.click(screen.getByRole('button', { name: 'Add Account' }));
  fillAccount({ code: '6500', name: 'Travel', type: 'Expense' });
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('You do not have permission to perform this action.');

  fireEvent.click(screen.getByRole('button', { name: 'Edit 1000' }));
  fireEvent.change(screen.getByLabelText('Account name'), { target: { value: 'Blocked' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save account' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('You do not have permission to perform this action.');

  fireEvent.click(screen.getByRole('button', { name: 'Deactivate 1000' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm deactivation' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('You do not have permission to perform this action.');
  expect(screen.getByText('Cash')).toBeInTheDocument();
  expect(financeApi.getAccounts).toHaveBeenCalledTimes(1);
});

test('a second click does not submit the account twice', async () => {
  let resolveCreate;
  financeApi.createAccount.mockImplementation(() => new Promise((resolve) => {
    resolveCreate = resolve;
  }));
  await openLedger();
  fireEvent.click(screen.getByRole('button', { name: 'Add Account' }));
  fillAccount({ code: '6600', name: 'Postage', type: 'Expense' });
  const save = screen.getByRole('button', { name: 'Create account' });
  fireEvent.click(save);
  fireEvent.click(save);

  expect(financeApi.createAccount).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled();
  financeApi.getAccounts.mockResolvedValue({
    data: { results: [cash, rent, { id: 21, code: '6600', name: 'Postage', account_type: 'Expense', balance: '0.00' }] },
  });
  resolveCreate({ data: { id: 21 } });
  expect(await screen.findByText('Account 6600 was added.')).toBeInTheDocument();
});
