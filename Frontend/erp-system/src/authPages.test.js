import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import axios from 'axios';
import { auth } from './firebase';
import {
  browserLocalPersistence,
  browserSessionPersistence,
  createUserWithEmailAndPassword,
  sendEmailVerification,
  sendPasswordResetEmail,
  setPersistence,
  signInWithEmailAndPassword,
  signOut,
} from 'firebase/auth';
import App from './App';

const authCallbacks = [];

jest.mock('./firebase', () => ({
  auth: { currentUser: null },
}));

jest.mock('firebase/auth', () => ({
  onAuthStateChanged: (_auth, next) => {
    authCallbacks.push(next);
    return jest.fn();
  },
  signOut: jest.fn(() => Promise.resolve()),
  signInWithEmailAndPassword: jest.fn(() => Promise.resolve()),
  createUserWithEmailAndPassword: jest.fn(() => Promise.resolve({ user: null })),
  sendEmailVerification: jest.fn(() => Promise.resolve()),
  sendPasswordResetEmail: jest.fn(() => Promise.resolve()),
  setPersistence: jest.fn(() => Promise.resolve()),
  browserLocalPersistence: { type: 'LOCAL' },
  browserSessionPersistence: { type: 'SESSION' },
}));

jest.mock('./components/Dashboard', () => () => <h1>ERP dashboard</h1>);

jest.mock('axios', () => {
  const post = jest.fn();
  const client = {
    get: () => Promise.resolve({ data: [] }),
    post: () => Promise.resolve({ data: {} }),
    put: () => Promise.resolve({ data: {} }),
    patch: () => Promise.resolve({ data: {} }),
    delete: () => Promise.resolve({ data: {} }),
    request: () => Promise.resolve({ data: {} }),
    interceptors: {
      request: { use() {} },
      response: { use() {} },
    },
  };
  return {
    post,
    create: () => client,
  };
});

function firebaseUser(uid, email = 'owner@example.com') {
  return {
    uid,
    email,
    getIdToken: jest.fn().mockResolvedValue('firebase-id-token'),
  };
}

async function settle(user) {
  await act(async () => {
    authCallbacks[0](user);
  });
}

describe('login and registration pages', () => {
  beforeAll(() => {
    if (typeof globalThis.IntersectionObserver !== 'function') {
      globalThis.IntersectionObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    jest.spyOn(window, 'alert').mockImplementation(() => {});
  });

  afterAll(() => {
    window.alert.mockRestore();
  });

  beforeEach(() => {
    authCallbacks.length = 0;
    auth.currentUser = null;
    axios.post.mockReset();
    signOut.mockReset();
    signOut.mockImplementation(() => Promise.resolve());
    signInWithEmailAndPassword.mockReset();
    signInWithEmailAndPassword.mockImplementation(() => Promise.resolve());
    createUserWithEmailAndPassword.mockReset();
    createUserWithEmailAndPassword.mockImplementation(() => Promise.resolve({ user: null }));
    sendPasswordResetEmail.mockReset();
    sendPasswordResetEmail.mockImplementation(() => Promise.resolve());
    setPersistence.mockReset();
    setPersistence.mockImplementation(() => Promise.resolve());
    window.history.pushState({}, '', '/');
  });

  test('signed-out visitors can open login and registration', async () => {
    window.history.pushState({}, '', '/login');
    render(<App />);
    await settle(null);

    expect(screen.getByRole('heading', { name: 'Login' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Email Address')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/login');

    fireEvent.click(screen.getByText('Signup'));
    expect(await screen.findByRole('heading', { name: 'Register' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create Account' })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/register');
  });

  test('an authenticated visitor stays on login and can open the dashboard or sign out', async () => {
    const current = firebaseUser('uid-a');
    axios.post.mockResolvedValue({ status: 200, data: { access: 'access-token', refresh: 'do-not-store' } });
    window.history.pushState({}, '', '/login');
    render(<App />);
    await settle(current);

    expect(await screen.findByRole('heading', { name: 'You are already signed in' })).toBeInTheDocument();
    expect(screen.getByText(/session for owner@example.com/i)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/login');

    fireEvent.click(screen.getByRole('button', { name: 'Go to dashboard' }));
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();

    cleanup();
    authCallbacks.length = 0;
    window.history.pushState({}, '', '/login');
    render(<App />);
    await settle(current);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out and use another account' }));
    await act(async () => {});
    expect(signOut).toHaveBeenCalledWith(auth);
    await settle(null);
    expect(screen.getByRole('heading', { name: 'Login' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Email Address')).toBeInTheDocument();
  });

  test('an authenticated visitor is told to sign out before creating another account', async () => {
    const current = firebaseUser('uid-a');
    axios.post.mockResolvedValue({ status: 200, data: { access: 'access-token', refresh: 'do-not-store' } });
    window.history.pushState({}, '', '/register');
    render(<App />);
    await settle(current);

    expect(await screen.findByText(/sign out before creating another account/i)).toBeInTheDocument();
    expect(screen.queryByPlaceholderText('Email')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/register');

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await act(async () => {});
    expect(signOut).toHaveBeenCalledWith(auth);
    await settle(null);
    expect(screen.getByRole('heading', { name: 'Register' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Email')).toBeInTheDocument();
  });

  test('successful registration keeps the user on a clear next step', async () => {
    const created = firebaseUser('new-user', 'new@example.com');
    let releaseExchange;
    axios.post.mockImplementation(
      () => new Promise((resolve) => {
        releaseExchange = resolve;
      })
    );
    createUserWithEmailAndPassword.mockResolvedValue({ user: created });

    window.history.pushState({}, '', '/register');
    render(<App />);
    await settle(null);

    fireEvent.change(screen.getByPlaceholderText('Email'), { target: { value: 'new@example.com' } });
    fireEvent.change(screen.getByPlaceholderText('Password'), { target: { value: 'new-password' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Create Account' }));
    });

    expect(createUserWithEmailAndPassword).toHaveBeenCalledWith(auth, 'new@example.com', 'new-password');
    expect(sendEmailVerification).toHaveBeenCalledWith(created);

    await act(async () => {
      authCallbacks[0](created);
    });
    expect(screen.getByText('Account created. Signing in...')).toBeInTheDocument();

    await act(async () => {
      releaseExchange({ status: 200, data: { access: 'access-token', refresh: 'do-not-store' } });
    });

    expect(await screen.findByRole('heading', { name: 'Account created successfully' })).toBeInTheDocument();
    expect(screen.getByText(/signed in as new@example.com/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Go to dashboard' }));
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();
  });

  test('a verification email failure does not open an approved session', async () => {
    const created = firebaseUser('email-send-failed', 'new@example.com');
    createUserWithEmailAndPassword.mockResolvedValue({ user: created });
    sendEmailVerification.mockRejectedValueOnce(new Error('could not send'));
    const rejected = new Error('exchange rejected');
    rejected.response = {
      status: 403,
      data: {
        status: 'pending_email_verification',
        detail: 'planted-secret-value',
      },
    };
    axios.post.mockRejectedValueOnce(rejected);

    window.history.pushState({}, '', '/register');
    render(<App />);
    await settle(null);

    fireEvent.change(screen.getByPlaceholderText('Email'), { target: { value: 'new@example.com' } });
    fireEvent.change(screen.getByPlaceholderText('Password'), { target: { value: 'new-password' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Create Account' }));
    });

    expect(sendEmailVerification).toHaveBeenCalledWith(created);
    expect(screen.getByText('The verification message could not be sent. Confirm it from the next screen when it arrives.')).toBeInTheDocument();
    expect(screen.queryByText('could not send')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Account created successfully' })).not.toBeInTheDocument();

    await act(async () => {
      authCallbacks[0](created);
    });

    expect(await screen.findByText('Email verification is required')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(screen.queryByText('planted-secret-value')).not.toBeInTheDocument();
    expect(screen.queryByText('could not send')).not.toBeInTheDocument();
  });

  test('forgot password sends a Firebase reset email for the entered address', async () => {
    window.history.pushState({}, '', '/login');
    render(<App />);
    await settle(null);

    fireEvent.click(screen.getByRole('button', { name: 'Forgot Password?' }));
    expect(await screen.findByText('Enter your email address first.')).toBeInTheDocument();
    expect(sendPasswordResetEmail).not.toHaveBeenCalled();

    fireEvent.change(screen.getByPlaceholderText('Email Address'), {
      target: { value: 'owner@example.com' },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Forgot Password?' }));
    });

    expect(sendPasswordResetEmail).toHaveBeenCalledWith(auth, 'owner@example.com');
    expect(await screen.findByText('Password reset email sent. Check your inbox.')).toBeInTheDocument();
  });

  test('remember me chooses Firebase local or session persistence before sign-in', async () => {
    window.history.pushState({}, '', '/login');
    render(<App />);
    await settle(null);

    const email = screen.getByPlaceholderText('Email Address');
    const password = screen.getByPlaceholderText('Password');
    const remember = screen.getByLabelText('Remember me');
    expect(remember).toBeChecked();

    fireEvent.change(email, { target: { value: 'owner@example.com' } });
    fireEvent.change(password, { target: { value: 'correct-password' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Login' }));
    });

    expect(setPersistence).toHaveBeenCalledWith(auth, browserLocalPersistence);
    expect(signInWithEmailAndPassword).toHaveBeenCalledWith(auth, 'owner@example.com', 'correct-password');
    expect(setPersistence.mock.invocationCallOrder[0]).toBeLessThan(
      signInWithEmailAndPassword.mock.invocationCallOrder[0]
    );

    fireEvent.click(remember);
    expect(remember).not.toBeChecked();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Login' }));
    });
    expect(setPersistence).toHaveBeenLastCalledWith(auth, browserSessionPersistence);
  });

  test('an unauthenticated visitor cannot open the dashboard', async () => {
    window.history.pushState({}, '', '/');
    render(<App />);
    await settle(null);

    expect(await screen.findByRole('heading', { level: 1, name: /run your business/i })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/home');
  });

  test('the homepage links to registration and signs out an existing session', async () => {
    window.history.pushState({}, '', '/home');
    render(<App />);
    await settle(null);

    expect(await screen.findByRole('button', { name: 'Create Account' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Create Account' }));
    expect(await screen.findByRole('heading', { name: 'Register' })).toBeInTheDocument();

    cleanup();
    authCallbacks.length = 0;
    const current = firebaseUser('uid-a');
    axios.post.mockResolvedValue({ status: 200, data: { access: 'access-token', refresh: 'do-not-store' } });
    window.history.pushState({}, '', '/home');
    render(<App />);
    await settle(current);

    expect(await screen.findByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await act(async () => {});
    expect(signOut).toHaveBeenCalledWith(auth);
    await settle(null);
    expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: /run your business/i })).toBeInTheDocument();
  });
});
