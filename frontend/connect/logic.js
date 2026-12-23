// Pure helpers for the soil check and Agronomist Connect screens (no DOM), so they can be unit-tested.

export const SOIL_TYPES = ['alluvial', 'black', 'red_yellow', 'laterite', 'arid'];
export const SEASONS = ['kharif', 'rabi', 'zaid'];
export const SOIL_TEST_FIELDS = [
  ['ph', 0, 14, 0.1], ['ec_ds_m', 0, 50, 0.01], ['organic_carbon_pct', 0, 20, 0.01],
  ['nitrogen_kg_ha', 0, 2000, 1], ['phosphorus_kg_ha', 0, 500, 0.1], ['potassium_kg_ha', 0, 3000, 1],
];

/** Season that is starting now in India, from the month (Kharif Jun-Sep, Rabi Oct-Feb, Zaid Mar-May). */
export function currentSeason(date = new Date()) {
  const month = date.getMonth() + 1;
  if (month >= 6 && month <= 9) return 'kharif';
  if (month >= 3 && month <= 5) return 'zaid';
  return 'rabi';
}

/** Validate the soil form values; returns { field: errorKey }. */
export function validateSoil(values) {
  const errors = {};
  if (!SOIL_TYPES.includes(values.soil_type)) errors.soil_type = 'soil_err_type';
  if (!SEASONS.includes(values.season)) errors.season = 'soil_err_season';
  for (const [name, min, max] of SOIL_TEST_FIELDS) {
    const raw = values[name];
    if (raw === undefined || raw === null || String(raw).trim() === '') continue;
    const number = Number(raw);
    if (!Number.isFinite(number) || number < min || number > max) errors[name] = 'soil_err_range';
  }
  return errors;
}

/** Digits for tel:/wa.me links. Indian 10-digit numbers get the 91 country code for WhatsApp. */
export function phoneDigits(phone) {
  return String(phone || '').replace(/[^0-9]/g, '');
}

export function telLink(phone) {
  const raw = String(phone || '').trim();
  const digits = phoneDigits(raw);
  if (digits.length < 10) return null;
  return `tel:${raw.startsWith('+') ? '+' : ''}${digits}`;
}

export function whatsappLink(phone, text = '') {
  let digits = phoneDigits(phone);
  if (digits.length === 10) digits = `91${digits}`;
  if (digits.length < 11 || digits.length > 13) return null;
  return `https://wa.me/${digits}${text ? `?text=${encodeURIComponent(text)}` : ''}`;
}

/** A short WhatsApp opening message the farmer can edit before sending. Never includes location. */
export function whatsappMessage({ urgent = false, crop = '', problem = '' } = {}) {
  const parts = [urgent ? 'URGENT: ' : '', 'Namaste, I found you on AgriGuardian.'];
  if (crop || problem) parts.push(` My ${crop || 'crop'} has a problem${problem ? `: ${problem}` : ''}.`);
  parts.push(' Can you help me?');
  return parts.join('');
}

/** Validate the agronomist listing form; returns { field: errorKey }. */
export function validateAgronomist(values) {
  const errors = {};
  if (String(values.full_name || '').trim().length < 3) errors.full_name = 'ag_err_name';
  if (String(values.qualification || '').trim().length < 2) errors.qualification = 'ag_err_required';
  if (String(values.organisation || '').trim().length < 2) errors.organisation = 'ag_err_required';
  if (String(values.credential_note || '').trim().length < 10) errors.credential_note = 'ag_err_credentials';
  const phone = phoneDigits(values.phone);
  if (phone.length < 10 || phone.length > 13) errors.phone = 'ag_err_phone';
  if (values.whatsapp && String(values.whatsapp).trim()) {
    const wa = phoneDigits(values.whatsapp);
    if (wa.length < 10 || wa.length > 13) errors.whatsapp = 'ag_err_phone';
  }
  if (!splitList(values.languages).length) errors.languages = 'ag_err_languages';
  if (String(values.district || '').trim().length < 2) errors.district = 'ag_err_required';
  if (String(values.state || '').trim().length < 2) errors.state = 'ag_err_required';
  if (String(values.available_hours || '').trim().length < 3) errors.available_hours = 'ag_err_required';
  if (!values.consent_to_share_contact) errors.consent_to_share_contact = 'ag_err_consent';
  return errors;
}

export function splitList(value) {
  return [...new Set(String(value || '').split(',').map(item => item.trim()).filter(Boolean))];
}

export function agronomistPayload(values) {
  const number = value => (value === '' || value === null || value === undefined ? null : Number(value));
  return {
    full_name: String(values.full_name).trim(), qualification: String(values.qualification).trim(),
    organisation: String(values.organisation).trim(), credential_note: String(values.credential_note).trim(),
    phone: String(values.phone).trim(), whatsapp: String(values.whatsapp || '').trim() || null,
    languages: splitList(values.languages), crops: splitList(values.crops),
    district: String(values.district).trim(), state: String(values.state).trim(),
    latitude: number(values.latitude), longitude: number(values.longitude),
    available_hours: String(values.available_hours).trim(), consent_to_share_contact: Boolean(values.consent_to_share_contact),
  };
}

/** Distance text for a directory card. */
export function distanceText(km) {
  if (km === null || km === undefined) return '';
  return km < 1 ? 'under 1 km away' : `about ${km} km away`;
}
