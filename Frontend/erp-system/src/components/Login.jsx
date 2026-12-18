import React, { useState } from 'react';
import { auth } from '../firebase';
import {
  browserLocalPersistence,
  browserSessionPersistence,
  sendPasswordResetEmail,
  setPersistence,
  signInWithEmailAndPassword,
} from 'firebase/auth';
import { useNavigate } from 'react-router-dom';
import { endApiSession } from '../erpAuth';
import { User, EyeOff, Loader2 } from 'lucide-react';

const Login = ({ signedIn = false, email: signedInEmail = '' }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(true);
  const [loading, setLoading] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [resetNotice, setResetNotice] = useState('');
  const [resetError, setResetError] = useState('');
  const [resetting, setResetting] = useState(false);
  const navigate = useNavigate();

  const handleLogin = async (e) => {
    e.preventDefault();
    if (!email || !password) return alert("Please fill in all fields");

    setLoading(true);
    try {
      // Checked keeps the Firebase session after the browser closes.
      // Unchecked keeps it for this browser session only.
      await setPersistence(
        auth,
        remember ? browserLocalPersistence : browserSessionPersistence
      );
      await signInWithEmailAndPassword(auth, email.trim(), password);
    } catch (error) {
      console.error(error.code);
      if (error.code === 'auth/user-not-found') alert("No account found with this email.");
      else if (error.code === 'auth/wrong-password') alert("Incorrect password.");
      else alert(error.message);
    } finally {
      setLoading(false);
    }
  };

  const handleForgotPassword = async () => {
    const address = email.trim();
    setResetNotice('');
    setResetError('');
    if (!address) {
      setResetError('Enter your email address first.');
      return;
    }
    setResetting(true);
    try {
      await sendPasswordResetEmail(auth, address);
      setResetNotice('Password reset email sent. Check your inbox.');
    } catch (error) {
      console.error(error.code);
      if (error.code === 'auth/invalid-email') setResetError('Enter a valid email address.');
      else if (error.code === 'auth/user-not-found') setResetError('No account found with this email.');
      else setResetError(error.message || 'Could not send the password reset email.');
    } finally {
      setResetting(false);
    }
  };

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await endApiSession();
    } catch (error) {
      console.error(error.code);
      alert(error.message);
    } finally {
      setSigningOut(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-[url('https://images.unsplash.com/photo-1500382017468-9049fed747ef?auto=format&fit=crop&w=1920&q=80')] bg-cover bg-center">
      <div className="bg-white/10 backdrop-blur-md border border-white/20 p-10 rounded-3xl shadow-2xl w-full max-w-md text-white">
        {signedIn ? (
          <>
            <h2 className="text-4xl font-bold mb-2 text-center">You are already signed in</h2>
            <p className="text-sm mb-8 opacity-80 text-center">
              This browser already has a session for {signedInEmail || 'your account'}.
            </p>
            <div className="space-y-4">
              <button
                type="button"
                onClick={() => navigate('/')}
                className="w-full bg-gradient-to-r from-yellow-500 to-green-500 py-3 rounded-xl font-bold text-lg hover:opacity-90 transition shadow-lg"
              >
                Go to dashboard
              </button>
              <button
                type="button"
                onClick={handleSignOut}
                disabled={signingOut}
                className="w-full border border-white/40 py-3 rounded-xl font-bold text-lg hover:bg-white/10 transition"
              >
                {signingOut ? 'Signing out...' : 'Sign out and use another account'}
              </button>
            </div>
          </>
        ) : (
          <>
            <h2 className="text-4xl font-bold mb-2 text-center">Login</h2>
            <p className="text-sm mb-8 opacity-80 text-center">Welcome back! Please login to your account</p>

            <form onSubmit={handleLogin} className="space-y-6">
              <div className="relative">
                <input
                  required
                  type="email"
                  placeholder="Email Address"
                  value={email}
                  className="w-full bg-transparent border border-white/40 rounded-xl py-3 px-4 outline-none focus:border-white transition"
                  onChange={(e) => setEmail(e.target.value)}
                />
                <User className="absolute right-4 top-3 opacity-60" size={20} />
              </div>

              <div className="relative">
                <input
                  required
                  type="password"
                  placeholder="Password"
                  value={password}
                  className="w-full bg-transparent border border-white/40 rounded-xl py-3 px-4 outline-none focus:border-white transition"
                  onChange={(e) => setPassword(e.target.value)}
                />
                <EyeOff className="absolute right-4 top-3 opacity-60" size={20} />
              </div>

              <div className="flex items-center justify-between text-sm">
                <div className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    className="accent-green-500 cursor-pointer"
                    id="remember"
                    checked={remember}
                    onChange={(e) => setRemember(e.target.checked)}
                  />
                  <label htmlFor="remember" className="cursor-pointer">Remember me</label>
                </div>
                <button
                  type="button"
                  onClick={handleForgotPassword}
                  disabled={resetting}
                  className="hover:underline cursor-pointer opacity-80 bg-transparent border-none text-white text-sm"
                >
                  {resetting ? 'Sending...' : 'Forgot Password?'}
                </button>
              </div>

              {resetError && <p className="text-red-300 text-xs" role="alert">{resetError}</p>}
              {resetNotice && <p className="text-emerald-200 text-xs" role="status">{resetNotice}</p>}

              <button
                disabled={loading}
                type="submit"
                className="w-full bg-gradient-to-r from-yellow-500 to-green-500 py-3 rounded-xl font-bold text-lg hover:opacity-90 transition shadow-lg flex items-center justify-center gap-2"
              >
                {loading ? <Loader2 className="animate-spin" size={20} /> : "Login"}
              </button>
            </form>

            <p className="mt-6 text-center text-sm">
              Don't have an account?{' '}
              <span
                onClick={() => navigate('/register')}
                className="font-bold cursor-pointer hover:underline text-yellow-400"
              >
                Signup
              </span>
            </p>
          </>
        )}
      </div>
    </div>
  );
};

export default Login;
