import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { billingApi } from '../api';
import { formatKes } from '../billingDisplay';

const green = '#1a6b5a';
const ink = '#1c1917';
const muted = '#6b5f57';
const cream = '#faf7f2';
const border = '#e5ddd5';

function formatIsoDate(iso) {
  if (!iso) return '';
  const [year, month, day] = iso.split('-');
  const names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const monthName = names[Number(month) - 1];
  if (!monthName) return iso;
  return `${Number(day)} ${monthName} ${year}`;
}

/**
 * Payment confirmation for a Paystack return on the Home page.
 * A Paystack return only starts a server check. It does not mark the payment paid.
 * Verified receipt history is shown in the dashboard subscription summary.
 */
const BillingConfirmation = ({ signedIn = false, sessionPending = false }) => {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const reference = params.get('reference') || params.get('trxref') || '';
  const [outcome, setOutcome] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [confirmError, setConfirmError] = useState('');
  const [downloadError, setDownloadError] = useState('');

  useEffect(() => {
    if (!signedIn || !reference) return undefined;
    let cancelled = false;
    setConfirming(true);
    setConfirmError('');
    setOutcome(null);
    billingApi.verifyCheckout(reference)
      .then((response) => {
        if (!cancelled) setOutcome(response.data);
      })
      .catch((error) => {
        if (cancelled) return;
        const missing = error && error.response && error.response.status === 404;
        setConfirmError(missing
          ? 'This payment was not found for your account. No receipt was issued.'
          : 'The payment could not be confirmed. No receipt was issued.');
      })
      .finally(() => {
        if (!cancelled) setConfirming(false);
      });
    return () => {
      cancelled = true;
    };
  }, [signedIn, reference]);

  const download = async (number) => {
    setDownloadError('');
    try {
      await billingApi.downloadReceipt(number);
    } catch {
      setDownloadError('The receipt could not be downloaded.');
    }
  };

  if (!reference) return null;

  const receipt = outcome && outcome.receipt && outcome.receipt.status === 'PAID' ? outcome.receipt : null;
  const button = {
    fontFamily: 'inherit',
    fontSize: 14,
    fontWeight: 700,
    color: '#fff',
    background: green,
    border: 'none',
    cursor: 'pointer',
    padding: '12px 22px',
    borderRadius: 100,
  };

  return (
    <section id="billing" style={{ marginTop: 90, padding: '28px 5vw 8px', background: '#fff' }}>
      <div style={{ maxWidth: 760, margin: '0 auto', background: cream, border: `1px solid ${border}`, borderRadius: 20, padding: 28 }}>
        <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1.2, textTransform: 'uppercase', color: green, marginBottom: 8 }}>Billing</div>
        {reference && !signedIn && sessionPending && (
          <p style={{ color: muted, fontSize: 15 }}>
            Confirming your session. This payment is checked with Paystack after sign-in. Returning from Paystack does not create a receipt.
          </p>
        )}
        {reference && !signedIn && !sessionPending && (
          <>
            <h2 style={{ fontSize: 24, color: ink, marginBottom: 8 }}>Sign in to confirm this payment</h2>
            <p style={{ color: muted, fontSize: 15, marginBottom: 16 }}>
              Returning from Paystack does not create a receipt.
            </p>
            <button type="button" style={button} onClick={() => navigate('/login')}>Sign in</button>
          </>
        )}
        {reference && signedIn && confirming && (
          <p style={{ color: muted, fontSize: 15 }}>
            Confirming this payment with Paystack. Opening this page does not mean it was paid.
          </p>
        )}
        {reference && signedIn && confirmError && (
          <p style={{ color: ink, fontSize: 15 }}>{confirmError}</p>
        )}
        {receipt && (
          <>
            <h2 style={{ fontSize: 24, color: ink, marginBottom: 8 }}>Payment confirmed</h2>
            <p style={{ color: muted, fontSize: 15, marginBottom: 14 }}>
              {receipt.plan_label} · {receipt.interval_label} · {formatKes(receipt.amount_kes, 2)} · {formatIsoDate(receipt.paid_on)} · {receipt.status}
            </p>
            <p style={{ color: ink, fontSize: 14, marginBottom: 6 }}>Receipt {receipt.number}</p>
            <p style={{ color: muted, fontSize: 14, marginBottom: 6 }}>{receipt.customer_name} · {receipt.customer_email}</p>
            <p style={{ color: muted, fontSize: 14, marginBottom: 6 }}>Paystack reference {receipt.paystack_reference}</p>
            <p style={{ color: muted, fontSize: 14, marginBottom: 16 }}>
              Coverage {formatIsoDate(receipt.coverage_start)} to {formatIsoDate(receipt.coverage_end)}
            </p>
            <button type="button" style={button} onClick={() => download(receipt.number)}>Download Receipt</button>
          </>
        )}
        {reference && signedIn && outcome && !receipt && !confirming && !confirmError && (
          <p style={{ color: ink, fontSize: 15 }}>
            {outcome.status === 'pending'
              ? 'Paystack has not confirmed this payment. No receipt was issued.'
              : 'This payment was not verified. No receipt was issued.'}
          </p>
        )}
        {downloadError && <p style={{ color: ink, fontSize: 14, marginTop: 12 }}>{downloadError}</p>}
      </div>
    </section>
  );
};

export default BillingConfirmation;
