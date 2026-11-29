import { render, screen, fireEvent } from '@testing-library/react';
import axios from 'axios';
import Inventory from './components/Inventory';

jest.mock('axios', () => {
  const get = jest.fn();
  const client = {
    get,
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
  };
  return {
    create: () => client,
    get,
  };
});

const widget = {
  id: 1,
  sku: 'SKU-1',
  name: 'Widget',
  category_name: 'Hardware',
  product_type: 'Goods',
  total_stock: 4,
  unit_of_measure: 'Piece',
  cost_price: 80,
  valuation_method: 'WAC',
  is_out_of_stock: false,
  is_below_reorder_point: false,
};

function httpError(status) {
  return { response: { status, data: {} } };
}

beforeEach(() => {
  axios.get.mockReset();
});

test('Inventory shows a session message when dashboard requests return 401', async () => {
  axios.get.mockRejectedValue(httpError(401));
  render(<Inventory />);

  expect(await screen.findByText('Your session expired')).toBeInTheDocument();
  expect(screen.getByText(/Inventory figures are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Total Products')).not.toBeInTheDocument();
  expect(screen.queryByText('Inventory Value')).not.toBeInTheDocument();
});

test('a failed product request hides product, warehouse, and category records', async () => {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/inventory/dashboard/')) {
      return Promise.resolve({ data: { total_products: 1, low_stock_products: [], out_of_stock_products: [] } });
    }
    if (path.includes('/inventory/products/')) return Promise.resolve({ data: { results: [widget] } });
    if (path.includes('/inventory/categories/')) return Promise.reject(httpError(403));
    return Promise.resolve({ data: { results: [] } });
  });
  render(<Inventory />);
  expect(await screen.findByText('Total Products')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));

  expect(await screen.findByText('Access is restricted')).toBeInTheDocument();
  expect(screen.getByText(/do not have access to products, warehouses, or categories/i)).toBeInTheDocument();
  expect(screen.queryByText('Widget')).not.toBeInTheDocument();
  expect(screen.queryByText('SKU-1')).not.toBeInTheDocument();
});

test('product requests that return 401 show the session message instead of product records', async () => {
  axios.get.mockRejectedValue(httpError(401));
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));

  expect(await screen.findByText(/Product, warehouse, and category records are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Widget')).not.toBeInTheDocument();
  expect(screen.queryByText('No products found.')).not.toBeInTheDocument();
});

test('successful product requests still show the product list', async () => {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/inventory/products/')) return Promise.resolve({ data: { results: [widget] } });
    if (path.includes('/inventory/categories/')) return Promise.resolve({ data: { results: [{ id: 2, name: 'Hardware' }] } });
    if (path.includes('/inventory/dashboard/')) {
      return Promise.resolve({ data: { total_products: 1, low_stock_products: [], out_of_stock_products: [] } });
    }
    return Promise.resolve({ data: { results: [] } });
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));

  expect(await screen.findByText('Widget')).toBeInTheDocument();
  expect(screen.getByText('SKU-1')).toBeInTheDocument();
});

function respond(handlers) {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    const match = Object.keys(handlers).find((part) => path.includes(part));
    if (!match) return Promise.resolve({ data: { results: [] } });
    return handlers[match](path);
  });
}

test('purchase orders that return 401 hide order amounts', async () => {
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/pos/': () => Promise.reject(httpError(401)),
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Purchase Orders' }));

  expect(await screen.findByText(/Purchase order amounts are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('No purchase orders.')).not.toBeInTheDocument();
  expect(screen.queryByText('Select a PO')).not.toBeInTheDocument();
});

test('stock movements that return 403 do not show an empty movement table', async () => {
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/movements/': () => Promise.reject(httpError(403)),
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Movements' }));

  expect(await screen.findByText(/do not have access to stock movements/i)).toBeInTheDocument();
  expect(screen.queryByText('Stock Movement History')).not.toBeInTheDocument();
});

test('a valuation failure offers retry and does not show zero values', async () => {
  let calls = 0;
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/valuation/': () => {
      calls += 1;
      if (calls === 1) return Promise.reject(httpError(500));
      return Promise.resolve({ data: { total_wac_value: 1500, total_fifo_value: 1600, products: [] } });
    },
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Valuation' }));

  expect(await screen.findByText('Stock valuation could not be loaded.')).toBeInTheDocument();
  expect(screen.queryByText('Total WAC Value')).not.toBeInTheDocument();
  expect(screen.queryByText('KES 0')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Total WAC Value')).toBeInTheDocument();
});

test('reorder alerts that return 401 hide the alert counts', async () => {
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/reorder-alerts/': () => Promise.reject(httpError(401)),
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Reorder Alerts' }));

  expect(await screen.findByText(/Reorder figures are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Critical — Out of Stock')).not.toBeInTheDocument();
});

test('opening a product that returns 401 hides the product list', async () => {
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/products/': (path) => (
      /\/inventory\/products\/\d+\//.test(path)
        ? Promise.reject(httpError(401))
        : Promise.resolve({ data: { results: [widget] } })
    ),
    '/inventory/categories/': () => Promise.resolve({ data: { results: [] } }),
    '/inventory/warehouses/': () => Promise.resolve({ data: { results: [] } }),
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));
  fireEvent.click(await screen.findByText('Widget'));

  expect(await screen.findByText(/Product, warehouse, and category records are hidden/i)).toBeInTheDocument();
  expect(screen.queryByText('Widget')).not.toBeInTheDocument();
  expect(screen.queryByText('Cost Price')).not.toBeInTheDocument();
});

test('opening a product that returns 403 keeps the list and hides the product figures', async () => {
  respond({
    '/inventory/dashboard/': () => Promise.resolve({ data: { low_stock_products: [], out_of_stock_products: [] } }),
    '/inventory/products/': (path) => (
      /\/inventory\/products\/\d+\//.test(path)
        ? Promise.reject(httpError(403))
        : Promise.resolve({ data: { results: [widget] } })
    ),
    '/inventory/categories/': () => Promise.resolve({ data: { results: [] } }),
    '/inventory/warehouses/': () => Promise.resolve({ data: { results: [] } }),
  });
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));
  fireEvent.click(await screen.findByText('Widget'));

  expect(await screen.findByText(/do not have access to this product/i)).toBeInTheDocument();
  expect(screen.getByText('Widget')).toBeInTheDocument();
  expect(screen.queryByText('Cost Price')).not.toBeInTheDocument();
  expect(screen.queryByText('Stock Value')).not.toBeInTheDocument();
});
