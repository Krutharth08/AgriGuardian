// Entry point for the drone spraying screens. app.js calls setupDrone() after sign-in and
// showDroneRoute() whenever the hash route changes (e.g. #orders/<id>, #operator/mission/<id>).
import { DroneApi } from './api-drone.js';
import { droneNavVisibility, droneRouteRedirect, isNoProfileError } from './logic.js';
import { el, message, pageHead, panel, t } from './dom.js';
import { renderOrdersRoute } from './orders.js';
import { renderTreatmentRoute } from './treatment.js';
import { renderVideoRoute } from './video.js';
import { renderStoreRoute } from './store.js';
import { renderOperatorRoute } from './operator.js';
import { renderMission } from './mission.js';
import { renderAdminDroneRoute } from './admin-drone.js';
import { createPushControl } from './push.js';

export const DRONE_VIEWS = new Set(['video', 'orders', 'treatment', 'store', 'operator', 'partner', 'admin-drone']);
export const DRONE_ROUTE_LABELS = { video: 'navVideo', orders: 'navOrders', treatment: 'navTreatment', store: 'navStore', operator: 'navOperator', partner: 'navPartner', 'admin-drone': 'navAdminDrone' };

let ctx = null;
let pending = null;

function applyNav() {
  const visible = droneNavVisibility({ role: ctx?.profile?.role, hasStoreProfile: Boolean(ctx?.profiles.store), hasOperatorProfile: Boolean(ctx?.profiles.operator) });
  const keys = { video: 'video', orders: 'orders', store: 'store', operator: 'operator', partner: 'partner', 'admin-drone': 'adminDrone' };
  document.querySelectorAll('[data-drone-nav]').forEach(node => { node.hidden = !visible[keys[node.dataset.droneNav]]; });
}

async function readProfile(load) {
  try { return await load(); } catch (error) { if (!isNoProfileError(error)) console.warn('Drone profile unavailable:', error.message); return null; }
}

function renderPartner(target) {
  const card = (title, body, href, label) => el('article', { class: 'drone-card' }, el('h3', { text: title }), el('p', { text: body }), el('a', { class: 'button button-primary', text: label, attrs: { href } }));
  target.replaceChildren(
    pageHead(t('partner_eyebrow'), t('partner_title'), t('partner_subtitle')),
    el('div', { class: 'drone-grid' },
      card(t('partner_store_title'), t('partner_store_body'), '#store', t('partner_store_button')),
      card(t('partner_operator_title'), t('partner_operator_body'), '#operator', t('partner_operator_button'))),
    panel(t('partner_regulatory_title'), el('p', { class: 'safety-note', text: t('partner_regulatory_body') })));
}

/** Admins have no store/operator profile: send #store, #operator and #partner to drone verification (QA Q6).
 * location.replace keeps the dead-end route out of the history, so Back does not bounce. */
function redirectFor(view) {
  const target = droneRouteRedirect(view, ctx?.profile?.role);
  if (!target) return false;
  location.replace(`#${target}`);
  return true;
}

async function render(view, params) {
  if (redirectFor(view)) return;
  const section = document.querySelector(`[data-view="${view}"]`);
  if (!section) return;
  // Each render writes into a fresh container, so a slower earlier render can never overwrite a newer one.
  const target = el('div', { class: 'drone-page' });
  section.replaceChildren(target);
  try {
    if (view === 'orders') await renderOrdersRoute(target, ctx, params, { renderMission });
    else if (view === 'treatment') await renderTreatmentRoute(target, ctx, params);
    else if (view === 'video') await renderVideoRoute(target, ctx, params);
    else if (view === 'store') await renderStoreRoute(target, ctx, params);
    else if (view === 'operator') await renderOperatorRoute(target, ctx, params, { renderMission });
    else if (view === 'admin-drone') await renderAdminDroneRoute(target, ctx, params, { renderMission });
    else if (view === 'partner') renderPartner(target);
  } catch (error) {
    target.replaceChildren(message(t('section_failed', { reason: error.message })));
  }
}

/** Called by app.js after the profile is loaded. */
export async function setupDrone({ api, profile, notify, signedOutEvent }) {
  ctx = { api, profile, notify, drone: new DroneApi(api, { signedOutEvent }), profiles: { store: null, operator: null } };
  ctx.refreshProfiles = async () => {
    const [store, operator] = await Promise.all([readProfile(() => ctx.drone.storeMe()), readProfile(() => ctx.drone.operatorMe())]);
    ctx.profiles = { store, operator };
    applyNav();
  };
  ctx.renderPushControl = createPushControl(ctx);
  applyNav();
  await ctx.refreshProfiles();
  if (pending) { const { view, params } = pending; pending = null; await render(view, params); }
}

/** Called by app.js on every navigation. Non-drone views are ignored. */
export function showDroneRoute(view, params = []) {
  if (!DRONE_VIEWS.has(view)) return;
  if (!ctx) { pending = { view, params }; return; }
  render(view, params);
}
