import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import axios from 'axios';
import Inventory from './components/Inventory';

jest.mock('axios', () => {
  const get = jest.fn();
  const post = jest.fn();
  const client = {
    get,
    post,
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
  };
  return {
    create: () => client,
    get,
    post,
  };
});

const categories = {
  count: 2,
  next: null,
  previous: null,
  results: [
    { id: 4, name: 'Hardware', description: '', parent: null, product_count: 0 },
    { id: 9, name: 'Packaging', description: '', parent: null, product_count: 1 },
  ],
};

function control(label) {
  return screen.getByText(label).parentElement.querySelector('input, select');
}

function respond(categoryPayload) {
  axios.get.mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/inventory/categories/')) return Promise.resolve({ data: categoryPayload });
    if (path.includes('/inventory/products/')) return Promise.resolve({ data: { results: [] } });
    if (path.includes('/inventory/warehouses/')) return Promise.resolve({ data: { results: [] } });
    if (path.includes('/inventory/dashboard/')) {
      return Promise.resolve({ data: { total_products: 0, low_stock_products: [], out_of_stock_products: [] } });
    }
    return Promise.resolve({ data: { results: [] } });
  });
}

async function openProductForm(categoryPayload = categories) {
  respond(categoryPayload);
  render(<Inventory />);
  fireEvent.click(screen.getByRole('button', { name: 'Products' }));
  fireEvent.click(await screen.findByRole('button', { name: /new product/i }));
  expect(await screen.findByText('Add New Product')).toBeInTheDocument();
}

beforeEach(() => {
  axios.get.mockReset();
  axios.post.mockReset();
});

test('category ids and names from the paginated response become options', async () => {
  await openProductForm();
  const category = control('Category *');
  expect(screen.getByRole('option', { name: 'Hardware' })).toHaveValue('4');
  expect(screen.getByRole('option', { name: 'Packaging' })).toHaveValue('9');
  expect(category).toHaveValue('');
});

test('a raw category array is mapped the same way', async () => {
  await openProductForm(categories.results);
  expect(screen.getByRole('option', { name: 'Hardware' })).toHaveValue('4');
});

test('selecting a category stores its id and a complete form is accepted', async () => {
  axios.post.mockResolvedValue({ data: { id: 15 } });
  await openProductForm();
  fireEvent.change(control('SKU *'), { target: { value: 'SKU-0100' } });
  fireEvent.change(control('Product Name *'), { target: { value: 'Dell Latitude Laptop' } });
  fireEvent.change(control('Category *'), { target: { value: '4' } });
  fireEvent.change(control('Cost Price (KES) *'), { target: { value: '1250' } });

  expect(control('SKU *')).toHaveValue('SKU-0100');
  expect(control('Product Name *')).toHaveValue('Dell Latitude Laptop');
  expect(control('Category *')).toHaveValue('4');
  expect(control('Cost Price (KES) *')).toHaveValue(1250);

  fireEvent.click(screen.getByRole('button', { name: 'Save Product' }));

  await waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1));
  expect(axios.post).toHaveBeenCalledWith('/inventory/products/', expect.objectContaining({
    sku: 'SKU-0100',
    name: 'Dell Latitude Laptop',
    category: 4,
    cost_price: 1250,
  }));
  expect(screen.queryByText(/required/i)).not.toBeInTheDocument();
  expect(await screen.findByText('Product created successfully.')).toBeInTheDocument();
});

test('filled sku, name, and cost are kept when only category is missing', async () => {
  await openProductForm();
  fireEvent.change(control('SKU *'), { target: { value: 'SKU-0100' } });
  fireEvent.change(control('Product Name *'), { target: { value: 'Dell Latitude Laptop' } });
  fireEvent.change(control('Cost Price (KES) *'), { target: { value: '1250' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Product' }));

  expect(await screen.findByText('Category is required.')).toBeInTheDocument();
  expect(screen.queryByText(/SKU, Name, Category and Cost Price are required/i)).not.toBeInTheDocument();
  expect(control('SKU *')).toHaveValue('SKU-0100');
  expect(control('Product Name *')).toHaveValue('Dell Latitude Laptop');
  expect(control('Cost Price (KES) *')).toHaveValue(1250);
  expect(axios.post).not.toHaveBeenCalled();
});

test('an empty category response does not invent a selectable category', async () => {
  await openProductForm({ count: 0, next: null, previous: null, results: [] });
  const category = control('Category *');
  expect(screen.getByRole('option', { name: 'No categories available' })).toBeInTheDocument();
  expect(screen.queryByRole('option', { name: 'Hardware' })).not.toBeInTheDocument();
  expect(category).toHaveValue('');
});
