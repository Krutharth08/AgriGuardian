// Pure helpers for the shop and drone-operator order inbox (no DOM). Unit-tested in
// tests/frontend/partner_inbox.test.mjs.
import { TERMINAL_STATUSES } from './logic.js';

/** Order statuses in which the partner still has work or is waiting on someone else. */
const DONE = new Set(['FLIGHT_COMPLETED', 'CLOSED']);

/** Actions the server says this partner can take now (load for shops; survey/spray plans for operators). */
const ACTION_KEYS = { store: ['load'], operator: ['generate_survey', 'generate_spray'] };

export function needsMyAction(order, context) {
  const allowed = Array.isArray(order?.allowed_actions) ? order.allowed_actions : [];
  return (ACTION_KEYS[context] || []).some(key => allowed.includes(key));
}

/** Splits a partner's orders into the inbox tabs. Newest first inside each tab. */
export function orderBuckets(orders, context) {
  const sorted = [...(orders || [])].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
  const buckets = { action: [], progress: [], done: [], cancelled: [] };
  for (const order of sorted) {
    if (order.status === 'CANCELLED') buckets.cancelled.push(order);
    else if (DONE.has(order.status) || TERMINAL_STATUSES.has(order.status)) buckets.done.push(order);
    else if (needsMyAction(order, context)) buckets.action.push(order);
    else buckets.progress.push(order);
  }
  return buckets;
}

/** Counts for the summary tiles. */
export function inboxCounts(offers, orders, context) {
  const buckets = orderBuckets(orders, context);
  return {
    requests: (offers || []).length,
    action: buckets.action.length,
    progress: buckets.progress.length,
    done: buckets.done.length,
  };
}

/** Seconds until an offer expires (never negative), or null when unknown. */
export function secondsLeft(expiresAt, now = Date.now()) {
  const end = Date.parse(expiresAt || '');
  if (!Number.isFinite(end)) return null;
  return Math.max(0, Math.round((end - now) / 1000));
}

/** "mm:ss" for a countdown; "0:00" when expired. */
export function countdownText(seconds) {
  if (seconds === null || seconds === undefined) return '';
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`;
}

/** Offer ids that were not in the previous refresh (for the "new request" alert). */
export function newOfferIds(previousIds, offers) {
  const before = new Set(previousIds || []);
  return (offers || []).map(offer => offer.offer_id).filter(id => id && !before.has(id));
}

/** Stock list search: matches ingredient, formulation, trade name, crop or target; grouped by crop. */
export function groupProducts(products, query = '') {
  const needle = query.trim().toLowerCase();
  const groups = new Map();
  for (const product of products || []) {
    const haystack = [product.active_ingredient, product.formulation, product.trade_name, product.crop, product.target_condition, product.product_key]
      .filter(Boolean).join(' ').toLowerCase();
    if (needle && !haystack.includes(needle)) continue;
    const crop = product.crop || '—';
    if (!groups.has(crop)) groups.set(crop, []);
    groups.get(crop).push(product);
  }
  return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([crop, items]) => ({ crop, items }));
}
