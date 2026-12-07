// Public browser configuration. The Supabase anon key is designed for client use;
// never place the service-role key or other privileged secrets in this file.
// apiBaseUrl: when served locally (localhost/127.0.0.1, a file, or the local static-server ports 4173/5500) the
// local API on port 8000, as before; on a deployment (for example a Vercel preview) the same origin, where
// /api and /health are routed to the API.
const AGRIGUARDIAN_LOCAL_HOSTS = ['localhost', '127.0.0.1', '[::1]', ''];
const AGRIGUARDIAN_IS_LOCAL = location.protocol === 'file:' || AGRIGUARDIAN_LOCAL_HOSTS.includes(location.hostname)
  || ['4173', '5500'].includes(location.port);
window.AGRIGUARDIAN_CONFIG = Object.freeze({
  apiBaseUrl: AGRIGUARDIAN_IS_LOCAL ? 'http://127.0.0.1:8000' : location.origin,
  // Hosted deployments (Vercel) reject request bodies over 4.5 MB; the local API accepts up to 50 MB videos.
  maxVideoUploadMB: AGRIGUARDIAN_IS_LOCAL ? 50 : 4,
  supabaseUrl: 'https://jztjggxiiieydslvxckt.supabase.co',
  supabaseAnonKey: 'sb_publishable_gzU1m9nOoGdkKsPFsZAspw_Rc-Vq0i1',
  // Map tiles for the drone screens. tile.openstreetmap.org is for light use only (OSM tile usage policy):
  // production must switch to a self-hosted or permitted tile source and update the attribution.
  tileUrl: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  tileAttribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>',
});
