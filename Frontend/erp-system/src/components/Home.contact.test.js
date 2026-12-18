import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import axios from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { API_ROOT } from '../apiBase';
import Home from './Home';

jest.mock('axios', () => ({
  post: jest.fn(),
}));

jest.mock('../api', () => ({
  billingApi: { startCheckout: jest.fn() },
}));

jest.mock('../erpAuth', () => ({
  endApiSession: jest.fn(),
}));

jest.mock('./BillingConfirmation', () => () => null);

function renderHome() {
  return render(
    <MemoryRouter>
      <Home />
    </MemoryRouter>,
  );
}

function fillMessage() {
  fireEvent.change(screen.getByLabelText(/First Name/i), { target: { value: 'Jane' } });
  fireEvent.change(screen.getByLabelText(/Last Name/i), { target: { value: 'Kariuki' } });
  fireEvent.change(screen.getByLabelText(/^Email/i), { target: { value: 'jane@company.com' } });
  fireEvent.change(screen.getByLabelText('Company *'), { target: { value: 'Acme Ltd' } });
  fireEvent.change(screen.getByLabelText(/I'm interested in/i), { target: { value: 'Product Demo' } });
  fireEvent.change(screen.getByLabelText(/^Message/i), { target: { value: 'We need payroll and inventory.' } });
}

describe('contact form', () => {
  beforeAll(() => {
    global.IntersectionObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  });

  beforeEach(() => {
    axios.post.mockReset();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  test('phone, WhatsApp, and email cards are clickable', () => {
    renderHome();
    const phone = screen.getByRole('link', { name: /call us/i });
    expect(phone).toHaveAttribute('href', 'tel:+254793595836');
    expect(phone).toHaveTextContent('+254793595836');
    expect(phone).toHaveStyle({ cursor: 'pointer' });
    fireEvent.mouseEnter(phone);
    expect(phone).toHaveStyle({ background: 'rgb(250, 247, 242)' });
    fireEvent.mouseLeave(phone);

    const whatsapp = screen.getByRole('link', { name: /whatsapp/i });
    expect(whatsapp).toHaveAttribute('href', 'https://wa.me/254793595836');
    expect(whatsapp).toHaveAttribute('target', '_blank');
    expect(whatsapp).toHaveAttribute('rel', 'noopener noreferrer');
    expect(whatsapp).toHaveStyle({ cursor: 'pointer' });

    const email = screen.getByRole('link', { name: /email us/i });
    expect(email).toHaveAttribute('href', 'mailto:nexaerp.contact@gmail.com');
    expect(email).toHaveTextContent('nexaerp.contact@gmail.com');

    expect(screen.queryByText(/westlands/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/\+254 700 000 000/)).not.toBeInTheDocument();
  });

  test('fields are editable and empty input is not submitted', () => {
    renderHome();
    const firstName = screen.getByLabelText(/First Name/i);
    const email = screen.getByLabelText(/^Email/i);
    const phone = screen.getByLabelText(/^Phone/i);
    const message = screen.getByLabelText(/^Message/i);
    expect(firstName).not.toBeDisabled();
    expect(email).not.toBeDisabled();
    expect(phone).not.toBeDisabled();
    expect(screen.getByLabelText(/Last Name/i)).not.toBeDisabled();
    expect(screen.getByLabelText('Company *')).not.toBeDisabled();
    expect(screen.getByLabelText(/I'm interested in/i)).not.toBeDisabled();
    expect(message).not.toBeDisabled();

    fireEvent.change(firstName, { target: { value: 'Jane' } });
    expect(firstName).toHaveValue('Jane');
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    expect(axios.post).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your last name.');
    expect(firstName).toHaveValue('Jane');
    expect(phone).toHaveValue('');
  });

  test('a delivered message shows success and uses the public client', async () => {
    axios.post.mockResolvedValueOnce({ status: 200, data: { status: 'sent' } });
    renderHome();
    fillMessage();
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Your message was sent successfully. Thank you for contacting NexaERP!',
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/First Name/i)).toHaveValue('');
    expect(screen.getByLabelText(/^Message/i)).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(axios.post).toHaveBeenCalledWith(
      `${API_ROOT}/contact/`,
      {
        first_name: 'Jane',
        last_name: 'Kariuki',
        email: 'jane@company.com',
        phone: '',
        company: 'Acme Ltd',
        interest: 'Product Demo',
        message: 'We need payroll and inventory.',
        company_website: '',
      },
      { timeout: 15000 },
    );
    expect(axios.post.mock.calls[0][2].headers).toBeUndefined();
  });

  test('a delivery failure keeps the entered message', async () => {
    axios.post.mockRejectedValueOnce({
      response: {
        status: 503,
        data: { detail: 'Your message was not sent. Email delivery is not available.' },
      },
    });
    renderHome();
    fillMessage();
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Your message was not sent. Email delivery is not available.');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/First Name/i)).toHaveValue('Jane');
    expect(screen.getByLabelText(/^Message/i)).toHaveValue('We need payroll and inventory.');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled());
  });

  test('a request in progress cannot be submitted twice', () => {
    let resolvePost;
    axios.post.mockReturnValue(new Promise((resolve) => {
      resolvePost = resolve;
    }));
    renderHome();
    fillMessage();
    const form = screen.getByRole('button', { name: 'Send message' }).closest('form');
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Sending...' })).toBeDisabled();
    return act(async () => {
      resolvePost({ status: 200, data: { status: 'sent' } });
    });
  });

  test('the success message fades after five seconds', async () => {
    jest.useFakeTimers();
    axios.post.mockResolvedValueOnce({ status: 200, data: { status: 'sent' } });
    renderHome();
    fillMessage();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    });
    const status = screen.getByRole('status');
    expect(status).toHaveTextContent('Your message was sent successfully. Thank you for contacting NexaERP!');
    expect(status).toHaveStyle({ opacity: '1' });
    await act(async () => {
      jest.advanceTimersByTime(5000);
    });
    expect(screen.getByRole('status')).toHaveStyle({ opacity: '0' });
    await act(async () => {
      jest.advanceTimersByTime(400);
    });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
    jest.useRealTimers();
  });

  test('leaving the page cancels the success timer', async () => {
    jest.useFakeTimers();
    const clearTimeoutSpy = jest.spyOn(window, 'clearTimeout');
    axios.post.mockResolvedValueOnce({ status: 200, data: { status: 'sent' } });
    const { unmount } = renderHome();
    fillMessage();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    });
    expect(screen.getByRole('status')).toBeInTheDocument();
    unmount();
    expect(clearTimeoutSpy).toHaveBeenCalled();
    clearTimeoutSpy.mockRestore();
    jest.useRealTimers();
  });
});
