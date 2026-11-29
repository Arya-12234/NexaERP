import { render, screen, fireEvent } from '@testing-library/react';
import { assetsApi, payrollApi, apApi, arApi } from './api';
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
  financeApi: { getTrialBalance: jest.fn(), getAccounts: jest.fn(), getJournalEntries: jest.fn() },
  payrollApi: {
    getRuns: jest.fn(),
    getEmployees: jest.fn(),
    getSummary: jest.fn(),
    getPayslips: jest.fn(),
    getRun: jest.fn(),
    calculateRun: jest.fn(),
  },
  assetsApi: {
    getSummary: jest.fn(),
    getAssets: jest.fn(),
    getSchedule: jest.fn(),
    getMaintenance: jest.fn(),
    getAsset: jest.fn(),
    depreciateOne: jest.fn(),
    depreciateAll: jest.fn(),
  },
  apApi: {
    getDashboard: jest.fn(),
    getAging: jest.fn(),
    getVendors: jest.fn(),
    getBills: jest.fn(),
    getBill: jest.fn(),
  },
  arApi: {
    getDashboard: jest.fn(),
    getAging: jest.fn(),
    getCustomers: jest.fn(),
    getInvoices: jest.fn(),
    getInvoice: jest.fn(),
  },
}));

function httpError(status) {
  return { response: { status, data: {} } };
}

function resolveEmpty(fn, data = {}) {
  fn.mockResolvedValue({ data });
}

beforeEach(() => {
  jest.clearAllMocks();
  resolveEmpty(require('./api').financeApi.getTrialBalance, { accounts: [] });
  resolveEmpty(payrollApi.getRuns, { results: [] });
  resolveEmpty(payrollApi.getEmployees, { results: [] });
  resolveEmpty(assetsApi.getSummary, {});
  resolveEmpty(assetsApi.getAssets, { results: [] });
  resolveEmpty(apApi.getDashboard, {});
  resolveEmpty(apApi.getAging, {});
  resolveEmpty(apApi.getVendors, { results: [] });
  resolveEmpty(apApi.getBills, { results: [] });
  resolveEmpty(arApi.getDashboard, {});
  resolveEmpty(arApi.getAging, {});
  resolveEmpty(arApi.getCustomers, { results: [] });
  resolveEmpty(arApi.getInvoices, { results: [] });
});

const forklift = {
  id: 3,
  asset_number: 'AST-3',
  name: 'Forklift',
  status: 'Active',
  category_name: 'Plant',
  depreciation_method: 'SL',
  book_value: 40,
  depreciation_percentage: 10,
};

test('a 401 from the asset list hides asset values', async () => {
  assetsApi.getSummary.mockRejectedValue(httpError(401));
  assetsApi.getAssets.mockRejectedValue(httpError(401));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Fixed Assets' }));

  expect(await screen.findByText('Your session expired')).toBeInTheDocument();
  expect(screen.getByText(/Asset values, schedules, and maintenance records are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Net Book Value')).not.toBeInTheDocument();
  expect(screen.queryByText('Forklift')).not.toBeInTheDocument();
});

test('a 403 from the asset schedule hides maintenance returned by the other request', async () => {
  assetsApi.getSummary.mockResolvedValue({
    data: { active_assets: 1, total_cost: 100, total_book_value: 40, depreciation_ratio: 60 },
  });
  assetsApi.getAssets.mockResolvedValue({ data: { results: [forklift] } });
  assetsApi.getSchedule.mockRejectedValue(httpError(403));
  assetsApi.getMaintenance.mockResolvedValue({
    data: { results: [{ date: '2026-01-01', maintenance_type: 'Preventive', description: 'Oil', cost: 12345, vendor: 'Hidden Vendor' }] },
  });
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Fixed Assets' }));
  fireEvent.click(await screen.findByText('Forklift'));

  expect(await screen.findByText(/do not have access to the depreciation schedule or maintenance records/i)).toBeInTheDocument();
  expect(screen.queryByText('Hidden Vendor')).not.toBeInTheDocument();
  expect(screen.queryByText('Depreciation Schedule (1 periods remaining)')).not.toBeInTheDocument();
  expect(screen.getByText('Forklift')).toBeInTheDocument();
});

test('a 401 from accounts payable hides payable balances', async () => {
  apApi.getDashboard.mockRejectedValue(httpError(401));
  apApi.getAging.mockRejectedValue(httpError(401));
  apApi.getVendors.mockRejectedValue(httpError(401));
  apApi.getBills.mockRejectedValue(httpError(401));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'AP' }));

  expect(await screen.findByText(/Payable balances are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Total Payable')).not.toBeInTheDocument();
  expect(screen.queryByText('No bills found.')).not.toBeInTheDocument();
});

test('a 403 from accounts receivable hides receivable balances', async () => {
  arApi.getDashboard.mockRejectedValue(httpError(403));
  arApi.getAging.mockResolvedValue({ data: { buckets: {}, grand_total: 5000 } });
  arApi.getCustomers.mockResolvedValue({ data: { results: [{ id: 1, name: 'Hidden Customer' }] } });
  arApi.getInvoices.mockResolvedValue({ data: { results: [] } });
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'AR' }));

  expect(await screen.findByText(/do not have access to accounts receivable/i)).toBeInTheDocument();
  expect(screen.queryByText('Total Receivable')).not.toBeInTheDocument();
  expect(screen.queryByText('Hidden Customer')).not.toBeInTheDocument();
  expect(screen.queryByText(/5,000/)).not.toBeInTheDocument();
});

test('a 403 from payslips hides a summary returned by the other request', async () => {
  payrollApi.getRuns.mockResolvedValue({
    data: { results: [{ id: 7, reference: 'PR-7', status: 'Submitted', period_label: 'Oct 2026' }] },
  });
  payrollApi.getSummary.mockResolvedValue({ data: { total_gross: 999999 } });
  payrollApi.getPayslips.mockRejectedValue(httpError(403));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Payroll' }));
  fireEvent.click(await screen.findByText('PR-7'));

  expect(await screen.findByText(/do not have access to payroll summaries or payslips/i)).toBeInTheDocument();
  expect(screen.queryByText(/999,999/)).not.toBeInTheDocument();
  expect(screen.queryByText('Total Gross')).not.toBeInTheDocument();
  expect(screen.getByText('PR-7')).toBeInTheDocument();
});

test('a 401 while refreshing payslips after an action leaves the payroll screen', async () => {
  payrollApi.getRuns.mockResolvedValue({
    data: { results: [{ id: 8, reference: 'PR-8', status: 'Draft', period_label: 'Nov 2026' }] },
  });
  payrollApi.calculateRun.mockResolvedValue({ data: { detail: 'Calculated.' } });
  payrollApi.getRun.mockResolvedValue({
    data: { id: 8, reference: 'PR-8', status: 'Submitted', period_label: 'Nov 2026' },
  });
  payrollApi.getSummary.mockResolvedValue({ data: { total_gross: 888888 } });
  payrollApi.getPayslips.mockRejectedValue(httpError(401));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Payroll' }));
  fireEvent.click(await screen.findByText('PR-8'));
  fireEvent.click(await screen.findByRole('button', { name: 'Calculate Payslips' }));

  expect(await screen.findByText(/Payroll runs and employee records are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText(/888,888/)).not.toBeInTheDocument();
  expect(screen.queryByText('PR-8')).not.toBeInTheDocument();
});

const bill = {
  id: 4,
  bill_number: 'BILL-4',
  status: 'Draft',
  vendor_name: 'Acme',
  due_date: '2026-11-01',
  balance_due: 2500,
  is_overdue: false,
};

test('opening a bill that returns 401 hides payable figures', async () => {
  apApi.getBills.mockResolvedValue({ data: { results: [bill] } });
  apApi.getBill.mockRejectedValue(httpError(401));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'AP' }));
  fireEvent.click(await screen.findByText('BILL-4'));

  expect(await screen.findByText(/Payable balances are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('BILL-4')).not.toBeInTheDocument();
  expect(screen.queryByText('Total Payable')).not.toBeInTheDocument();
  expect(screen.queryByText('Subtotal')).not.toBeInTheDocument();
});

test('opening an invoice that returns 403 hides the invoice figures and keeps the list', async () => {
  arApi.getInvoices.mockResolvedValue({
    data: { results: [{ id: 9, invoice_number: 'INV-9', status: 'Draft', customer_name: 'Northwind', due_date: '2026-11-02', balance_due: 80, is_overdue: false }] },
  });
  arApi.getInvoice.mockRejectedValue(httpError(403));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'AR' }));
  fireEvent.click(await screen.findByText('INV-9'));

  expect(await screen.findByText(/do not have access to this invoice/i)).toBeInTheDocument();
  expect(screen.getByText('INV-9')).toBeInTheDocument();
  expect(screen.queryByText('Subtotal')).not.toBeInTheDocument();
});

test('a 401 from employees hides a payroll run returned by the other request', async () => {
  payrollApi.getRuns.mockResolvedValue({
    data: { results: [{ id: 9, reference: 'PR-9', status: 'Draft', period_label: 'Dec 2026' }] },
  });
  payrollApi.getEmployees.mockRejectedValue(httpError(401));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Payroll' }));

  expect(await screen.findByText(/Payroll runs and employee records are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('PR-9')).not.toBeInTheDocument();
  expect(screen.queryByText('Active Employees')).not.toBeInTheDocument();
});

test('a restricted payroll-run request keeps a successful employee count', async () => {
  payrollApi.getRuns.mockRejectedValue(httpError(403));
  payrollApi.getEmployees.mockResolvedValue({ data: { results: [{ id: 1, name: 'Ada Lovelace' }] } });
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Payroll' }));

  expect(await screen.findByText('You do not have access to payroll runs.')).toBeInTheDocument();
  expect(screen.queryByText('You do not have access to employee records.')).not.toBeInTheDocument();
  expect(screen.getByText('Active Employees').nextSibling).toHaveTextContent('1');
  expect(screen.queryByText('Latest Status')).not.toBeInTheDocument();
  expect(screen.queryByText('No runs yet.')).not.toBeInTheDocument();
  expect(screen.queryByText('Ada Lovelace')).not.toBeInTheDocument();
});

test('a failed employee request keeps a successful payroll run and offers retry', async () => {
  payrollApi.getRuns.mockResolvedValue({
    data: { results: [{ id: 10, reference: 'PR-10', status: 'Draft', period_label: 'Jan 2027' }] },
  });
  payrollApi.getEmployees.mockRejectedValue(httpError(500));
  render(<Finance />);
  fireEvent.click(screen.getByRole('button', { name: 'Payroll' }));

  expect(await screen.findByText('Employee records could not be loaded.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  expect(screen.getByText('PR-10')).toBeInTheDocument();
  expect(screen.queryByText('Active Employees')).not.toBeInTheDocument();
  expect(screen.queryByText('You do not have access to payroll runs.')).not.toBeInTheDocument();
});
