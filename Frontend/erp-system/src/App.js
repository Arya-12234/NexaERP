import React, { useState, useEffect } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { auth } from './firebase';
import { onAuthStateChanged } from 'firebase/auth';
import { retryFirebaseSession, subscribeAuth, syncFirebaseUser } from './erpAuth';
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

function SessionFailed({ onRetry }) {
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
        Sign-in did not finish
      </p>
      <p style={{ margin: 0, maxWidth: 420, fontSize: 14, color: '#7a9199' }}>
        Firebase accepted the account, but the application session was not created. The dashboard stays closed until that succeeds.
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
        Try again
      </button>
    </div>
  );
}

function App() {
  const [user, setUser] = useState(null);
  const [phase, setPhase] = useState('checking');
  const [accountCreated, setAccountCreated] = useState(false);

  useEffect(() => {
    return subscribeAuth((state) => {
      if (state.authState === 'failed') setPhase('failed');
      else if (state.authState === 'ready' && state.accessToken) setPhase('ready');
    });
  }, []);

  useEffect(() => {
    let settled = false;
    let generation = 0;
    const timeout = setTimeout(() => {
      if (settled) return;
      console.warn('[NexaERP] Firebase auth timeout — proceeding as logged out.');
      generation += 1;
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
        const ticket = ++generation;
        setUser(currentUser);
        if (!currentUser) {
          setAccountCreated(false);
          setPhase('signed-out');
          return;
        }
        setPhase('checking');
        syncFirebaseUser(currentUser).then((token) => {
          if (ticket !== generation) return;
          setPhase(token ? 'ready' : 'failed');
        });
      },
      (error) => {
        settled = true;
        clearTimeout(timeout);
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
    setPhase('checking');
    retryFirebaseSession().then((token) => {
      setPhase(token ? 'ready' : 'failed');
    });
  };

  if (phase === 'checking') {
    const label = !user
      ? 'Loading NexaERP...'
      : accountCreated
        ? 'Account created. Signing in...'
        : 'Signing in...';
    return <Waiting label={label} />;
  }

  if (phase === 'failed') {
    return <SessionFailed onRetry={retrySession} />;
  }

  return (
    <Router>
      <Routes>

        {/* ── Public homepage — no login needed ── */}
        <Route path="/home" element={<Home signedIn={phase === 'ready' && !!user} />} />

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