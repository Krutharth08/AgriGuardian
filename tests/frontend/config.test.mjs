// Run with: node --test tests/frontend/*.test.mjs
// frontend/config.js picks the API address: the local API when served locally (unchanged), the page's own
// origin on a deployment (Vercel routes /api and /health to the API service).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const source = readFileSync(fileURLToPath(new URL('../../frontend/config.js', import.meta.url)), 'utf8');

function configFor(href) {
  const url = new URL(href);
  const location = { protocol: url.protocol, hostname: url.hostname, port: url.port, origin: url.protocol === 'file:' ? 'null' : url.origin };
  const context = { window: {}, location };
  vm.runInNewContext(source, context);
  return context.window.AGRIGUARDIAN_CONFIG;
}

test('local pages keep using the local API on port 8000', () => {
  for (const href of ['http://127.0.0.1:4173/', 'http://localhost:4173/#login', 'http://localhost:5500/index.html',
    'http://192.168.1.20:4173/', 'file:///C:/AgriGuardian/frontend/index.html']) {
    assert.equal(configFor(href).apiBaseUrl, 'http://127.0.0.1:8000', href);
  }
});

test('deployed pages call the API on their own origin', () => {
  assert.equal(configFor('https://agriguardian-git-preview-team.vercel.app/#dashboard').apiBaseUrl, 'https://agriguardian-git-preview-team.vercel.app');
  assert.equal(configFor('https://agriguardian.example.org/').apiBaseUrl, 'https://agriguardian.example.org');
});

test('the config stays public-only and frozen', () => {
  const config = configFor('https://agriguardian.example.org/');
  assert.ok(Object.isFrozen(config));
  assert.match(config.supabaseAnonKey, /^sb_publishable_/);
  assert.doesNotMatch(source, /service_role|sb_secret_/);
});
