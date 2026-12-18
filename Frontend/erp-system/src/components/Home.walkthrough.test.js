import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Home from './Home';

jest.mock('axios', () => ({ post: jest.fn() }));
jest.mock('../api', () => ({ billingApi: { startCheckout: jest.fn() } }));
jest.mock('../erpAuth', () => ({ endApiSession: jest.fn() }));
jest.mock('./BillingConfirmation', () => () => null);

beforeAll(() => {
  if (typeof globalThis.IntersectionObserver !== 'function') {
    globalThis.IntersectionObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

function renderHome() {
  return render(
    <MemoryRouter>
      <Home />
    </MemoryRouter>,
  );
}

function follows(earlier, later) {
  return Boolean(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
}

const MODULE_NAMES = [
  'Finance & GL',
  'HR & Payroll',
  'Inventory',
  'Orders',
  'Purchase',
  'Reporting',
  'Fixed Assets',
  'Support',
  'Settings & Users',
];

test('pricing appears before all nine modules, then the walkthrough and reviews', () => {
  renderHome();
  const features = document.getElementById('features');
  const stats = screen.getByRole('heading', { name: /thrive/i });
  const pricing = document.getElementById('pricing');
  const modules = document.getElementById('modules');
  const how = document.getElementById('how-it-works');
  const reviews = document.getElementById('testimonials');
  const faq = document.getElementById('faq');
  const contact = document.getElementById('contact');
  expect(follows(features, stats)).toBe(true);
  expect(follows(stats, pricing)).toBe(true);
  expect(follows(pricing, modules)).toBe(true);
  expect(follows(modules, how)).toBe(true);
  expect(follows(how, reviews)).toBe(true);
  expect(follows(reviews, faq)).toBe(true);
  expect(follows(faq, contact)).toBe(true);
  expect(document.querySelectorAll('#pricing')).toHaveLength(1);
  expect(document.querySelectorAll('#modules')).toHaveLength(1);
  const moduleList = within(modules);
  MODULE_NAMES.forEach((name) => {
    expect(follows(pricing, moduleList.getByText(name))).toBe(true);
  });
  expect(screen.getByRole('heading', { name: /see how nexaerp works/i })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /simple pricing/i })).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: 'Subscribe' })).toHaveLength(2);
});

test('the walkthrough moves through all four stages', () => {
  renderHome();
  expect(screen.getByRole('tab', { name: /manage your business/i })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByText('Demonstration data')).toBeInTheDocument();
  expect(screen.getByText(/step 1 of 4/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(screen.getByRole('tab', { name: /manage daily operations/i })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByText('Procurement')).toBeInTheDocument();
  expect(screen.getByText(/step 2 of 4/i)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('tab', { name: /control your finances/i }));
  expect(screen.getByText('Accounts receivable')).toBeInTheDocument();
  expect(screen.getByText(/journal, balanced/i)).toBeInTheDocument();
  expect(screen.getByText(/step 3 of 4/i)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(screen.getByRole('tab', { name: /manage people and performance/i })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByText('Executive summary')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
  expect(screen.getByRole('tab', { name: /control your finances/i })).toHaveAttribute('aria-selected', 'true');
});

test('the review bar switches excerpts and submits a review from a compact modal', () => {
  renderHome();
  const strip = document.getElementById('testimonials');
  expect(screen.getByRole('heading', { name: 'Loved using NexaERP?' })).toBeInTheDocument();
  expect(strip.querySelector('img')).toBeNull();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  ['Amina Wanjiku', 'Daniel Omondi', 'Fatuma Hassan'].forEach((name) => {
    expect(strip).toHaveTextContent(name);
  });
  expect(screen.getByText('NexaERP replaced three systems we were using.')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /Daniel Omondi/i }));
  expect(screen.getByText(/Real-time stock levels across Nairobi, Mombasa, and Kisumu/)).toBeInTheDocument();
  expect(screen.getByText('Operations Manager, Delta Supplies Ltd')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: '+ Leave a review' }));
  const dialog = screen.getByRole('dialog', { name: 'Leave a review' });
  fireEvent.change(screen.getByLabelText('Your Name *'), { target: { value: 'Winnie' } });
  fireEvent.change(screen.getByLabelText('Your Review *'), { target: { value: 'Payroll is much faster.' } });
  const alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
  fireEvent.click(screen.getByRole('button', { name: 'Submit Review' }));
  expect(alertSpy).toHaveBeenCalledWith('Please add your name, a star rating, and your review.');
  alertSpy.mockRestore();

  fireEvent.click(screen.getByRole('button', { name: '5 stars' }));
  fireEvent.click(screen.getByRole('button', { name: 'Submit Review' }));
  expect(screen.getByRole('status')).toHaveTextContent('Thank you! Your review has been submitted.');

  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(dialog).not.toBeInTheDocument();
});
