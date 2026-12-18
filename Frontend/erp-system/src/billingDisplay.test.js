import { chargeFor, displayMonthly, formatKes, paystackCheckoutUrl } from './billingDisplay';

test('annual checkout charges twelve discounted months', () => {
  expect(chargeFor('starter', 'annual')).toBe(6800 * 12);
  expect(chargeFor('professional', 'annual')).toBe(14800 * 12);
  expect(displayMonthly('starter', true)).toBe(6800);
  expect(displayMonthly('professional', false)).toBe(18500);
  expect(chargeFor('enterprise', 'monthly')).toBeNull();
  expect(formatKes(81600, 2)).toBe('KES 81,600.00');
});

test('only the Paystack hosted checkout page can be opened', () => {
  expect(paystackCheckoutUrl('https://checkout.paystack.com/abc')).toBe('https://checkout.paystack.com/abc');
  expect(paystackCheckoutUrl('http://checkout.paystack.com/abc')).toBe('');
  expect(paystackCheckoutUrl('https://evil.example/checkout.paystack.com')).toBe('');
  expect(paystackCheckoutUrl('https://checkout.paystack.com.evil.example/abc')).toBe('');
  expect(paystackCheckoutUrl('https://user:pass@checkout.paystack.com/abc')).toBe('');
});
