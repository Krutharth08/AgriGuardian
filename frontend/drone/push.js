// Optional Web Push opt-in (§E.8). Push is a best-effort extra; in-app notifications always work without it.
import { el, message, t } from './dom.js';

/** Decode a base64url VAPID public key into the Uint8Array that PushManager.subscribe expects. */
export function urlBase64ToUint8Array(base64) {
  if (typeof base64 !== 'string' || !/^[A-Za-z0-9_-]+={0,2}$/.test(base64)) throw new TypeError('Invalid VAPID public key.');
  const padded = (base64 + '='.repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(padded);
  return Uint8Array.from(binary, char => char.charCodeAt(0));
}

/** 'supported' | 'unsupported' | 'denied' for the current browser. */
export function pushSupport(env = globalThis) {
  if (!env.navigator?.serviceWorker || !env.PushManager || !env.Notification || env.isSecureContext === false) return 'unsupported';
  return env.Notification.permission === 'denied' ? 'denied' : 'supported';
}

/** Subscription body for POST /push/subscriptions from a PushSubscription.toJSON() result. */
export function subscriptionPayload(json) {
  if (!json || typeof json.endpoint !== 'string' || !json.keys?.p256dh || !json.keys?.auth) throw new TypeError('Incomplete push subscription.');
  return { endpoint: json.endpoint, keys: { p256dh: json.keys.p256dh, auth: json.keys.auth } };
}

let keyPromise = null;

export function createPushControl(ctx) {
  const storageKey = `agriguardian.drone.${ctx.profile?.id || 'anon'}.push`;
  const saved = () => { try { return JSON.parse(localStorage.getItem(storageKey) || 'null'); } catch { return null; } };

  async function currentSubscription() {
    const registration = await navigator.serviceWorker.getRegistration('./');
    return registration ? registration.pushManager.getSubscription() : null;
  }

  async function enable(status) {
    const { public_key: key } = await keyPromise;
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') { status.replaceChildren(message(t('push_permission_denied'), 'warn')); return false; }
    const registration = await navigator.serviceWorker.register('./sw.js', { scope: './' });
    await navigator.serviceWorker.ready;
    const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlBase64ToUint8Array(key) });
    try {
      const created = await ctx.drone.pushSubscribe(subscriptionPayload(subscription.toJSON()));
      localStorage.setItem(storageKey, JSON.stringify({ id: created?.id || null, endpoint: subscription.endpoint }));
      return true;
    } catch (error) { await subscription.unsubscribe().catch(() => {}); throw error; }
  }

  async function disable() {
    const record = saved();
    if (record?.id) await ctx.drone.pushUnsubscribe(record.id).catch(error => { if (error.status !== 404) throw error; });
    const subscription = await currentSubscription();
    if (subscription) await subscription.unsubscribe();
    localStorage.removeItem(storageKey);
  }

  return async function render(slot) {
    const support = pushSupport();
    if (support === 'unsupported') return;
    keyPromise ||= ctx.drone.pushKey().catch(() => ({ enabled: false }));
    const info = await keyPromise;
    if (!info?.enabled || !info.public_key) return;
    const status = el('span', { attrs: { 'aria-live': 'polite' } });
    const draw = async () => {
      const record = saved();
      let active = false;
      try { const subscription = await currentSubscription(); active = Boolean(record && subscription && subscription.endpoint === record.endpoint); } catch { active = false; }
      const toggle = el('button', { class: 'button button-secondary', text: active ? t('push_disable') : t('push_enable'), attrs: { type: 'button', disabled: pushSupport() === 'denied' && !active } });
      toggle.addEventListener('click', async () => {
        toggle.disabled = true; status.replaceChildren();
        try { if (active) await disable(); else if (await enable(status)) status.replaceChildren(message(t('push_enabled'), 'info')); }
        catch (error) { status.replaceChildren(message(t('push_failed', { reason: error.message }))); }
        await draw();
      });
      slot.replaceChildren(el('div', { class: 'drone-push' }, el('small', { text: pushSupport() === 'denied' ? t('push_blocked') : t('push_help') }), toggle, status));
    };
    await draw();
  };
}
