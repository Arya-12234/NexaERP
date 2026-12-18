import React, { useState } from 'react';

const GREEN = '#1a6b5a';
const GREEN_MID = '#2a9070';
const GREEN_LT = '#e6f7f4';
const CREAM = '#faf7f2';
const INK = '#1c1917';
const INK2 = '#3d3530';
const INK3 = '#6b5f57';
const BORDER = '#e5ddd5';
const AMBER = '#c8670a';
const AMBER_LT = '#fef3e2';

const STAGES = [
  {
    id: 'overview',
    step: 'Manage your business',
    title: 'Business Overview',
    summary: 'The dashboard brings inventory, orders, purchasing, and finance totals into one view so a manager can see what needs attention.',
    points: [
      'Open the ERP dashboard after signing in.',
      'Review inventory value, open orders, and payable and receivable totals.',
      'Use the alerts and quick actions to move into the module that needs work.',
    ],
  },
  {
    id: 'operations',
    step: 'Manage daily operations',
    title: 'Procurement, inventory, and orders',
    summary: 'Purchasing, stock, and sales are recorded as their own documents. Each one keeps a history of what was requested, received, quoted, or delivered.',
    points: [
      'Purchase starts with a requisition, then a purchase order and a goods received note.',
      'Inventory records receipts, issues, transfers, and adjustments by warehouse.',
      'Orders move from quotation to sales order to delivery, and an approved sales order can create an accounts receivable invoice.',
    ],
  },
  {
    id: 'finance',
    step: 'Control your finances',
    title: 'Ledger, payables, receivables, and approvals',
    summary: 'Operational documents feed the ledger. Authorized users post balanced journals and approve payables and payroll before money moves.',
    points: [
      'The chart of accounts lists active accounts. Balances come from posted journals.',
      'A journal entry must balance before it can be posted.',
      'Accounts payable bills and payroll runs follow approval steps. Accounts receivable tracks invoices and collections.',
    ],
  },
  {
    id: 'people',
    step: 'Manage people and performance',
    title: 'Payroll, reports, and oversight',
    summary: 'Payroll runs through HR and Finance approval. Reporting and the dashboard give management the figures those records produce.',
    points: [
      'Payroll calculates PAYE, NSSF, SHIF, and Housing Levy, then waits for HR and Finance approval before it is paid.',
      'Reporting includes the executive summary, aging, and inventory valuation.',
      'Managers use those reports, not a separate scorecard, to review performance.',
    ],
  },
];

function DemoNote() {
  return (
    <p style={{ margin: '0 0 12px', fontSize: 11, fontWeight: 700, letterSpacing: 0.4, textTransform: 'uppercase', color: AMBER }}>
      Demonstration data
    </p>
  );
}

function OverviewPreview() {
  const cards = [
    ['Inventory value', 'KES 4.2M'],
    ['Open orders', '18'],
    ['Payables', 'KES 860K'],
    ['Receivables', 'KES 1.1M'],
  ];
  return (
    <div>
      <DemoNote />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))', gap: 10 }}>
        {cards.map(([label, value]) => (
          <div key={label} style={{ background: CREAM, borderRadius: 12, padding: '12px 14px' }}>
            <div style={{ fontSize: 11, color: INK3 }}>{label}</div>
            <div style={{ fontSize: 18, fontWeight: 700, color: INK, marginTop: 4 }}>{value}</div>
          </div>
        ))}
      </div>
      <div style={{ marginTop: 12, background: '#fff', border: `1px solid ${BORDER}`, borderRadius: 12, padding: 12 }}>
        <div style={{ fontSize: 12, fontWeight: 700, color: INK, marginBottom: 8 }}>Needs attention</div>
        {['3 products at or below reorder point', '2 bills awaiting finance approval', '1 payroll run awaiting HR approval'].map((item) => (
          <div key={item} style={{ fontSize: 13, color: INK2, padding: '6px 0', borderTop: `1px solid ${BORDER}` }}>{item}</div>
        ))}
      </div>
    </div>
  );
}

function OperationsPreview() {
  const lanes = [
    ['Procurement', ['Requisition', 'Purchase order', 'Goods received']],
    ['Inventory', ['Receive stock', 'Transfer', 'Reorder alert']],
    ['Orders', ['Quotation', 'Sales order', 'Delivery']],
  ];
  return (
    <div>
      <DemoNote />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 10 }}>
        {lanes.map(([title, steps]) => (
          <div key={title} style={{ background: CREAM, borderRadius: 12, padding: 12 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: GREEN, marginBottom: 8 }}>{title}</div>
            {steps.map((step, index) => (
              <div key={step} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13, color: INK2, marginTop: 6 }}>
                <span style={{ width: 18, height: 18, borderRadius: '50%', background: index === steps.length - 1 ? GREEN : GREEN_LT, color: index === steps.length - 1 ? '#fff' : GREEN, fontSize: 10, fontWeight: 700, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>{index + 1}</span>
                {step}
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

function FinancePreview() {
  return (
    <div>
      <DemoNote />
      <div className="walk-finance-grid" style={{ display: 'grid', gridTemplateColumns: '1.2fr 0.8fr', gap: 10 }}>
        <div style={{ border: `1px solid ${BORDER}`, borderRadius: 12, overflow: 'hidden' }}>
          <div style={{ display: 'grid', gridTemplateColumns: '70px 1fr 80px', gap: 8, padding: '8px 12px', background: CREAM, fontSize: 11, fontWeight: 700, color: INK3 }}>
            <span>Code</span><span>Account</span><span>Type</span>
          </div>
          {[
            ['1000', 'Cash', 'Asset'],
            ['1200', 'Accounts receivable', 'Asset'],
            ['2000', 'Accounts payable', 'Liability'],
            ['4000', 'Sales', 'Revenue'],
          ].map((row) => (
            <div key={row[0]} style={{ display: 'grid', gridTemplateColumns: '70px 1fr 80px', gap: 8, padding: '8px 12px', borderTop: `1px solid ${BORDER}`, fontSize: 12, color: INK2 }}>
              {row.map((cell) => <span key={cell}>{cell}</span>)}
            </div>
          ))}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ background: CREAM, borderRadius: 12, padding: 12, fontSize: 12, color: INK2 }}>
            <div style={{ fontWeight: 700, color: INK, marginBottom: 6 }}>Journal, balanced</div>
            <div>Debit 1000 Cash · KES 15,000</div>
            <div>Credit 4000 Sales · KES 15,000</div>
          </div>
          <div style={{ background: AMBER_LT, borderRadius: 12, padding: 12, fontSize: 12, color: INK2 }}>
            <div style={{ fontWeight: 700, color: AMBER, marginBottom: 6 }}>Awaiting approval</div>
            <div>Vendor bill · Finance</div>
            <div>Payroll run · HR, then Finance</div>
          </div>
        </div>
      </div>
    </div>
  );
}

function PeoplePreview() {
  const steps = ['Draft', 'Submitted', 'Approved HR', 'Approved Finance', 'Paid'];
  return (
    <div>
      <DemoNote />
      <div style={{ fontSize: 12, fontWeight: 700, color: INK, marginBottom: 8 }}>Payroll run</div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 12 }}>
        {steps.map((step, index) => (
          <span key={step} style={{ fontSize: 12, fontWeight: 600, color: index === 2 ? '#fff' : GREEN, background: index === 2 ? GREEN : GREEN_LT, borderRadius: 100, padding: '5px 10px' }}>{step}</span>
        ))}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 10 }}>
        {[
          ['Executive summary', 'Revenue, expenses, and net income'],
          ['Aging', 'Open payables and receivables'],
          ['Inventory valuation', 'Stock value by costing method'],
        ].map(([title, detail]) => (
          <div key={title} style={{ background: CREAM, borderRadius: 12, padding: 12 }}>
            <div style={{ fontSize: 13, fontWeight: 700, color: INK }}>{title}</div>
            <div style={{ fontSize: 12, color: INK3, marginTop: 4 }}>{detail}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

const PREVIEWS = [OverviewPreview, OperationsPreview, FinancePreview, PeoplePreview];

export default function HomeWalkthrough() {
  const [index, setIndex] = useState(0);
  const stage = STAGES[index];
  const Preview = PREVIEWS[index];

  const choose = (next) => {
    setIndex(Math.max(0, Math.min(STAGES.length - 1, next)));
  };

  const onTabKey = (event) => {
    const forward = event.key === 'ArrowRight';
    const backward = event.key === 'ArrowLeft';
    if (!forward && !backward) return;
    event.preventDefault();
    const next = Math.max(0, Math.min(STAGES.length - 1, index + (forward ? 1 : -1)));
    choose(next);
    window.requestAnimationFrame(() => {
      const tab = document.getElementById(`walk-tab-${STAGES[next].id}`);
      if (tab) tab.focus();
    });
  };

  return (
    <section id="how-it-works" style={{ padding: '96px 5vw', background: CREAM }}>
      <style>{`
        .walk-layout { display: grid; grid-template-columns: minmax(220px, 280px) 1fr; gap: 28px; align-items: start; }
        .walk-panel { transition: opacity .25s ease; }
        .walk-finance { display: block; }
        @media (max-width: 800px) {
          .walk-layout { grid-template-columns: 1fr; }
          .walk-steps { display: grid !important; grid-template-columns: 1fr 1fr; }
        }
        @media (max-width: 560px) {
          .walk-steps { grid-template-columns: 1fr !important; }
          .walk-finance-grid { grid-template-columns: 1fr !important; }
        }
        @media (prefers-reduced-motion: reduce) {
          .walk-panel { transition: none; }
        }
      `}</style>
      <div style={{ maxWidth: 1100, margin: '0 auto' }}>
        <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1.5, textTransform: 'uppercase', color: GREEN, marginBottom: 14 }}>How NexaERP works</div>
        <h2 style={{ fontFamily: "'Fraunces', serif", fontSize: 'clamp(28px, 3.5vw, 46px)', fontWeight: 700, color: INK, lineHeight: 1.12, marginBottom: 14 }}>
          See How NexaERP Works
        </h2>
        <p style={{ fontSize: 17, color: INK3, lineHeight: 1.7, maxWidth: 680, marginBottom: 36 }}>
          One connected platform to manage your business operations, finances, people, and performance. Here&apos;s how NexaERP brings everything together.
        </p>

        <div className="walk-layout">
          <div className="walk-steps" role="tablist" aria-label="Product walkthrough" onKeyDown={onTabKey} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {STAGES.map((item, itemIndex) => {
              const selected = itemIndex === index;
              return (
                <button
                  key={item.id}
                  id={`walk-tab-${item.id}`}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  aria-controls={`walk-panel-${item.id}`}
                  tabIndex={selected ? 0 : -1}
                  onClick={() => choose(itemIndex)}
                  style={{
                    textAlign: 'left',
                    border: `1.5px solid ${selected ? GREEN : BORDER}`,
                    background: selected ? '#fff' : 'transparent',
                    color: INK,
                    borderRadius: 14,
                    padding: '12px 14px',
                    cursor: 'pointer',
                    fontFamily: 'inherit',
                  }}
                >
                  <div style={{ fontSize: 11, fontWeight: 700, color: GREEN, letterSpacing: 0.4 }}>Stage {itemIndex + 1}</div>
                  <div style={{ fontSize: 14, fontWeight: 700, marginTop: 2 }}>{item.step}</div>
                </button>
              );
            })}
          </div>

          <div
            key={stage.id}
            className="walk-panel"
            id={`walk-panel-${stage.id}`}
            role="tabpanel"
            aria-labelledby={`walk-tab-${stage.id}`}
            style={{ background: '#fff', border: `1px solid ${BORDER}`, borderRadius: 24, padding: 24, boxShadow: '0 10px 30px rgba(28,25,23,.05)' }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'baseline', flexWrap: 'wrap', marginBottom: 8 }}>
              <h3 style={{ fontFamily: "'Fraunces', serif", fontSize: 28, fontWeight: 700, color: INK, margin: 0 }}>{stage.title}</h3>
              <span aria-live="polite" style={{ fontSize: 12, fontWeight: 700, color: INK3 }}>Step {index + 1} of {STAGES.length}</span>
            </div>
            <div aria-hidden="true" style={{ height: 4, background: GREEN_LT, borderRadius: 4, margin: '12px 0 16px', overflow: 'hidden' }}>
              <div style={{ width: `${((index + 1) / STAGES.length) * 100}%`, height: '100%', background: GREEN_MID }} />
            </div>
            <p style={{ fontSize: 15, color: INK3, lineHeight: 1.7, marginBottom: 16 }}>{stage.summary}</p>
            <Preview />
            <ul style={{ listStyle: 'none', margin: '16px 0 0', display: 'flex', flexDirection: 'column', gap: 8 }}>
              {stage.points.map((point) => (
                <li key={point} style={{ fontSize: 14, color: INK2, lineHeight: 1.5 }}>{point}</li>
              ))}
            </ul>
            <div style={{ display: 'flex', gap: 10, marginTop: 20, flexWrap: 'wrap' }}>
              <button type="button" onClick={() => choose(index - 1)} disabled={index === 0} style={controlStyle(index === 0)}>Previous</button>
              <button type="button" onClick={() => choose(index + 1)} disabled={index === STAGES.length - 1} style={controlStyle(index === STAGES.length - 1, true)}>Next</button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function controlStyle(disabled, filled) {
  return {
    fontFamily: 'inherit',
    fontSize: 14,
    fontWeight: 700,
    color: filled ? '#fff' : INK,
    background: filled ? GREEN : 'transparent',
    border: filled ? 'none' : `1.5px solid ${BORDER}`,
    borderRadius: 100,
    padding: '10px 18px',
    cursor: disabled ? 'default' : 'pointer',
    opacity: disabled ? 0.45 : 1,
  };
}
