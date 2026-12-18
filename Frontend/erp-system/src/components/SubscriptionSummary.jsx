import React, { useEffect, useState } from 'react';
import { billingApi } from '../api';
import { formatKes } from '../billingDisplay';

const C = {
  accent: '#2fb8a0',
  accentDim: '#e6f7f4',
  bg: '#f0f4f8',
  card: '#ffffff',
  text: '#1a2e35',
  muted: '#7a9199',
  border: '#e2eaed',
};

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function formatIsoDate(iso) {
  if (!iso) return '—';
  const [year, month, day] = String(iso).slice(0, 10).split('-');
  const monthName = MONTHS[Number(month) - 1];
  if (!monthName || !day || !year) return String(iso);
  return `${Number(day)} ${monthName} ${year}`;
}

function formatMoney(receipt) {
  const currency = String(receipt.currency || '').trim();
  if (currency === 'KES') return formatKes(receipt.amount_kes, 2);
  const amount = Number(receipt.amount_kes);
  if (!Number.isFinite(amount)) return currency || '—';
  const formatted = amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${currency} ${formatted}` : formatted;
}

function verifiedReceipts(rows) {
  if (!Array.isArray(rows)) return [];
  return rows
    .filter((row) => row && row.status === 'PAID' && row.number)
    .slice()
    .sort((a, b) => {
      const byDate = String(b.paid_on || '').localeCompare(String(a.paid_on || ''));
      if (byDate !== 0) return byDate;
      return String(b.number).localeCompare(String(a.number));
    });
}

function Fact({ label, value }) {
  return (
    <div className="nexa-sub-fact">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

const SubscriptionSummary = () => {
  const [receipts, setReceipts] = useState([]);
  const [phase, setPhase] = useState('loading');
  const [downloadError, setDownloadError] = useState('');
  const [downloading, setDownloading] = useState('');

  useEffect(() => {
    let cancelled = false;
    billingApi.listReceipts()
      .then((response) => {
        if (cancelled) return;
        setReceipts(verifiedReceipts(response && response.data));
        setPhase('ready');
      })
      .catch(() => {
        if (cancelled) return;
        setReceipts([]);
        setPhase('error');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const download = async (number) => {
    setDownloadError('');
    setDownloading(number);
    try {
      await billingApi.downloadReceipt(number);
    } catch {
      setDownloadError('The receipt could not be downloaded.');
    } finally {
      setDownloading('');
    }
  };

  const latest = receipts[0] || null;
  const earlier = receipts.slice(1);

  return (
    <section className="nexa-sub-card" aria-label="Subscription summary">
      <style>{`
        .nexa-sub-card { min-width: 0; max-width: 100%; background: ${C.card}; border: 1px solid ${C.border}; border-radius: 14px; padding: 16px 18px; box-shadow: 0 1px 6px rgba(0,0,0,.06); }
        .nexa-sub-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
        .nexa-sub-title { margin: 0; font-weight: 600; font-size: 13px; color: ${C.text}; }
        .nexa-sub-status { font-size: 11px; font-weight: 700; letter-spacing: .04em; color: ${C.accent}; background: ${C.accentDim}; border-radius: 999px; padding: 4px 10px; }
        .nexa-sub-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 16px; margin: 0; }
        .nexa-sub-fact { min-width: 0; background: ${C.bg}; border-radius: 8px; padding: 8px 10px; }
        .nexa-sub-fact dt { margin: 0; font-size: 10px; color: ${C.muted}; font-weight: 500; }
        .nexa-sub-fact dd { margin: 3px 0 0; font-size: 13px; font-weight: 700; color: ${C.text}; overflow-wrap: anywhere; }
        .nexa-sub-note { margin: 0; font-size: 13px; color: ${C.muted}; line-height: 1.5; }
        .nexa-sub-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
        .nexa-sub-download { font-family: inherit; font-size: 12px; font-weight: 700; color: #fff; background: ${C.accent}; border: none; border-radius: 8px; padding: 8px 12px; cursor: pointer; }
        .nexa-sub-download:disabled { opacity: .7; cursor: default; }
        .nexa-sub-error { margin: 8px 0 0; font-size: 12px; color: ${C.text}; }
        .nexa-sub-history { margin-top: 14px; border-top: 1px solid ${C.border}; padding-top: 10px; }
        .nexa-sub-history-title { margin: 0 0 6px; font-size: 11px; font-weight: 600; color: ${C.muted}; }
        .nexa-sub-history-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; padding: 8px 0; border-top: 1px solid ${C.border}; }
        .nexa-sub-history-row:first-of-type { border-top: none; }
        .nexa-sub-history-copy { min-width: 0; }
        .nexa-sub-history-number { font-size: 12px; font-weight: 700; color: ${C.text}; overflow-wrap: anywhere; }
        .nexa-sub-history-meta { font-size: 11px; color: ${C.muted}; overflow-wrap: anywhere; }
        .nexa-sub-history .nexa-sub-download { background: transparent; color: ${C.accent}; border: 1px solid ${C.accent}; padding: 6px 10px; }
        @media (max-width: 720px) {
          .nexa-sub-grid { grid-template-columns: 1fr; }
          .nexa-sub-history-row { align-items: flex-start; }
        }
      `}</style>
      <div className="nexa-sub-head">
        <p className="nexa-sub-title">Subscription</p>
        {latest && <span className="nexa-sub-status">{latest.status}</span>}
      </div>
      {phase === 'loading' && <p className="nexa-sub-note">Loading subscription…</p>}
      {phase === 'error' && (
        <p className="nexa-sub-note">Subscription details could not be loaded. No payment status is shown.</p>
      )}
      {phase === 'ready' && !latest && (
        <p className="nexa-sub-note">No verified subscription payment yet.</p>
      )}
      {latest && (
        <>
          <dl className="nexa-sub-grid">
            <Fact label="Plan" value={latest.plan_label || latest.plan} />
            <Fact label="Billing" value={latest.interval_label || latest.interval} />
            <Fact label="Amount paid" value={formatMoney(latest)} />
            <Fact label="Paid on" value={formatIsoDate(latest.paid_on)} />
            <Fact label="Coverage" value={`${formatIsoDate(latest.coverage_start)} – ${formatIsoDate(latest.coverage_end)}`} />
            <Fact label="Receipt" value={latest.number} />
          </dl>
          <div className="nexa-sub-actions">
            <button
              type="button"
              className="nexa-sub-download"
              disabled={downloading === latest.number}
              onClick={() => download(latest.number)}
              aria-label={`Download Receipt ${latest.number}`}
            >
              {downloading === latest.number ? 'Downloading…' : 'Download Receipt'}
            </button>
          </div>
        </>
      )}
      {downloadError && <p className="nexa-sub-error">{downloadError}</p>}
      {earlier.length > 0 && (
        <div className="nexa-sub-history">
          <p className="nexa-sub-history-title">Receipt history</p>
          {earlier.map((row) => (
            <div key={row.number} className="nexa-sub-history-row">
              <div className="nexa-sub-history-copy">
                <div className="nexa-sub-history-number">{row.number}</div>
                <div className="nexa-sub-history-meta">
                  {row.plan_label || row.plan} · {row.interval_label || row.interval} · {formatMoney(row)} · {formatIsoDate(row.paid_on)}
                </div>
              </div>
              <button
                type="button"
                className="nexa-sub-download"
                disabled={downloading === row.number}
                onClick={() => download(row.number)}
                aria-label={`Download Receipt ${row.number}`}
              >
                Download Receipt
              </button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
};

export default SubscriptionSummary;
