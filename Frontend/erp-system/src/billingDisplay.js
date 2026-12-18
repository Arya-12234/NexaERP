export const PLAN_CHARGES = {
  starter: { monthly: 8500, annual: 81600, annualMonthly: 6800 },
  professional: { monthly: 18500, annual: 177600, annualMonthly: 14800 },
};

export function chargeFor(plan, interval) {
  const row = PLAN_CHARGES[plan];
  if (!row || (interval !== 'monthly' && interval !== 'annual')) return null;
  return row[interval];
}

export function displayMonthly(plan, annual) {
  const row = PLAN_CHARGES[plan];
  if (!row) return null;
  return annual ? row.annualMonthly : row.monthly;
}

export function formatKes(value, digits = 0) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return 'KES';
  const [whole, cents] = amount.toFixed(digits).split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return cents === undefined ? `KES ${grouped}` : `KES ${grouped}.${cents}`;
}

export function paystackCheckoutUrl(value) {
  if (typeof value !== 'string') return '';
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.hostname !== 'checkout.paystack.com') return '';
    if (url.username || url.password) return '';
    return url.toString();
  } catch {
    return '';
  }
}
