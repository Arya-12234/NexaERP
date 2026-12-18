import React, { useState } from 'react';
import { auth } from '../firebase';
import { createUserWithEmailAndPassword, sendEmailVerification } from 'firebase/auth';
import { useNavigate } from 'react-router-dom';
import { endApiSession } from '../erpAuth';

const Register = ({
  signedIn = false,
  email: signedInEmail = '',
  accountCreated = false,
  onRegistered = () => {},
  onAccountCreatedSeen = () => {},
}) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const navigate = useNavigate();
  const accountLabel = signedInEmail || 'your account';

  const handleRegister = async (e) => {
    e.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      const created = await createUserWithEmailAndPassword(auth, email.trim(), password);
      try {
        if (created && created.user) await sendEmailVerification(created.user);
      } catch {
        setError('The verification message could not be sent. Confirm it from the next screen when it arrives.');
      }
      onRegistered();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await endApiSession();
    } catch (err) {
      setError(err.message || 'Could not sign out.');
    } finally {
      setSigningOut(false);
    }
  };

  const goToDashboard = () => {
    onAccountCreatedSeen();
    navigate('/');
  };

  let body;
  if (signedIn && accountCreated) {
    body = (
      <>
        <h2 className="text-4xl font-semibold mb-2">Account created successfully</h2>
        <p className="text-sm mb-6 opacity-80">
          You are signed in as {accountLabel}. Continue to the dashboard when you are ready.
        </p>
        <button
          type="button"
          onClick={goToDashboard}
          className="w-full bg-[#059669] py-4 rounded-2xl font-bold text-lg hover:bg-[#047857] transition"
        >
          Go to dashboard
        </button>
      </>
    );
  } else if (signedIn) {
    body = (
      <>
        <h2 className="text-4xl font-semibold mb-2">You are already signed in</h2>
        <p className="text-sm mb-6 opacity-80">
          Sign out before creating another account. This browser is signed in as {accountLabel}.
        </p>
        <div className="space-y-4">
          <button
            type="button"
            onClick={handleSignOut}
            disabled={signingOut}
            className="w-full bg-[#059669] py-4 rounded-2xl font-bold text-lg hover:bg-[#047857] transition"
          >
            {signingOut ? 'Signing out...' : 'Sign out'}
          </button>
          <button
            type="button"
            onClick={() => navigate('/')}
            className="w-full border border-white/40 py-4 rounded-2xl font-bold text-lg hover:bg-white/10 transition"
          >
            Go to dashboard
          </button>
        </div>
      </>
    );
  } else {
    body = (
      <>
        <h2 className="text-4xl font-semibold mb-2">Register</h2>
        <p className="text-sm mb-6 opacity-80">Setup your ERP organization account</p>

        {error && <p className="text-red-400 text-xs mb-4">{error}</p>}

        <form onSubmit={handleRegister} className="space-y-4">
          <input
            type="email"
            placeholder="Email"
            className="w-full bg-white/5 border border-white/30 rounded-2xl py-3 px-4 outline-none"
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <input
            type="password"
            placeholder="Password"
            className="w-full bg-white/5 border border-white/30 rounded-2xl py-3 px-4 outline-none"
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <button
            type="submit"
            disabled={submitting}
            className="w-full bg-[#059669] py-4 rounded-2xl font-bold text-lg hover:bg-[#047857] transition"
          >
            {submitting ? 'Creating account...' : 'Create Account'}
          </button>
        </form>

        <p className="mt-6 text-center text-sm">
          Already have an account?{' '}
          <span
            onClick={() => navigate('/login')}
            className="font-bold cursor-pointer hover:underline"
          >
            Login
          </span>
        </p>
      </>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-[url('https://images.unsplash.com/photo-1500382017468-9049fed747ef')] bg-cover">
      <div className="bg-white/10 backdrop-blur-xl p-10 rounded-[2.5rem] shadow-2xl w-full max-w-md text-white border border-white/20">
        {body}
      </div>
    </div>
  );
};

export default Register;
