// Order inbox for shopkeepers and drone operators: summary tiles, tabs, live refresh with a "new request"
// alert, and offer countdowns. Text is set with textContent via el(); data comes from the existing APIs.
import { countdownText, groupProducts, inboxCounts, newOfferIds, orderBuckets, secondsLeft } from './inbox-logic.js';
import { el, t } from './dom.js';
import { orderList } from './orders.js';

const REFRESH_MS = 30000;
let refreshTimer = null;
let tickTimer = null;

/** Four tiles: new requests, needs your action, in progress, completed. */
export function summaryTiles(counts) {
  const tile = (key, value, tone) => el('div', { class: `inbox-tile inbox-tile-${tone}` },
    el('b', { class: 'inbox-tile-value', text: String(value) }), el('span', { text: t(key) }));
  return el('section', { class: 'inbox-tiles', attrs: { 'aria-label': t('inbox_summary') } },
    tile('inbox_requests', counts.requests, counts.requests ? 'alert' : 'calm'),
    tile('inbox_action', counts.action, counts.action ? 'warn' : 'calm'),
    tile('inbox_progress', counts.progress, 'calm'),
    tile('inbox_done', counts.done, 'calm'));
}

/** Tabbed order list: Needs your action / In progress / Completed / Cancelled. */
export function orderTabs(orders, context, hrefFor) {
  const buckets = orderBuckets(orders, context);
  const tabs = [['action', 'inbox_tab_action'], ['progress', 'inbox_tab_progress'], ['done', 'inbox_tab_done'], ['cancelled', 'inbox_tab_cancelled']];
  const start = tabs.find(([key]) => buckets[key].length)?.[0] || 'action';
  const body = el('div', { class: 'inbox-tab-body' });
  const bar = el('div', { class: 'inbox-tabs', attrs: { role: 'tablist' } });
  const show = key => {
    for (const button of bar.children) button.setAttribute('aria-selected', String(button.dataset.key === key));
    body.replaceChildren(orderList(buckets[key], hrefFor, t(`inbox_empty_${key}`)));
  };
  for (const [key, label] of tabs) {
    const button = el('button', { class: 'inbox-tab', text: `${t(label)} (${buckets[key].length})`, attrs: { type: 'button', role: 'tab' } });
    button.dataset.key = key;
    button.addEventListener('click', () => show(key));
    bar.append(button);
  }
  show(start);
  return el('section', { class: 'drone-panel inbox-orders' }, el('h2', { text: t('inbox_orders_title') }), bar, body);
}

/** Live "expires in m:ss" text for every [data-expires] element on the page; stops when the route changes. */
export function startCountdowns(route) {
  clearInterval(tickTimer);
  const tick = () => {
    if (location.hash !== route) { clearInterval(tickTimer); return; }
    for (const node of document.querySelectorAll('[data-expires]')) {
      const seconds = secondsLeft(node.dataset.expires);
      node.textContent = seconds === 0 ? t('inbox_expired') : t('inbox_expires_in', { time: countdownText(seconds) });
      node.classList.toggle('inbox-urgent', seconds !== null && seconds < 300);
    }
  };
  tick();
  tickTimer = setInterval(tick, 1000);
}

/** Countdown badge for one offer card. */
export function countdownBadge(expiresAt) {
  if (!expiresAt) return el('span');
  const badge = el('span', { class: 'inbox-countdown' });
  badge.dataset.expires = expiresAt;
  return badge;
}

/**
 * Polls `loadOffers` every 30 s while the page is visible and the route is still `route`.
 * When new offers appear it shows the banner, adds "(n)" to the tab title and calls onNew().
 */
export function startLiveRefresh(route, loadOffers, knownIds, onNew) {
  clearInterval(refreshTimer);
  let known = [...knownIds];
  const baseTitle = document.title.replace(/^\(\d+\)\s*/, '');
  refreshTimer = setInterval(async () => {
    if (location.hash !== route) { clearInterval(refreshTimer); document.title = baseTitle; return; }
    if (document.visibilityState !== 'visible') return;
    try {
      const offers = await loadOffers();
      const fresh = newOfferIds(known, offers);
      known = offers.map(offer => offer.offer_id);
      if (fresh.length) {
        document.title = `(${fresh.length}) ${baseTitle}`;
        onNew(fresh.length);
      }
    } catch { /* keep the page as it is; the next poll retries */ }
  }, REFRESH_MS);
}

/** Yellow banner shown when new requests arrive; tapping it reloads the dashboard. */
export function newRequestBanner(count, onShow) {
  const banner = el('button', { class: 'inbox-banner', text: t('inbox_new_requests', { count }), attrs: { type: 'button' } });
  banner.addEventListener('click', () => { document.title = document.title.replace(/^\(\d+\)\s*/, ''); onShow(); });
  return banner;
}

/** Search box + products grouped by crop for the stock list. renderGroup(items) returns the checkbox nodes. */
export function stockSearch(products, renderGroup) {
  const input = el('input', { class: 'inbox-search', attrs: { type: 'search', placeholder: t('inbox_stock_search'), 'aria-label': t('inbox_stock_search') } });
  const list = el('div', { class: 'inbox-stock-groups' });
  const draw = () => {
    const groups = groupProducts(products, input.value);
    if (!groups.length) { list.replaceChildren(el('p', { class: 'drone-hint', text: t('inbox_stock_none') })); return; }
    list.replaceChildren(...groups.map(group => el('fieldset', { class: 'inbox-stock-group' },
      el('legend', { text: `${group.crop} (${group.items.length})` }), ...renderGroup(group.items))));
  };
  input.addEventListener('input', draw);
  draw();
  return { input, list };
}

export { inboxCounts };
