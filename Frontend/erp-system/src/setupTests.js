// jest-dom adds custom jest matchers for asserting on DOM nodes.
// allows you to do things like:
// expect(element).toHaveTextContent(/react/i)
// learn more: https://github.com/testing-library/jest-dom
import { TextDecoder, TextEncoder } from 'util';
import '@testing-library/jest-dom';

// Jest 27 uses jsdom 16, which does not provide the encoding globals
// constructed while the react-router CommonJS build loads.
if (typeof globalThis.TextEncoder !== 'function') {
  globalThis.TextEncoder = TextEncoder;
}
if (typeof globalThis.TextDecoder !== 'function') {
  globalThis.TextDecoder = TextDecoder;
}
