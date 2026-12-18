import { render, screen, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Dashboard from './components/Dashboard';
import Home from './components/Home';

jest.mock('recharts', () => {
  const React = require('react');
  const Pass = ({ children }) => React.createElement('div', null, children);
  const Empty = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: Pass,
    Bar: Empty,
    Cell: Empty,
    Tooltip: Empty,
    PieChart: Pass,
    Pie: Empty,
    CartesianGrid: Empty,
    XAxis: Empty,
    YAxis: Empty,
  };
});

jest.mock('axios', () => ({
  create: () => ({
    get: () => Promise.resolve({ data: {} }),
    interceptors: {
      request: { use() {} },
      response: { use() {} },
    },
  }),
  post: () => Promise.resolve({ data: {} }),
}));

jest.mock('./api', () => ({
  billingApi: {
    listReceipts: () => Promise.resolve({ data: [] }),
    verifyCheckout: () => Promise.resolve({ data: {} }),
    downloadReceipt: () => Promise.resolve(),
  },
}));

let mockPermissions = [
  'Finance.view_account',
  'Payroll.view_payrollrun',
  'Inventory.view_product',
  'Orders.view_salesorder',
  'Purchase.view_supplier',
  'Finance.view_executive_summary',
];

jest.mock('./erpAuth', () => ({
  attachAuth() {},
  endApiSession() {},
  getAuthState: () => ({ permissions: mockPermissions }),
  reloadAccountPermissions() {},
  subscribeAuth(listener) {
    listener({ authState: 'ready', permissions: mockPermissions });
    return () => {};
  },
  moduleIsVisible(id, granted) {
    if (id === 'dashboard' || id === 'support' || id === 'settings') return true;
    const prefixes = {
      finance: ['Finance.', 'Payroll.', 'AP.', 'AR.', 'Assets.'],
      inventory: ['Inventory.'],
      orders: ['Orders.'],
      purchase: ['Purchase.'],
      reporting: ['Finance.view_executive_summary'],
    };
    const keys = prefixes[id];
    if (!keys || !Array.isArray(granted)) return false;
    return granted.some((permission) => keys.some((key) => (
      key.endsWith('.') ? permission.startsWith(key) : permission === key
    )));
  },
}));

jest.mock('./components/Finance', () => () => (
  <div>
    <h2>Finance workspace</h2>
    <p>HR and Payroll</p>
  </div>
));
jest.mock('./components/Inventory', () => () => <h2>Inventory workspace</h2>);
jest.mock('./components/Orders', () => () => <h2>Orders workspace</h2>);
jest.mock('./components/Purchase', () => () => <h2>Purchase workspace</h2>);
jest.mock('./components/Reporting', () => () => <h2>Reporting workspace</h2>);
jest.mock('./components/Support', () => () => <h2>Support workspace</h2>);
jest.mock('./components/Settings', () => () => <h2>Settings workspace</h2>);
jest.mock('./components/SubscriptionSummary', () => () => null);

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
  mockPermissions = [
    'Finance.view_account',
    'Payroll.view_payrollrun',
    'Inventory.view_product',
    'Orders.view_salesorder',
    'Purchase.view_supplier',
    'Finance.view_executive_summary',
  ];
});

function renderModules() {
  render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<Dashboard userEmail="winnie@example.com" />} />
        <Route path="/home" element={<h1>Home dashboard</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}

function openModule(label) {
  const nav = screen.getByRole('navigation', { name: 'Application' });
  fireEvent.click(within(nav).getByText(label));
}

test.each([
  ['Finance', 'HR and Payroll'],
  ['Inventory', 'Inventory workspace'],
  ['Support', 'Support workspace'],
  ['Orders', 'Orders workspace'],
  ['Purchase', 'Purchase workspace'],
])('Home opens /home from %s', (label, marker) => {
  renderModules();
  const nav = screen.getByRole('navigation', { name: 'Application' });
  const home = within(nav).getByRole('link', { name: 'Home' });
  expect(home).toHaveAttribute('href', '/home');
  expect(home).not.toHaveAttribute('aria-current', 'page');
  expect(document.body.innerHTML).toContain('@media (max-width: 800px)');
  openModule(label);
  expect(screen.getByText(marker)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('link', { name: 'Home' }));
  expect(screen.getByRole('heading', { name: 'Home dashboard' })).toBeInTheDocument();
});

test('Home stays available when module permissions hide Finance and Inventory', () => {
  mockPermissions = [];
  renderModules();
  const nav = screen.getByRole('navigation', { name: 'Application' });
  expect(within(nav).getByRole('link', { name: 'Home' })).toBeInTheDocument();
  expect(within(nav).queryByText('Finance')).not.toBeInTheDocument();
  expect(within(nav).queryByText('Inventory')).not.toBeInTheDocument();
  fireEvent.click(within(nav).getByRole('link', { name: 'Home' }));
  expect(screen.getByRole('heading', { name: 'Home dashboard' })).toBeInTheDocument();
});

test('the signed-in Home link is highlighted on /home', async () => {
  render(
    <MemoryRouter initialEntries={['/home']}>
      <Routes>
        <Route path="/home" element={<Home signedIn sessionPending={false} />} />
      </Routes>
    </MemoryRouter>,
  );
  const home = await screen.findByRole('link', { name: 'Home' });
  expect(home).toHaveAttribute('href', '/home');
  expect(home).toHaveAttribute('aria-current', 'page');
});
