import React, { useState, useEffect, useRef } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { auth } from './firebase';
import { onAuthStateChanged } from 'firebase/auth';
import { getAuthState, retryFirebaseSession, subscribeAuth, syncFirebaseUser } from './erpAuth';
import Login     from './components/Login';
import Register  from './components/Register';
import Dashboard from './components/Dashboard';
import Home      from './components/Home';

function Waiting({ label }) {
  return (
    <div style={{
      minHeight: '100vh',
      background: '#faf7f2',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      fontFamily: 'sans-serif',
      gap: 16,
    }}>
      <div style={{
        width: 36, height: 36,
        border: '3px solid #e6f7f4',
        borderTop: '3px solid #1a6b5a',
        borderRadius: '50%',
        animation: 'spin 0.8s linear infinite',
      }} />
      <span style={{ fontSize: 15, color: '#1a6b5a', fontWeight: 600 }}>
        {label}
      </span>
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}

const ACCOUNT_COPY = {
  pending_email_verification: {
    title: 'Email verification is required',
    fallback: 'Email verification is required before this account can be activated.',
  },
  pending_approval: {
    title: 'Administrator approval is required',
    fallback: 'Administrator approval is required before this account can be used.',
  },
  inactive: {
    title: 'This account is deactivated',
    fallback: 'This account is deactivated.',
  },
  identity_conflict: {
    title: 'This sign-in does not match an existing account',
    fallback: 'This sign-in does not match an existing account.',
  },
  verification_unavailable: {
    title: 'Authentication service is unavailable',
    fallback: 'Firebase could not be reached to verify this sign-in. The dashboard stays closed.',
  },
  sign_in_failed: {
    title: 'Sign-in did not finish',
    fallback: 'Firebase accepted the account, but the application session was not created. The dashboard stays closed until that succeeds.',
  },
};

function accountMessage(status) {
  const copy = ACCOUNT_COPY[status] || ACCOUNT_COPY.sign_in_failed;
  return copy.fallback;
}

function SessionFailed({ status, onRetry }) {
  const copy = ACCOUNT_COPY[status] || ACCOUNT_COPY.sign_in_failed;
  const retryLabel = status === 'pending_email_verification'
    ? 'I have verified my email'
    : 'Try again';
  return (
    <div style={{
      minHeight: '100vh',
      background: '#faf7f2',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      fontFamily: 'sans-serif',
      gap: 16,
      padding: 24,
      textAlign: 'center',
    }}>
      <p style={{ margin: 0, fontSize: 18, fontWeight: 700, color: '#1a2e35' }}>
        {copy.title}
      </p>
      <p style={{ margin: 0, maxWidth: 420, fontSize: 14, color: '#7a9199' }}>
        {accountMessage(status)}
      </p>
      <button
        type="button"
        onClick={onRetry}
        style={{
          background: '#1a6b5a',
          color: '#fff',
          border: 'none',
          borderRadius: 10,
          padding: '10px 18px',
          fontSize: 14,
          fontWeight: 700,
          cursor: 'pointer',
        }}
      >
        {retryLabel}
      </button>
    </div>
  );
}

function App() {
  const [user, setUser] = useState(null);
  const [phase, setPhase] = useState('checking');
  const [accountCreated, setAccountCreated] = useState(false);
  const [accountHold, setAccountHold] = useState({ status: 'sign_in_failed', detail: '' });
  const sessionGeneration = useRef(0);

  const rememberFailure = (state) => {
    setAccountHold({
      status: state.accountStatus || 'sign_in_failed',
      detail: state.accountDetail || '',
    });
    setPhase('failed');
  };

  useEffect(() => {
    return subscribeAuth((state) => {
      if (state.authState === 'failed') rememberFailure(state);
      else if (state.authState === 'ready' && state.accessToken) setPhase('ready');
    });
  }, []);

  useEffect(() => {
    let settled = false;
    const timeout = setTimeout(() => {
      if (settled) return;
      console.warn('[NexaERP] Firebase auth timeout — proceeding as logged out.');
      sessionGeneration.current += 1;
      syncFirebaseUser(null);
      setUser(null);
      setAccountCreated(false);
      setPhase('signed-out');
    }, 5000);

    const unsubscribe = onAuthStateChanged(
      auth,
      (currentUser) => {
        settled = true;
        clearTimeout(timeout);
        const ticket = ++sessionGeneration.current;
        setUser(currentUser);
        if (!currentUser) {
          syncFirebaseUser(null);
          setAccountCreated(false);
          setPhase('signed-out');
          return;
        }
        setPhase('checking');
        syncFirebaseUser(currentUser).then((token) => {
          if (ticket !== sessionGeneration.current) return;
          const state = getAuthState();
          if (
            token &&
            state.authState === 'ready' &&
            state.accessToken &&
            state.boundUid === currentUser.uid
          ) {
            setPhase('ready');
            return;
          }
          if (ticket !== sessionGeneration.current) return;
          rememberFailure(state);
        });
      },
      (error) => {
        settled = true;
        clearTimeout(timeout);
        sessionGeneration.current += 1;
        syncFirebaseUser(null);
        setUser(null);
        setAccountCreated(false);
        setPhase('signed-out');
        console.error('[NexaERP] Firebase auth error:', error.message);
      }
    );

    return () => {
      clearTimeout(timeout);
      unsubscribe();
    };
  }, []);

  const retrySession = () => {
    const ticket = sessionGeneration.current;
    const uid = auth.currentUser && auth.currentUser.uid;
    setPhase('checking');
    retryFirebaseSession().then((token) => {
      if (ticket !== sessionGeneration.current) return;
      const state = getAuthState();
      const currentUid = auth.currentUser && auth.currentUser.uid;
      if (
        token &&
        uid &&
        currentUid === uid &&
        state.authState === 'ready' &&
        state.boundUid === uid &&
        state.accessToken
      ) {
        setPhase('ready');
        return;
      }
      if (ticket !== sessionGeneration.current || currentUid !== uid) return;
      rememberFailure(state);
    });
  };

  const waitingLabel = !user
    ? 'Loading NexaERP...'
    : accountCreated
      ? 'Account created. Signing in...'
      : 'Signing in...';
  const paymentPage = window.location.pathname === '/home';

  if (phase === 'checking' && !paymentPage) {
    return <Waiting label={waitingLabel} />;
  }

  if (phase === 'failed' && !paymentPage) {
    return (
      <SessionFailed
        status={accountHold.status}
        onRetry={retrySession}
      />
    );
  }

  return (
    <Router>
      <Routes>

        {/* ── Public homepage — no login needed ── */}
        <Route path="/home" element={<Home signedIn={phase === 'ready' && !!user} sessionPending={phase === 'checking'} />} />

        {/* ── Protected ERP dashboard ── */}
        <Route
          path="/"
          element={phase === 'ready' && user ? <Dashboard userEmail={user.email} /> : <Navigate to="/home" />}
        />

        {/* ── Auth pages stay reachable so an existing session is explained, not skipped ── */}
        <Route
          path="/login"
          element={<Login signedIn={phase === 'ready' && !!user} email={user?.email || ''} />}
        />
        <Route
          path="/register"
          element={
            <Register
              signedIn={phase === 'ready' && !!user}
              email={user?.email || ''}
              accountCreated={accountCreated}
              onRegistered={() => setAccountCreated(true)}
              onAccountCreatedSeen={() => setAccountCreated(false)}
            />
          }
        />

        {/* ── Fallback ── */}
        <Route path="*" element={<Navigate to="/home" />} />

      </Routes>
    </Router>
  );
}

export default App;