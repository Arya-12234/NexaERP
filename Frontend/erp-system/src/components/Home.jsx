import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { NavLink, useNavigate } from 'react-router-dom';
import { Home as HomeIcon } from 'lucide-react';
import { billingApi } from '../api';
import { API_ROOT } from '../apiBase';
import { chargeFor, displayMonthly, formatKes, paystackCheckoutUrl } from '../billingDisplay';
import { endApiSession } from '../erpAuth';
import BillingConfirmation from './BillingConfirmation';
import HomeWalkthrough from './HomeWalkthrough';

const CONTACT_INTERESTS = [
  'Free Trial — Professional Plan',
  'Starter Plan',
  'Enterprise / Custom Quote',
  'Product Demo',
  'General Inquiry',
];

const EMPTY_CONTACT = {
  first_name: '',
  last_name: '',
  email: '',
  phone: '',
  company: '',
  interest: CONTACT_INTERESTS[0],
  message: '',
  company_website: '',
};
const CONTACT_SUCCESS = 'Your message was sent successfully. Thank you for contacting NexaERP!';
const CONTACT_SUCCESS_VISIBLE_MS = 5000;
const CONTACT_SUCCESS_FADE_MS = 400;

function contactProblem(fields) {
  const first = fields.first_name.trim();
  const last = fields.last_name.trim();
  const email = fields.email.trim();
  const phone = fields.phone.trim();
  const company = fields.company.trim();
  const message = fields.message.trim();
  if (fields.company_website.trim()) return 'Your message was not sent.';
  if (!first) return 'Enter your first name.';
  if (first.length > 80) return 'First name is too long.';
  if (!last) return 'Enter your last name.';
  if (last.length > 80) return 'Last name is too long.';
  if (!email) return 'Enter your email address.';
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return 'Enter a valid email address.';
  if (phone && (phone.length > 30 || !/^\+?[0-9][0-9\s().-]{6,}$/.test(phone))) {
    return 'Enter a valid phone number or leave it blank.';
  }
  if (!company) return 'Enter your company.';
  if (company.length > 120) return 'Company is too long.';
  if (!CONTACT_INTERESTS.includes(fields.interest)) return 'Choose an interest from the list.';
  if (!message) return 'Enter a message.';
  if (message.length > 4000) return 'Message is too long.';
  return '';
}

function contactFailure(error) {
  const response = error && error.response;
  const status = response && response.status;
  const detail = response && response.data && response.data.detail;
  const safe = typeof detail === 'string' && detail.trim() && detail.length <= 300 && !detail.includes('eyJ')
    ? detail.trim()
    : '';
  if (status === 429) return 'Too many messages were sent from this network. Your message was not sent. Try again later.';
  if (status === 400) return safe || 'Your message was not sent. Check the form and try again.';
  if (status === 503) return safe || 'Your message was not sent. Email delivery is unavailable.';
  return 'Your message was not sent. No delivery was confirmed.';
}

/**
 * Landing page rendered as a full React component at /home
 * All styles, scripts and HTML are self-contained here.
 */
const Home = ({ signedIn = false, sessionPending = false }) => {
  const navigate = useNavigate();
  const [signingOut, setSigningOut]   = useState(false);
  const [annual, setAnnual]           = useState(false);
  const [openFaq, setOpenFaq]         = useState(null);
  const [selectedRating, setRating]   = useState(0);
  const [showPayModal, setPayModal]   = useState(false);
  const [currentPlan, setCurrentPlan] = useState('professional');
  const [payBusy, setPayBusy]         = useState(false);
  const [payError, setPayError]       = useState('');
  const [reviewSuccess, setReviewSuccess] = useState(false);
  const [reviewFormOpen, setReviewFormOpen] = useState(false);
  const [openReview, setOpenReview] = useState(0);
  const [contact, setContact] = useState(EMPTY_CONTACT);
  const [contactError, setContactError] = useState('');
  const [contactSuccess, setContactSuccess] = useState('');
  const [contactFading, setContactFading] = useState(false);
  const [contactBusy, setContactBusy] = useState(false);
  const [hoveredContact, setHoveredContact] = useState('');
  const navRef = useRef(null);
  const contactSending = useRef(false);
  const contactNoticeTimer = useRef(null);

  const clearContactNoticeTimer = () => {
    if (contactNoticeTimer.current) {
      clearTimeout(contactNoticeTimer.current);
      contactNoticeTimer.current = null;
    }
  };

  useEffect(() => () => {
    if (contactNoticeTimer.current) clearTimeout(contactNoticeTimer.current);
  }, []);

  // Scroll nav shadow
  useEffect(() => {
    const handler = () => {
      if (navRef.current)
        navRef.current.style.boxShadow = window.scrollY > 20
          ? '0 2px 32px rgba(28,25,23,.09)' : 'none';
    };
    window.addEventListener('scroll', handler);
    return () => window.removeEventListener('scroll', handler);
  }, []);

  // Scroll-reveal
  useEffect(() => {
    const io = new IntersectionObserver(entries => {
      entries.forEach(e => {
        if (e.isIntersecting) {
          e.target.style.opacity = '1';
          e.target.style.transform = 'translateY(0)';
        }
      });
    }, { threshold: 0.08 });
    document.querySelectorAll('.reveal').forEach(el => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(18px)';
      el.style.transition = 'opacity .55s ease, transform .55s ease';
      io.observe(el);
    });
    return () => io.disconnect();
  }, []);

  // Page title
  useEffect(() => {
    document.title = 'NexaERP — Run Your Business Smarter';
    return () => { document.title = 'NexaERP'; };
  }, []);

  const planCfg = {
    starter:      { badge: 'Starter Plan',      monthly: 8500,  annual: 6800  },
    professional: { badge: 'Professional Plan', monthly: 18500, annual: 14800 },
  };

  const scrollTo = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' });

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await endApiSession();
    } catch (err) {
      console.error('[NexaERP] Sign out failed:', err && err.code ? err.code : 'unknown');
    } finally {
      setSigningOut(false);
    }
  };

  const initPayment = (plan) => {
    setCurrentPlan(plan);
    setPayError('');
    setPayModal(true);
  };

  const startCheckout = async () => {
    if (!signedIn) {
      navigate('/login');
      return;
    }
    const interval = annual ? 'annual' : 'monthly';
    const expected = chargeFor(currentPlan, interval);
    setPayError('');
    setPayBusy(true);
    try {
      const response = await billingApi.startCheckout({ plan: currentPlan, interval });
      const data = response.data || {};
      const destination = paystackCheckoutUrl(data.authorization_url);
      if (!destination || data.currency !== 'KES' || Number(data.amount_kes) !== expected) {
        setPayError('The payment amount could not be confirmed. Paystack was not opened.');
        return;
      }
      window.location.assign(destination);
    } catch (error) {
      const status = error && error.response && error.response.status;
      const detail = error && error.response && error.response.data && error.response.data.detail;
      if ((status === 400 || status === 403 || status === 503) && typeof detail === 'string') {
        setPayError(detail);
      } else {
        setPayError('Checkout did not start. No payment was verified.');
      }
    } finally {
      setPayBusy(false);
    }
  };

  const submitReview = (e) => {
    e.preventDefault();
    const name   = e.target.querySelector('#rv-name').value.trim();
    const review = e.target.querySelector('#rv-msg').value.trim();
    if (!name || !review || selectedRating === 0) {
      alert('Please add your name, a star rating, and your review.');
      return;
    }
    setReviewSuccess(true);
    setRating(0);
    e.target.reset();
    setTimeout(() => setReviewSuccess(false), 6000);
  };

  useEffect(() => {
    if (!reviewFormOpen) return undefined;
    const onKey = (event) => {
      if (event.key === 'Escape') setReviewFormOpen(false);
    };
    document.addEventListener('keydown', onKey);
    const field = document.getElementById('rv-name');
    if (field) field.focus();
    return () => document.removeEventListener('keydown', onKey);
  }, [reviewFormOpen]);

  const updateContact = (event) => {
    const { name, value } = event.target;
    setContact((current) => ({ ...current, [name]: value }));
  };

  const submitContact = async (event) => {
    event.preventDefault();
    if (contactSending.current) return;
    const problem = contactProblem(contact);
    if (problem) {
      setContactSuccess('');
      setContactFading(false);
      setContactError(problem);
      return;
    }
    contactSending.current = true;
    setContactBusy(true);
    setContactError('');
    setContactSuccess('');
    setContactFading(false);
    clearContactNoticeTimer();
    try {
      const response = await axios.post(`${API_ROOT}/contact/`, {
        first_name: contact.first_name.trim(),
        last_name: contact.last_name.trim(),
        email: contact.email.trim(),
        phone: contact.phone.trim(),
        company: contact.company.trim(),
        interest: contact.interest,
        message: contact.message.trim(),
        company_website: contact.company_website,
      }, { timeout: 15000 });
      if (!response || response.status !== 200 || !response.data || response.data.status !== 'sent') {
        setContactError('Your message was not sent. No delivery was confirmed.');
        return;
      }
      setContact(EMPTY_CONTACT);
      setContactSuccess(CONTACT_SUCCESS);
      setContactFading(false);
      contactNoticeTimer.current = setTimeout(() => {
        setContactFading(true);
        contactNoticeTimer.current = setTimeout(() => {
          setContactSuccess('');
          setContactFading(false);
          contactNoticeTimer.current = null;
        }, CONTACT_SUCCESS_FADE_MS);
      }, CONTACT_SUCCESS_VISIBLE_MS);
    } catch (error) {
      setContactError(contactFailure(error));
    } finally {
      contactSending.current = false;
      setContactBusy(false);
    }
  };

  // ── Styles ─────────────────────────────────────────────────────
  const S = {
    page: { fontFamily: "'Plus Jakarta Sans', sans-serif", color: '#1c1917', background: '#fff', overflowX: 'hidden', lineHeight: '1.65' },
    nav: { position: 'fixed', top: 0, left: 0, right: 0, zIndex: 200, display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '0 5vw', height: 70, background: 'rgba(250,247,242,.92)', backdropFilter: 'blur(20px)', borderBottom: '1px solid rgba(229,221,213,.6)', transition: 'box-shadow .3s' },
    brand: { display: 'flex', alignItems: 'center', gap: 10, fontWeight: 800, fontSize: 20 },
    brandMark: { width: 38, height: 38, borderRadius: 10, background: '#1a6b5a', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: 18, fontWeight: 800 },
    navLinks: { display: 'flex', gap: 20, listStyle: 'none', flexWrap: 'wrap', justifyContent: 'flex-end' },
    navLink: { fontSize: 14, fontWeight: 500, color: '#6b5f57', cursor: 'pointer', transition: 'color .2s' },
    btnPill: { fontFamily: 'inherit', fontSize: 14, fontWeight: 600, color: '#fff', background: '#1a6b5a', border: 'none', cursor: 'pointer', padding: '10px 22px', borderRadius: 100, transition: 'background .2s' },
    btnText: { background: 'none', border: 'none', fontFamily: 'inherit', fontSize: 14, fontWeight: 600, color: '#6b5f57', cursor: 'pointer' },
  };

  const T = { green: '#1a6b5a', greenMid: '#2a9070', greenLt: '#e6f7f4', cream: '#faf7f2', warm: '#f5ede0', ink: '#1c1917', ink2: '#3d3530', ink3: '#6b5f57', muted: '#a0948c', border: '#e5ddd5', amber: '#c8670a', amberLt: '#fef3e2', red: '#ef4444', blue: '#1e5fa0' };

  const btn = (color, bg, pad = '14px 32px') => ({
    fontFamily: 'inherit', fontSize: 16, fontWeight: 700, color, background: bg,
    border: 'none', cursor: 'pointer', padding: pad, borderRadius: 100, transition: 'all .2s',
  });

  const input = { fontFamily: 'inherit', fontSize: 14, color: T.ink, background: T.cream, border: `1.5px solid ${T.border}`, borderRadius: 10, padding: '11px 14px', outline: 'none', width: '100%', boxSizing: 'border-box' };

  const card = { background: '#fff', borderRadius: 14, border: `1px solid ${T.border}`, padding: 24 };

  const FAQS = [
    { q: 'Is NexaERP KRA compliant?', a: 'Yes — fully. The payroll module uses 2024 KRA PAYE bands, NSSF Tier I & II, SHIF at 2.75%, and Housing Levy at 1.5%. It generates P10, NSSF, SHIF, and bank payment files in the exact formats required.' },
    { q: 'Do I need a consultant to set it up?', a: 'No. NexaERP is designed for self-service onboarding. Most businesses are fully configured and live within 4–14 hours. We provide a guided setup wizard, sample data, and live chat support.' },
    { q: 'Can I import my existing data?', a: 'Yes. NexaERP supports CSV import for customers, suppliers, products, employees, and opening balances. Our team can help migrate from QuickBooks, Sage, Tally, or Excel.' },
    { q: 'Is there a mobile app?', a: 'NexaERP is fully responsive and works on any device. A dedicated mobile app is on the roadmap for Q3 2026.' },
    { q: 'Can we run it on our own servers?', a: 'Yes — Enterprise customers can deploy on-premise or in their own cloud (AWS, Azure, GCP). The stack is Django + PostgreSQL + React.' },
    { q: 'What happens to my data if I cancel?', a: 'Your data belongs to you. On cancellation we provide a full export in CSV and JSON. We retain your data for 90 days after cancellation.' },
  ];

  const MODULES = [
    { icon: '💰', name: 'Finance & GL',      desc: 'Double-entry accounting, journal entries, trial balance, P&L.',           tags: ['AR', 'AP', 'GL'] },
    { icon: '👥', name: 'HR & Payroll',       desc: 'KRA-compliant payroll with PAYE, NSSF, SHIF, Housing Levy.',              tags: ['PAYE', 'P10', 'NSSF'] },
    { icon: '📦', name: 'Inventory',           desc: 'Multi-warehouse stock with WAC & FIFO costing, reorder alerts.',          tags: ['WAC', 'FIFO', 'GRN'] },
    { icon: '🛒', name: 'Orders',              desc: 'Quotations → Sales Orders → Delivery, with auto AR invoicing.',           tags: ['Sales', 'Delivery'] },
    { icon: '🏭', name: 'Purchase',            desc: 'Suppliers, requisitions, GRNs, budgets, and performance ratings.',        tags: ['PR', 'Suppliers'] },
    { icon: '📊', name: 'Reporting',           desc: 'Executive summary, aging reports, inventory valuation, CSV export.',      tags: ['Analytics', 'CSV'] },
    { icon: '🏗', name: 'Fixed Assets',        desc: 'Asset register, SLM & DBM depreciation, disposal, revaluation.',         tags: ['Depreciation'] },
    { icon: '🎧', name: 'Support',             desc: 'Ticket management, FAQ, live chat assistant, system health.',             tags: ['Tickets', 'Chat'] },
    { icon: '⚙️', name: 'Settings & Users',   desc: 'Company profile, user roles, audit log, notification preferences.',       tags: ['RBAC', 'Audit'] },
  ];

  const TESTIMONIALS = [
    { photo: 'https://images.unsplash.com/photo-1531746020798-e6953c6e8e04?w=120&h=120&fit=crop&crop=face', name: 'Amina Wanjiku',  role: 'Finance Director, Naivas Distributors', stars: 5, excerpt: 'NexaERP replaced three systems we were using.', quote: '"NexaERP replaced three systems we were using. Payroll used to take two full days — now it\'s done in under an hour, and KRA compliance is automatic."' },
    { photo: 'https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=120&h=120&fit=crop&crop=face', name: 'Daniel Omondi',  role: 'Operations Manager, Delta Supplies Ltd', stars: 5, excerpt: 'Real-time stock levels across Nairobi, Mombasa, and Kisumu.', quote: '"Real-time stock levels across Nairobi, Mombasa, and Kisumu simultaneously. FIFO costing is exactly what our FMCG business needed."' },
    { photo: 'https://images.unsplash.com/photo-1573497019940-1c28c88b4f3e?w=120&h=120&fit=crop&crop=face', name: 'Fatuma Hassan',  role: 'CEO, HorizonTech Kenya',                stars: 5, excerpt: 'The purchase requisition workflow transformed procurement.', quote: '"The purchase requisition workflow transformed procurement. No more WhatsApp approvals — everything is tracked, audited, and within budget."' },
  ];

  return (
    <>
      <div style={S.page}>

        {/* ── NAV ─────────────────────────────────────────────── */}
        <nav ref={navRef} className="home-nav" style={S.nav}>
          <div style={S.brand}>
            <div style={S.brandMark}>N</div>
            NexaERP
          </div>
          <ul className="home-nav-links" style={S.navLinks}>
            {[
              { id: 'features', label: 'Features' },
              { id: 'modules', label: 'Modules' },
              { id: 'how-it-works', label: 'How it works' },
              { id: 'pricing', label: 'Pricing' },
              { id: 'testimonials', label: 'Testimonials' },
              { id: 'contact', label: 'Contact' },
            ].map((item) => (
              <li key={item.id} style={S.navLink} onClick={() => scrollTo(item.id)}>
                {item.label}
              </li>
            ))}
          </ul>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {signedIn && (
              <NavLink
                to="/home"
                style={({ isActive }) => ({
                  ...S.btnText,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  textDecoration: 'none',
                  borderRadius: 100,
                  padding: '8px 12px',
                  color: isActive ? T.green : T.ink3,
                  background: isActive ? T.greenLt : 'transparent',
                })}
              >
                <HomeIcon size={16} aria-hidden="true" />
                Home
              </NavLink>
            )}
            <button type="button" style={S.btnText} onClick={() => navigate('/login')}>Sign in</button>
            <button type="button" style={S.btnText} onClick={() => navigate('/register')}>Create Account</button>
            {signedIn && (
              <button type="button" style={S.btnText} onClick={handleSignOut} disabled={signingOut}>
                {signingOut ? 'Signing out...' : 'Sign out'}
              </button>
            )}
            <button type="button" style={S.btnPill} onClick={() => scrollTo('contact')}>Get Started Free</button>
          </div>
        </nav>

        <BillingConfirmation signedIn={signedIn} sessionPending={sessionPending} />

        {/* ── HERO ────────────────────────────────────────────── */}
        <section className="home-hero" style={{ paddingTop: 155, paddingBottom: 80, paddingLeft: '5vw', paddingRight: '5vw', background: T.cream, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 60, alignItems: 'center', alignContent: 'start', minHeight: '100vh', position: 'relative', overflow: 'hidden' }}>
          <div>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, background: T.greenLt, color: T.green, borderRadius: 100, padding: '6px 14px', fontSize: 13, fontWeight: 600, marginBottom: 28 }}>
              <span style={{ width: 7, height: 7, borderRadius: '50%', background: T.green, animation: 'blink 2s infinite', display: 'inline-block' }} />
              Trusted by 200+ businesses across East Africa
            </div>
            <h1 style={{ fontFamily: "'Fraunces', serif", fontSize: 'clamp(38px,4.5vw,64px)', fontWeight: 700, lineHeight: 1.1, letterSpacing: '-.02em', color: T.ink, marginBottom: 20 }}>
              Run your business{' '}
              <em style={{ fontStyle: 'italic', fontWeight: 400, color: T.greenMid }}>the smart way</em>
              {' '}— all from one place
            </h1>
            <p style={{ fontSize: 17, color: T.ink3, lineHeight: 1.75, maxWidth: 480, marginBottom: 36 }}>
              Finance, payroll, inventory, orders, and procurement — fully integrated, beautifully designed, and built for Kenyan businesses.
            </p>
            <div style={{ display: 'flex', gap: 14, marginBottom: 40 }}>
              <button style={{ ...btn('#fff', T.green), boxShadow: '0 4px 20px rgba(26,107,90,.3)' }} onClick={() => scrollTo('contact')}>Start Free 14-Day Trial</button>
              <button style={{ ...btn(T.ink3, 'none'), border: `1.5px solid ${T.border}`, fontSize: 15 }} onClick={() => scrollTo('how-it-works')}>See how it works</button>
            </div>
            {/* Social proof */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
              <div style={{ display: 'flex' }}>
                {[
                  'https://images.unsplash.com/photo-1531746020798-e6953c6e8e04?w=80&h=80&fit=crop&crop=face',
                  'https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=80&h=80&fit=crop&crop=face',
                  'https://images.unsplash.com/photo-1573497019940-1c28c88b4f3e?w=80&h=80&fit=crop&crop=face',
                  'https://images.unsplash.com/photo-1560250097-0b93528c311a?w=80&h=80&fit=crop&crop=face',
                  'https://images.unsplash.com/photo-1494790108755-2616b612b5ff?w=80&h=80&fit=crop&crop=face',
                ].map((src, i) => (
                  <img key={i} src={src} alt="customer" style={{ width: 36, height: 36, borderRadius: '50%', objectFit: 'cover', marginLeft: i === 0 ? 0 : -10, border: `2.5px solid ${T.cream}` }} />
                ))}
              </div>
              <div>
                <div style={{ color: '#f59e0b', fontSize: 12, letterSpacing: 1 }}>★★★★★</div>
                <div style={{ fontSize: 13, color: T.ink3 }}><strong style={{ color: T.ink }}>4.9/5</strong> from 180+ verified reviews</div>
              </div>
            </div>
          </div>

          {/* Hero photo collage */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gridTemplateRows: '280px 220px', gap: 14, position: 'relative' }}>
            {/* Tall card */}
            <div style={{ gridRow: 'span 2', borderRadius: 24, overflow: 'hidden', position: 'relative' }}>
              <img src="https://images.unsplash.com/photo-1600880292203-757bb62b4baf?w=600&h=600&fit=crop&crop=center" alt="Business team working" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
              <div style={{ position: 'absolute', bottom: 20, left: -20, background: 'rgba(255,255,255,.95)', borderRadius: 14, padding: '12px 16px', boxShadow: '0 8px 32px rgba(28,25,23,.12)' }}>
                <div style={{ fontFamily: "'Fraunces',serif", fontSize: 22, fontWeight: 700, color: T.green }}>↑ 40%</div>
                <div style={{ fontSize: 11, fontWeight: 600, color: T.ink3 }}>Team Efficiency</div>
              </div>
            </div>
            {/* Top right */}
            <div style={{ borderRadius: 24, overflow: 'hidden', position: 'relative' }}>
              <img src="https://images.unsplash.com/photo-1553877522-43269d4ea984?w=400&h=280&fit=crop&crop=center" alt="Finance dashboard" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
              <div style={{ position: 'absolute', top: 16, right: -16, background: 'rgba(255,255,255,.95)', borderRadius: 14, padding: '12px 16px', boxShadow: '0 8px 32px rgba(28,25,23,.12)' }}>
                <div style={{ fontFamily: "'Fraunces',serif", fontSize: 20, fontWeight: 700, color: T.green }}>KES 51M</div>
                <div style={{ fontSize: 11, fontWeight: 600, color: T.ink3 }}>Inventory Value</div>
              </div>
            </div>
            {/* Bottom right */}
            <div style={{ borderRadius: 24, overflow: 'hidden', position: 'relative' }}>
              <img src="https://images.unsplash.com/photo-1521737852567-6949f3f9f2b5?w=400&h=220&fit=crop&crop=center" alt="Team collaboration" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
              <div style={{ position: 'absolute', bottom: 12, right: 8, background: 'rgba(255,255,255,.95)', borderRadius: 14, padding: '10px 14px', boxShadow: '0 8px 32px rgba(28,25,23,.12)' }}>
                <div style={{ fontFamily: "'Fraunces',serif", fontSize: 18, fontWeight: 700, color: T.amber }}>200+</div>
                <div style={{ fontSize: 11, fontWeight: 600, color: T.ink3 }}>Businesses live</div>
              </div>
            </div>
          </div>
        </section>

        {/* ── FEATURES ────────────────────────────────────────── */}
        <section id="features" style={{ padding: '96px 5vw', background: '#fff' }}>
          {[
            {
              tag: 'Finance & Accounting', reverse: false,
              img: 'https://images.unsplash.com/photo-1554224155-6726b3ff858f?w=700&h=500&fit=crop&crop=center',
              h: <>Know exactly <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>where every shilling goes</em></>,
              p: 'Full double-entry accounting with real-time P&L, trial balance, and cash flow. Stop guessing — start knowing.',
              items: ['General ledger with journal entry posting workflow','Accounts Receivable with aging and invoice tracking','Accounts Payable with vendor bills and WHT','Fixed assets with SLM & DBM depreciation','KRA-compliant payroll — PAYE, NSSF, SHIF, Housing Levy'],
            },
            {
              tag: 'Inventory & Stock Control', reverse: true,
              img: 'https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?w=700&h=500&fit=crop&crop=center',
              h: <>Stock that <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>manages itself</em> — across all locations</>,
              p: 'Multi-warehouse stock tracking with automated reorder alerts. Never lose a sale to a stockout again.',
              items: ['3 warehouse support — Nairobi, Mombasa, Kisumu','WAC & FIFO cost valuation methods','Receive, issue, transfer, and adjust stock','Automatic reorder point alerts','Full movement history and audit trail'],
            },
            {
              tag: 'HR & Payroll', reverse: false,
              img: 'https://images.unsplash.com/photo-1542744173-8e7e53415bb0?w=700&h=500&fit=crop&crop=center',
              h: <>Payroll done in <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>minutes, not days</em></>,
              p: 'KRA-compliant payroll with automatic tax calculations. From salaries to statutory filings — fully automated.',
              items: ['2024 PAYE bands auto-calculated','NSSF Tier I & II, SHIF 2.75%, Housing Levy 1.5%','HR → Finance → Pay multi-step approval','P10, NSSF, SHIF statutory report exports','Bank payment file in one click'],
            },
          ].map((f, i) => (
            <div key={i} className="reveal" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 72, alignItems: 'center', marginBottom: i < 2 ? 96 : 0, direction: f.reverse ? 'rtl' : 'ltr' }}>
              <div style={{ borderRadius: 24, overflow: 'hidden', aspectRatio: '4/3', direction: 'ltr' }}>
                <img src={f.img} alt={f.tag} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
              </div>
              <div style={{ direction: 'ltr' }}>
                <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1, textTransform: 'uppercase', color: T.green, marginBottom: 12 }}>{f.tag}</div>
                <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(24px,2.5vw,36px)', fontWeight: 700, lineHeight: 1.15, color: T.ink, marginBottom: 14 }}>{f.h}</h2>
                <p style={{ fontSize: 16, color: T.ink3, lineHeight: 1.75, marginBottom: 24 }}>{f.p}</p>
                <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 28 }}>
                  {f.items.map((item, j) => (
                    <li key={j} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, fontSize: 15, color: T.ink2 }}>
                      <span style={{ width: 20, height: 20, borderRadius: '50%', background: T.greenLt, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 11, color: T.green, flexShrink: 0, marginTop: 1 }}>✓</span>
                      {item}
                    </li>
                  ))}
                </ul>
                <button style={{ ...btn('#fff', T.green, '12px 24px'), fontSize: 14, boxShadow: '0 4px 16px rgba(26,107,90,.25)' }} onClick={() => scrollTo('contact')}>
                  See it in action →
                </button>
              </div>
            </div>
          ))}
        </section>

        {/* ── STATS ───────────────────────────────────────────── */}
        <div style={{ background: T.warm, padding: '80px 5vw', display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 72, alignItems: 'center' }}>
          <div style={{ borderRadius: 24, overflow: 'hidden', aspectRatio: '5/4' }}>
            <img src="https://images.unsplash.com/photo-1522202176988-66273c2fd55f?w=700&h=560&fit=crop&crop=center" alt="Team at work" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
          </div>
          <div>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12, fontWeight: 700, letterSpacing: 1.5, textTransform: 'uppercase', color: T.green, marginBottom: 14 }}>
              <span style={{ width: 18, height: 2, background: T.green, display: 'inline-block', borderRadius: 1 }} /> By the numbers
            </div>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(28px,3vw,44px)', fontWeight: 700, color: T.ink, marginBottom: 40 }}>Businesses <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>thrive</em> on NexaERP</h2>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 28 }}>
              {[
                { val: '200+', label: 'Businesses running on NexaERP today' },
                { val: '40%',  label: 'Average reduction in admin time' },
                { val: '4 hrs',label: 'Average onboarding to go-live' },
                { val: '99.9%',label: 'Uptime across all servers' },
              ].map(s => (
                <div key={s.val}>
                  <div style={{ fontFamily: "'Fraunces',serif", fontSize: 48, fontWeight: 700, color: T.green, lineHeight: 1 }}>{s.val}</div>
                  <div style={{ fontSize: 15, color: T.ink3, marginTop: 6 }}>{s.label}</div>
                  <div style={{ height: 2, width: 32, background: T.greenLt, marginTop: 10, borderRadius: 1 }} />
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* ── PRICING ─────────────────────────────────────────── */}
        <section id="pricing" style={{ padding: '96px 5vw', background: '#fff' }}>
          <div style={{ textAlign: 'center', marginBottom: 48 }}>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(28px,3.5vw,46px)', fontWeight: 700, color: T.ink, lineHeight: 1.12, marginBottom: 14 }}>Simple pricing, <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>no surprises</em></h2>
            <p style={{ fontSize: 17, color: T.muted, maxWidth: 480, margin: '0 auto 32px' }}>All 9 modules included in every plan. No per-module fees.</p>
            {/* Toggle */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 12 }}>
              <span style={{ fontSize: 14, fontWeight: 600, color: T.ink3 }}>Monthly</span>
              <div onClick={() => setAnnual(a => !a)} style={{ width: 48, height: 26, borderRadius: 13, background: T.green, position: 'relative', cursor: 'pointer' }}>
                <div style={{ position: 'absolute', width: 20, height: 20, borderRadius: '50%', background: '#fff', top: 3, left: 3, transition: 'transform .2s', transform: annual ? 'translateX(22px)' : 'translateX(0)', boxShadow: '0 1px 4px rgba(0,0,0,.2)' }} />
              </div>
              <span style={{ fontSize: 14, fontWeight: 600, color: T.ink3 }}>Annual</span>
              <span style={{ background: T.amberLt, color: T.amber, fontSize: 12, fontWeight: 700, padding: '3px 10px', borderRadius: 100 }}>Save 20%</span>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 20, maxWidth: 1000, margin: '0 auto' }}>
            {/* Starter */}
            <div className="reveal" style={{ borderRadius: 24, padding: '32px 28px', border: `1.5px solid ${T.border}` }}>
              <div style={{ fontSize: 12, fontWeight: 800, letterSpacing: 1.5, textTransform: 'uppercase', color: T.muted, marginBottom: 16 }}>Starter</div>
              <div style={{ fontFamily: "'Fraunces',serif", fontSize: 44, fontWeight: 700, color: T.ink, lineHeight: 1 }}>{formatKes(displayMonthly('starter', annual))}</div>
              <div style={{ fontSize: 14, color: T.muted, margin: '8px 0 4px' }}>/ month · For small teams</div>
              <div style={{ fontSize: 13, color: T.ink3, minHeight: 20, marginBottom: 16 }}>{annual ? `Billed annually at ${formatKes(chargeFor('starter', 'annual'), 2)}` : 'Billed each month'}</div>
              <div style={{ height: 1, background: T.border, margin: '20px 0' }} />
              {['Up to 3 users','Finance, Inventory & Payroll','1 warehouse','Basic reporting & CSV','Email support'].map(f => (
                <div key={f} style={{ display: 'flex', gap: 10, fontSize: 14, color: T.ink2, marginBottom: 10 }}><span style={{ color: T.green }}>✓</span>{f}</div>
              ))}
              <button onClick={() => initPayment('starter')} style={{ ...btn(T.ink, 'none', '13px'), width: '100%', border: `2px solid ${T.border}`, marginTop: 8, fontSize: 15 }}>Subscribe</button>
            </div>

            {/* Professional */}
            <div className="reveal" style={{ borderRadius: 24, padding: '32px 28px', background: T.ink, border: 'none', position: 'relative' }}>
              <div style={{ position: 'absolute', top: -14, left: '50%', transform: 'translateX(-50%)', background: T.green, color: '#fff', fontSize: 11, fontWeight: 700, padding: '5px 16px', borderRadius: 100, whiteSpace: 'nowrap' }}>Most Popular</div>
              <div style={{ fontSize: 12, fontWeight: 800, letterSpacing: 1.5, textTransform: 'uppercase', color: 'rgba(255,255,255,.5)', marginBottom: 16 }}>Professional</div>
              <div style={{ fontFamily: "'Fraunces',serif", fontSize: 44, fontWeight: 700, color: '#fff', lineHeight: 1 }}>{formatKes(displayMonthly('professional', annual))}</div>
              <div style={{ fontSize: 14, color: 'rgba(255,255,255,.5)', margin: '8px 0 4px' }}>/ month · For growing SMEs</div>
              <div style={{ fontSize: 13, color: 'rgba(255,255,255,.72)', minHeight: 20, marginBottom: 16 }}>{annual ? `Billed annually at ${formatKes(chargeFor('professional', 'annual'), 2)}` : 'Billed each month'}</div>
              <div style={{ height: 1, background: 'rgba(255,255,255,.12)', margin: '20px 0' }} />
              {['Up to 10 users','All 9 modules included','3 warehouses (NBI, MSA, KSM)','Advanced reporting & PDF','Custom user roles','Priority support (8h response)','KRA statutory report exports'].map(f => (
                <div key={f} style={{ display: 'flex', gap: 10, fontSize: 14, color: 'rgba(255,255,255,.8)', marginBottom: 10 }}><span style={{ color: T.greenMid }}>✓</span>{f}</div>
              ))}
              <button onClick={() => initPayment('professional')} style={{ ...btn('#fff', 'rgba(255,255,255,.12)', '13px'), width: '100%', marginTop: 8, fontSize: 15 }}>Subscribe</button>
            </div>

            {/* Enterprise */}
            <div className="reveal" style={{ borderRadius: 24, padding: '32px 28px', border: `1.5px solid ${T.border}` }}>
              <div style={{ fontSize: 12, fontWeight: 800, letterSpacing: 1.5, textTransform: 'uppercase', color: T.muted, marginBottom: 16 }}>Enterprise</div>
              <div style={{ fontFamily: "'Fraunces',serif", fontSize: 44, fontWeight: 700, color: T.ink, lineHeight: 1 }}>Custom</div>
              <div style={{ fontSize: 14, color: T.muted, margin: '8px 0 20px' }}>For large organisations</div>
              <div style={{ height: 1, background: T.border, margin: '20px 0' }} />
              {['Unlimited users','All 9 modules + custom','Unlimited warehouses','Dedicated account manager','4-hour SLA response','On-premise deployment','Custom API integrations'].map(f => (
                <div key={f} style={{ display: 'flex', gap: 10, fontSize: 14, color: T.ink2, marginBottom: 10 }}><span style={{ color: T.green }}>✓</span>{f}</div>
              ))}
              <button onClick={() => scrollTo('contact')} style={{ ...btn(T.ink, 'none', '13px'), width: '100%', border: `2px solid ${T.border}`, marginTop: 8, fontSize: 15 }}>Talk to sales</button>
            </div>
          </div>
        </section>

        {/* ── MODULES ─────────────────────────────────────────── */}
        <section id="modules" style={{ padding: '96px 5vw', background: T.cream }}>
          <div style={{ textAlign: 'center', marginBottom: 56 }}>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12, fontWeight: 700, letterSpacing: 1.5, textTransform: 'uppercase', color: T.green, marginBottom: 14 }}>
              <span style={{ width: 18, height: 2, background: T.green, display: 'inline-block', borderRadius: 1 }} /> All Modules
            </div>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(28px,3.5vw,46px)', fontWeight: 700, color: T.ink, lineHeight: 1.12 }}>9 modules. <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>One subscription.</em></h2>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 16 }}>
            {MODULES.map((m, i) => (
              <div key={i} className="reveal" style={{ ...card, transition: 'transform .2s, box-shadow .2s' }}
                onMouseEnter={e => { e.currentTarget.style.transform = 'translateY(-3px)'; e.currentTarget.style.boxShadow = '0 8px 32px rgba(28,25,23,.08)'; }}
                onMouseLeave={e => { e.currentTarget.style.transform = 'translateY(0)'; e.currentTarget.style.boxShadow = 'none'; }}>
                <div style={{ fontSize: 28, marginBottom: 12 }}>{m.icon}</div>
                <div style={{ fontFamily: "'Fraunces',serif", fontSize: 17, fontWeight: 700, color: T.ink, marginBottom: 6 }}>{m.name}</div>
                <div style={{ fontSize: 13, color: T.ink3, lineHeight: 1.6, marginBottom: 14 }}>{m.desc}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {m.tags.map(t => <span key={t} style={{ fontSize: 11, fontWeight: 600, color: T.green, background: T.greenLt, borderRadius: 100, padding: '3px 10px' }}>{t}</span>)}
                </div>
              </div>
            ))}
          </div>
        </section>

        <HomeWalkthrough />

        {/* ── TESTIMONIALS ────────────────────────────────────── */}
        <section id="testimonials" className="review-bar" aria-label="Customer stories">
          <div className="review-bar-top">
            <h2>Loved using NexaERP?</h2>
            <button type="button" className="review-leave" aria-haspopup="dialog" aria-expanded={reviewFormOpen} onClick={() => setReviewFormOpen(true)}>
              + Leave a review
            </button>
          </div>
          <div className="review-names">
            {TESTIMONIALS.map((t, i) => (
              <button
                key={t.name}
                type="button"
                className={i === openReview ? 'review-person is-selected' : 'review-person'}
                aria-pressed={i === openReview}
                onClick={() => setOpenReview(i)}
              >
                <span className="review-person-name">{t.name}</span>
                <span className="review-stars" aria-label={`${t.stars} out of 5 stars`}>{'★'.repeat(t.stars)}</span>
              </button>
            ))}
          </div>
          <p className="review-featured" aria-live="polite">
            <span className="review-featured-quote">{TESTIMONIALS[openReview].excerpt}</span>
            <span className="review-featured-role">{TESTIMONIALS[openReview].role}</span>
          </p>
          {reviewFormOpen && (
            <div className="review-modal-backdrop" onClick={() => setReviewFormOpen(false)}>
              <div
                className="review-modal"
                role="dialog"
                aria-modal="true"
                aria-labelledby="review-dialog-title"
                onClick={(event) => event.stopPropagation()}
              >
                <div className="review-modal-head">
                  <h3 id="review-dialog-title">Leave a review</h3>
                  <button type="button" className="review-modal-close" aria-label="Close" onClick={() => setReviewFormOpen(false)}>×</button>
                </div>
                <form id="review-form" className="review-form" onSubmit={submitReview}>
                  <div className="review-fields">
                    <div>
                      <label htmlFor="rv-name">Your Name *</label>
                      <input id="rv-name" type="text" placeholder="Jane Kariuki" style={input} required />
                    </div>
                    <div>
                      <label htmlFor="rv-co">Company</label>
                      <input id="rv-co" type="text" placeholder="Your company" style={input} />
                    </div>
                  </div>
                  <div>
                    <span className="review-field-label">Rating *</span>
                    <div className="review-rating">
                      {[1, 2, 3, 4, 5].map((v) => (
                        <button key={v} type="button" aria-label={`${v} star${v === 1 ? '' : 's'}`} onClick={() => setRating(v)} style={{ color: v <= selectedRating ? T.amber : T.muted }}>★</button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <label htmlFor="rv-msg">Your Review *</label>
                    <textarea id="rv-msg" placeholder="Tell others what you love about NexaERP..." style={{ ...input, minHeight: 64, resize: 'vertical' }} required />
                  </div>
                  <div className="review-form-actions">
                    <button type="submit" style={{ ...btn('#fff', T.green, '8px 16px'), fontSize: 13 }}>Submit Review</button>
                    {reviewSuccess && <span role="status">Thank you! Your review has been submitted.</span>}
                  </div>
                </form>
              </div>
            </div>
          )}
        </section>

        {/* ── FAQ ─────────────────────────────────────────────── */}
        <section id="faq" style={{ padding: '96px 5vw', background: T.cream, display: 'grid', gridTemplateColumns: '1fr 1.6fr', gap: 72, alignItems: 'start' }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1.5, textTransform: 'uppercase', color: T.green, marginBottom: 14 }}>FAQ</div>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(28px,3vw,44px)', fontWeight: 700, color: T.ink, marginBottom: 14 }}>Questions we <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>hear all the time</em></h2>
            <p style={{ fontSize: 16, color: T.muted, marginBottom: 32 }}>Still curious? Send us a message and we'll reply within one business day.</p>
            <button style={{ ...btn('#fff', T.green, '12px 24px'), fontSize: 14, boxShadow: '0 4px 16px rgba(26,107,90,.25)' }} onClick={() => scrollTo('contact')}>Ask us anything →</button>
          </div>
          <div>
            {FAQS.map((f, i) => (
              <div key={i} style={{ borderBottom: `1px solid ${T.border}` }}>
                <div onClick={() => setOpenFaq(openFaq === i ? null : i)} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '20px 0', cursor: 'pointer', fontSize: 16, fontWeight: 600, color: openFaq === i ? T.green : T.ink, gap: 16 }}>
                  {f.q}
                  <span style={{ width: 26, height: 26, borderRadius: '50%', border: `1.5px solid ${T.border}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 16, color: T.muted, flexShrink: 0, transform: openFaq === i ? 'rotate(45deg)' : 'none', transition: 'transform .2s' }}>+</span>
                </div>
                {openFaq === i && <div style={{ fontSize: 15, color: T.muted, lineHeight: 1.7, paddingBottom: 20 }}>{f.a}</div>}
              </div>
            ))}
          </div>
        </section>

        {/* ── CONTACT ─────────────────────────────────────────── */}
        <section id="contact" style={{ padding: '96px 5vw', background: '#fff', display: 'grid', gridTemplateColumns: '1fr 1.2fr', gap: 72, alignItems: 'start' }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1.5, textTransform: 'uppercase', color: T.green, marginBottom: 14 }}>Get In Touch</div>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(28px,3vw,44px)', fontWeight: 700, color: T.ink, marginBottom: 14 }}>Let's talk about <em style={{ fontStyle:'italic',fontWeight:300,color:T.ink3 }}>your business</em></h2>
            <p style={{ fontSize: 16, color: T.muted, marginBottom: 36 }}>Whether you're ready to start or just exploring — we'd love to hear from you.</p>
            {[
              { icon: '📞', title: 'Call us', label: '+254793595836', href: 'tel:+254793595836' },
              { icon: '💬', title: 'WhatsApp', label: 'Chat on WhatsApp', href: 'https://wa.me/254793595836', external: true },
              { icon: '📧', title: 'Email us', label: 'nexaerp.contact@gmail.com', href: 'mailto:nexaerp.contact@gmail.com' },
            ].map((item) => {
              const hovered = hoveredContact === item.title;
              return (
                <a
                  key={item.title}
                  href={item.href}
                  target={item.external ? '_blank' : undefined}
                  rel={item.external ? 'noopener noreferrer' : undefined}
                  onMouseEnter={() => setHoveredContact(item.title)}
                  onMouseLeave={() => setHoveredContact('')}
                  style={{
                    display: 'flex',
                    gap: 14,
                    alignItems: 'center',
                    marginBottom: 16,
                    padding: 8,
                    marginLeft: -8,
                    borderRadius: 14,
                    textDecoration: 'none',
                    color: 'inherit',
                    cursor: 'pointer',
                    background: hovered ? T.cream : 'transparent',
                    transform: hovered ? 'translateX(4px)' : 'none',
                    transition: 'background .2s ease, transform .2s ease',
                  }}
                >
                  <div style={{ width: 44, height: 44, borderRadius: 12, background: hovered ? T.greenLt : T.cream, border: `1px solid ${hovered ? T.green : T.border}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 18, flexShrink: 0, cursor: 'pointer', transition: 'background .2s ease, border-color .2s ease' }}>{item.icon}</div>
                  <div>
                    <div style={{ fontSize: 14, fontWeight: 700, color: hovered ? T.green : T.ink, marginBottom: 2, transition: 'color .2s ease' }}>{item.title}</div>
                    <div style={{ fontSize: 14, color: T.muted }}>{item.label}</div>
                  </div>
                </a>
              );
            })}
          </div>

          <div style={{ background: T.cream, borderRadius: 24, border: `1px solid ${T.border}`, padding: 36, boxShadow: '0 4px 32px rgba(28,25,23,.07)', position: 'relative' }}>
            <form onSubmit={submitContact}>
              <h3 style={{ fontFamily: "'Fraunces',serif", fontSize: 24, fontWeight: 700, color: T.ink, marginBottom: 6 }}>Send us a message</h3>
              <p style={{ fontSize: 14, color: T.muted, marginBottom: 28 }}>
                Tell us what you need, or email{' '}
                <a href="mailto:nexaerp.contact@gmail.com" style={{ color: T.green, fontWeight: 600 }}>nexaerp.contact@gmail.com</a>
                {' '}directly.
              </p>
              <div style={{ position: 'absolute', width: 1, height: 1, margin: -1, overflow: 'hidden', clipPath: 'inset(50%)' }} aria-hidden="true">
                <label htmlFor="company_website">Leave this field blank</label>
                <input id="company_website" name="company_website" tabIndex={-1} autoComplete="off" value={contact.company_website} onChange={updateContact} />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, marginBottom: 14 }}>
                <div><label htmlFor="contact-first-name" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>First Name *</label><input id="contact-first-name" type="text" name="first_name" placeholder="Jane" autoComplete="given-name" value={contact.first_name} onChange={updateContact} style={input} /></div>
                <div><label htmlFor="contact-last-name" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>Last Name *</label><input id="contact-last-name" type="text" name="last_name" placeholder="Kariuki" autoComplete="family-name" value={contact.last_name} onChange={updateContact} style={input} /></div>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, marginBottom: 14 }}>
                <div><label htmlFor="contact-email" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>Email *</label><input id="contact-email" type="email" name="email" placeholder="jane@company.com" autoComplete="email" value={contact.email} onChange={updateContact} style={input} /></div>
                <div><label htmlFor="contact-phone" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>Phone</label><input id="contact-phone" type="tel" name="phone" placeholder="+254 7XX XXX XXX" autoComplete="tel" value={contact.phone} onChange={updateContact} style={input} /></div>
              </div>
              <div style={{ marginBottom: 14 }}><label htmlFor="contact-company" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>Company *</label><input id="contact-company" type="text" name="company" placeholder="Your company name" autoComplete="organization" value={contact.company} onChange={updateContact} style={input} /></div>
              <div style={{ marginBottom: 14 }}>
                <label htmlFor="contact-interest" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>I'm interested in</label>
                <select id="contact-interest" name="interest" value={contact.interest} onChange={updateContact} style={{ ...input }}>
                  {CONTACT_INTERESTS.map((option) => <option key={option} value={option}>{option}</option>)}
                </select>
              </div>
              <div style={{ marginBottom: 20 }}><label htmlFor="contact-message" style={{ fontSize: 13, fontWeight: 600, color: T.ink2, display: 'block', marginBottom: 5 }}>Message *</label><textarea id="contact-message" name="message" placeholder="Tell us about your business..." value={contact.message} onChange={updateContact} style={{ ...input, minHeight: 100, resize: 'vertical' }} /></div>
              {contactError && <p role="alert" style={{ fontSize: 14, color: T.ink, lineHeight: 1.5, marginBottom: 14 }}>{contactError}</p>}
              {contactSuccess && (
                <p
                  role="status"
                  style={{
                    fontSize: 14,
                    color: T.green,
                    lineHeight: 1.5,
                    marginBottom: 14,
                    opacity: contactFading ? 0 : 1,
                    transition: `opacity ${CONTACT_SUCCESS_FADE_MS}ms ease`,
                  }}
                >
                  {contactSuccess}
                </p>
              )}
              <button type="submit" disabled={contactBusy} style={{ ...btn('#fff', T.green), width: '100%', fontSize: 16, boxShadow: '0 4px 16px rgba(26,107,90,.25)', opacity: contactBusy ? 0.7 : 1 }}>{contactBusy ? 'Sending...' : 'Send message'}</button>
            </form>
          </div>
        </section>

        {/* ── CTA STRIP ───────────────────────────────────────── */}
        <div style={{ background: T.green, padding: '80px 5vw', display: 'grid', gridTemplateColumns: '1fr auto', gap: 40, alignItems: 'center' }}>
          <div>
            <h2 style={{ fontFamily: "'Fraunces',serif", fontSize: 'clamp(26px,3vw,44px)', fontWeight: 700, color: '#fff', lineHeight: 1.15, marginBottom: 8 }}>Ready to <em style={{ fontStyle:'italic',fontWeight:300 }}>run your business smarter?</em></h2>
            <p style={{ fontSize: 16, color: 'rgba(255,255,255,.7)' }}>14-day free trial. No credit card required.</p>
          </div>
          <div style={{ display: 'flex', gap: 12, flexShrink: 0 }}>
            <button style={{ ...btn(T.green, '#fff', '14px 28px'), fontSize: 15, whiteSpace: 'nowrap' }} onClick={() => scrollTo('contact')}>Start Free Trial</button>
            <button style={{ ...btn('rgba(255,255,255,.85)', 'none', '13px 26px'), border: '2px solid rgba(255,255,255,.3)', fontSize: 15, whiteSpace: 'nowrap' }} onClick={() => scrollTo('contact')}>Talk to Sales</button>
          </div>
        </div>

        {/* ── FOOTER ──────────────────────────────────────────── */}
        <footer style={{ background: T.ink, padding: '64px 5vw 32px' }}>
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr 1fr 1fr', gap: 48, paddingBottom: 48, borderBottom: '1px solid rgba(255,255,255,.08)', marginBottom: 24 }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 14 }}>
                <div style={{ width: 34, height: 34, borderRadius: 9, background: T.green, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: 16, fontWeight: 800 }}>N</div>
                <span style={{ fontWeight: 800, fontSize: 18, color: '#fff' }}>NexaERP</span>
              </div>
              <p style={{ fontSize: 14, color: 'rgba(255,255,255,.4)', lineHeight: 1.65, maxWidth: 260 }}>The modern business operating system built for East African enterprises.</p>
            </div>
            {[
              { h: 'Product',  links: [
                  { label: 'Features',  id: 'features'  },
                  { label: 'Modules',   id: 'modules'   },
                  { label: 'How it works', id: 'how-it-works' },
                  { label: 'Pricing',   id: 'pricing'   },
                  { label: 'FAQ',       id: 'faq'       },
              ]},
              { h: 'Modules',  links: [
                  { label: 'Finance & GL',  id: 'modules' },
                  { label: 'HR & Payroll',  id: 'modules' },
                  { label: 'Inventory',     id: 'modules' },
                  { label: 'Orders',        id: 'modules' },
                  { label: 'Purchase',      id: 'modules' },
                  { label: 'Reporting',     id: 'modules' },
              ]},
              { h: 'Company',  links: [
                  { label: 'Contact',          id: 'contact'      },
                  { label: 'Request Demo',     id: 'contact'      },
                  { label: 'Customer Reviews', id: 'testimonials' },
                  { label: 'Pricing',          id: 'pricing'      },
              ]},
            ].map(col => (
              <div key={col.h}>
                <h4 style={{ fontSize: 12, fontWeight: 800, letterSpacing: 1, textTransform: 'uppercase', color: 'rgba(255,255,255,.5)', marginBottom: 16 }}>{col.h}</h4>
                <ul style={{ listStyle: 'none' }}>
                  {col.links.map(l => (
                    <li key={l.label} style={{ marginBottom: 10 }}>
                      <span
                        onClick={() => scrollTo(l.id)}
                        style={{ fontSize: 14, color: 'rgba(255,255,255,.35)', cursor: 'pointer', transition: 'color .2s' }}
                        onMouseEnter={e => e.target.style.color = '#2a9070'}
                        onMouseLeave={e => e.target.style.color = 'rgba(255,255,255,.35)'}
                      >{l.label}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <p style={{ fontSize: 13, color: 'rgba(255,255,255,.25)' }}>© 2026 NexaERP. Built in Kenya 🇰🇪 for East Africa.</p>
            <div style={{ display: 'flex', gap: 20 }}>
              {['Privacy','Terms','Security','Support'].map(l => <span key={l} style={{ fontSize: 13, color: 'rgba(255,255,255,.25)', cursor: 'pointer' }}>{l}</span>)}
            </div>
          </div>
        </footer>

        {/* ── PAYMENT MODAL ───────────────────────────────────── */}
        {showPayModal && (
          <div onClick={e => e.target === e.currentTarget && setPayModal(false)} style={{ position: 'fixed', inset: 0, zIndex: 1000, background: 'rgba(28,25,23,.75)', backdropFilter: 'blur(8px)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <div style={{ background: '#fff', borderRadius: 24, padding: 40, maxWidth: 460, width: '90%', position: 'relative', maxHeight: '90vh', overflowY: 'auto', boxShadow: '0 24px 80px rgba(0,0,0,.25)' }}>
              <button onClick={() => setPayModal(false)} style={{ position: 'absolute', top: 14, right: 14, background: 'none', border: 'none', fontSize: 20, cursor: 'pointer', color: T.ink3 }}>✕</button>

              <div style={{ background: T.greenLt, color: T.green, fontSize: 11, fontWeight: 700, padding: '5px 14px', borderRadius: 100, display: 'inline-block', marginBottom: 14 }}>{planCfg[currentPlan]?.badge}</div>
              <h3 style={{ fontFamily: "'Fraunces',serif", fontSize: 24, fontWeight: 700, color: T.ink, marginBottom: 8 }}>
                {signedIn ? 'Confirm subscription' : 'Sign in before paying'}
              </h3>
              <p style={{ fontSize: 14, color: T.muted, lineHeight: 1.6, marginBottom: 12 }}>
                {annual
                  ? `The price on the plan card is ${formatKes(displayMonthly(currentPlan, true))} per month. This payment is ${formatKes(chargeFor(currentPlan, 'annual'), 2)} for the year.`
                  : `This payment is ${formatKes(chargeFor(currentPlan, 'monthly'), 2)} for one month.`}
                {' '}No receipt is issued until NexaERP verifies the payment with Paystack.
              </p>
              {payError && <p style={{ fontSize: 14, color: T.ink, lineHeight: 1.5, marginBottom: 12 }}>{payError}</p>}
              <button
                type="button"
                onClick={startCheckout}
                disabled={payBusy}
                style={{ ...btn('#fff', T.green), width: '100%', fontSize: 15, opacity: payBusy ? 0.7 : 1 }}
                >{signedIn ? (payBusy ? 'Preparing payment...' : 'Proceed to payment') : 'Sign in to subscribe'}</button>
            </div>
          </div>
        )}

        <style>{`
          @keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }
          * { box-sizing: border-box; margin: 0; padding: 0; }
          a { text-decoration: none; color: inherit; }
          .review-bar { max-width: 100%; overflow: hidden; padding: 16px 5vw 14px; background: #fff; border-top: 1px solid #e5ddd5; border-bottom: 1px solid #e5ddd5; display: grid; gap: 8px; }
          .review-bar-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-width: 0; }
          .review-bar-top h2 { font-family: 'Fraunces', serif; font-size: 18px; font-weight: 600; color: #1c1917; line-height: 1.2; }
          .review-leave { flex-shrink: 0; background: #1a6b5a; color: #fff; border: none; border-radius: 100px; padding: 7px 14px; font: inherit; font-size: 13px; font-weight: 700; cursor: pointer; white-space: nowrap; }
          .review-leave:hover { background: #14564a; }
          .review-names { display: flex; align-items: center; overflow-x: auto; max-width: 100%; }
          .review-person { flex: 0 0 auto; display: inline-flex; align-items: center; gap: 6px; background: none; border: none; border-left: 1px solid #e5ddd5; padding: 2px 14px; cursor: pointer; font: inherit; color: #6b5f57; }
          .review-person:first-child { border-left: none; padding-left: 0; }
          .review-person-name { font-size: 13px; font-weight: 700; }
          .review-person:hover .review-person-name, .review-person.is-selected .review-person-name { color: #1a6b5a; }
          .review-person.is-selected { box-shadow: inset 0 -2px 0 #1a6b5a; }
          .review-stars { color: #c8670a; font-size: 11px; letter-spacing: 0.5px; }
          .review-featured { min-width: 0; font-size: 15px; line-height: 1.35; color: #3d3530; }
          .review-featured-quote { font-family: 'Fraunces', serif; font-style: italic; font-weight: 400; color: #1c1917; }
          .review-featured-role { margin-left: 10px; font-size: 12px; color: #6b5f57; }
          .review-modal-backdrop { position: fixed; inset: 0; z-index: 320; background: rgba(28,25,23,.45); display: flex; align-items: center; justify-content: center; padding: 20px; }
          .review-modal { width: min(460px, 100%); background: #fff; border: 1px solid #e5ddd5; border-radius: 16px; padding: 16px 16px 14px; box-shadow: 0 16px 40px rgba(28,25,23,.16); }
          .review-modal-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
          .review-modal-head h3 { font-family: 'Fraunces', serif; font-size: 20px; font-weight: 650; color: #1c1917; }
          .review-modal-close { width: 28px; height: 28px; border-radius: 50%; border: 1px solid #e5ddd5; background: #fff; color: #3d3530; font-size: 18px; line-height: 1; cursor: pointer; }
          .review-modal-close:hover { border-color: #1a6b5a; color: #1a6b5a; }
          .review-form { display: grid; gap: 8px; }
          .review-form label, .review-field-label { font-size: 12px; font-weight: 700; color: #6b5f57; display: block; margin-bottom: 4px; }
          .review-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
          .review-rating { display: flex; gap: 2px; }
          .review-rating button { background: none; border: none; padding: 0; font-size: 18px; line-height: 1; cursor: pointer; }
          .review-form-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
          .review-form-actions span { font-size: 13px; font-weight: 600; color: #1a6b5a; }
          @media (max-width: 900px) {
            .home-nav { height: auto !important; min-height: 70px; flex-wrap: wrap; padding-top: 10px !important; padding-bottom: 10px !important; row-gap: 8px; }
            .home-nav-links { flex: 1 1 100%; order: 3; justify-content: flex-start; }
            .home-hero { padding-top: 180px !important; grid-template-columns: 1fr !important; min-height: auto !important; }
          }
          @media (max-width: 560px) {
            .home-hero { padding-top: 260px !important; }
          }
          @media (max-width: 800px) {
            .review-bar { padding: 12px 16px; }
            .review-names { scroll-snap-type: x mandatory; }
            .review-person { scroll-snap-align: start; }
            .review-featured-role { display: block; margin: 2px 0 0; }
            .review-fields { grid-template-columns: 1fr; }
          }
        `}</style>
      </div>
    </>
  );
};

export default Home;