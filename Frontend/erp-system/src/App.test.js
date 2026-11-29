import { render, screen } from '@testing-library/react';
import App from './App';

beforeAll(() => {
  if (typeof globalThis.IntersectionObserver !== 'function') {
    globalThis.IntersectionObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

test('shows the public homepage when nobody is signed in', async () => {
  render(<App />);

  expect(screen.getByText('Loading NexaERP...')).toBeInTheDocument();
  expect(
    await screen.findByRole('heading', { level: 1, name: /run your business/i })
  ).toBeInTheDocument();
  expect(screen.queryByText('Loading NexaERP...')).not.toBeInTheDocument();
});
