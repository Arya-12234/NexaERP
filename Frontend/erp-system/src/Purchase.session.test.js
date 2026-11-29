import { render, screen, fireEvent } from '@testing-library/react';
import axios from 'axios';
import Purchase from './components/Purchase';

jest.mock('axios', () => {
  const get = jest.fn();
  const client = {
    get,
    post: jest.fn(),
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
  };
  return { create: () => client, get };
});

jest.mock('recharts', () => {
  const React = require('react');
  const Pass = ({ children }) => React.createElement('div', null, children);
  const Empty = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: Pass,
    Bar: Empty,
    XAxis: Empty,
    YAxis: Empty,
    CartesianGrid: Empty,
    Tooltip: Empty,
    Cell: Empty,
    PieChart: Pass,
    Pie: Empty,
    Legend: Empty,
  };
});

function httpError(status) {
  return { response: { status, data: {} } };
}

beforeEach(() => {
  axios.get.mockReset();
});

test('a 401 from purchase budgets hides budget figures', async () => {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/purchase/budgets')) return Promise.reject(httpError(401));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Budgets' }));

  expect(await screen.findByText(/Budget figures are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Total Budget')).not.toBeInTheDocument();
  expect(screen.queryByText('Total Spent')).not.toBeInTheDocument();
  expect(screen.queryByText('Utilization')).not.toBeInTheDocument();
});

test('a 403 from one budget request hides figures from the other request', async () => {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/purchase/budgets/summary')) {
      return Promise.resolve({ data: { total_budget: 42000, total_spent: 1000, total_remaining: 41000, utilization_pct: 2, by_department: [] } });
    }
    if (path.includes('/purchase/budgets')) return Promise.reject(httpError(403));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Budgets' }));

  expect(await screen.findByText(/do not have access to purchase budgets/i)).toBeInTheDocument();
  expect(screen.queryByText(/42,000/)).not.toBeInTheDocument();
  expect(screen.queryByText('Total Budget')).not.toBeInTheDocument();
});

test('successful budget requests still show the budget totals', async () => {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/purchase/budgets/summary')) {
      return Promise.resolve({
        data: { total_budget: 42000, total_spent: 1000, total_remaining: 41000, utilization_pct: 2, year: 2026, by_department: [] },
      });
    }
    if (path.includes('/purchase/budgets')) {
      return Promise.resolve({ data: { results: [] } });
    }
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Budgets' }));

  expect(await screen.findByText(/42,000/)).toBeInTheDocument();
  expect(screen.getByText('Total Budget')).toBeInTheDocument();
});

test('a 401 from the purchase dashboard hides its figures', async () => {
  axios.get.mockImplementation((url) => {
    if (String(url).includes('/purchase/dashboard')) return Promise.reject(httpError(401));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);

  expect(await screen.findByText(/Purchase figures are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Active Suppliers')).not.toBeInTheDocument();
  expect(screen.queryByText('Total Budget')).not.toBeInTheDocument();
  expect(screen.queryByText('KES 0')).not.toBeInTheDocument();
});

test('suppliers that return 403 do not show supplier spend', async () => {
  axios.get.mockImplementation((url) => {
    if (String(url).includes('/purchase/suppliers')) return Promise.reject(httpError(403));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Suppliers' }));

  expect(await screen.findByText(/do not have access to suppliers/i)).toBeInTheDocument();
  expect(screen.queryByText('Hidden Supplier')).not.toBeInTheDocument();
});

test('a requisition failure can be retried without showing a zero total', async () => {
  let calls = 0;
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (!path.includes('/purchase/requisitions')) return Promise.resolve({ data: {} });
    calls += 1;
    if (calls === 1) return Promise.reject(httpError(500));
    return Promise.resolve({
      data: { results: [{ id: 3, pr_number: 'PRQ-3', status: 'Draft', title: 'Paper', department: 'Ops', priority: 'Low', requested_by: 'Ada', total_amount: 900 }] },
    });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Requisitions' }));

  expect(await screen.findByText('Purchase requisitions could not be loaded.')).toBeInTheDocument();
  expect(screen.queryByText('KES 0')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('PRQ-3')).toBeInTheDocument();
});

test('goods-received notes that return 401 hide received amounts', async () => {
  axios.get.mockImplementation((url) => {
    if (String(url).includes('/purchase/grns')) return Promise.reject(httpError(401));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'GRNs' }));

  expect(await screen.findByText(/Goods-received amounts are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Select a GRN')).not.toBeInTheDocument();
});

test('analytics that return 403 do not render empty spend charts', async () => {
  axios.get.mockImplementation((url) => {
    if (String(url).includes('/purchase/analytics')) return Promise.reject(httpError(403));
    return Promise.resolve({ data: {} });
  });
  render(<Purchase />);
  fireEvent.click(screen.getByRole('button', { name: 'Analytics' }));

  expect(await screen.findByText(/do not have access to purchase analytics/i)).toBeInTheDocument();
  expect(screen.queryByText('Top 10 Suppliers by Spend')).not.toBeInTheDocument();
});
