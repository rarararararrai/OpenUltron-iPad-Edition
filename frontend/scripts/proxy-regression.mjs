import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';
import handler, { getTargetUrl } from '../api/proxy/[...path].js';

const originalFetch = globalThis.fetch;
const originalApiUrl = process.env.ULTRON_API_URL;
const originalApiKey = process.env.OPENJARVIS_API_KEY;

function makeResponse() {
  return {
    statusCode: undefined,
    headers: {},
    body: undefined,
    ended: false,
    status(code) {
      this.statusCode = code;
      return this;
    },
    setHeader(name, value) {
      this.headers[name.toLowerCase()] = value;
    },
    end() {
      this.ended = true;
    },
    json(value) {
      this.body = value;
      this.ended = true;
    },
  };
}

beforeEach(() => {
  process.env.ULTRON_API_URL = 'https://backend.example.test';
  process.env.OPENJARVIS_API_KEY = 'test-server-only-key';
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalApiUrl === undefined) delete process.env.ULTRON_API_URL;
  else process.env.ULTRON_API_URL = originalApiUrl;
  if (originalApiKey === undefined) delete process.env.OPENJARVIS_API_KEY;
  else process.env.OPENJARVIS_API_KEY = originalApiKey;
});

test('builds an upstream URL from path segments and preserves request query parameters', () => {
  const target = getTargetUrl({
    query: { path: ['v1', 'models'] },
    url: '/api/proxy/v1/models?limit=5&tag=a%20b',
  });

  assert.equal(target.toString(), 'https://backend.example.test/v1/models?limit=5&tag=a%20b');
});

test('rejects insecure remote URLs and non-origin upstream URLs', () => {
  process.env.ULTRON_API_URL = 'http://backend.example.test';
  assert.throws(() => getTargetUrl({ query: { path: ['v1'] }, url: '/api/proxy/v1' }), /must use HTTPS/);

  process.env.ULTRON_API_URL = 'https://backend.example.test/api';
  assert.throws(() => getTargetUrl({ query: { path: ['v1'] }, url: '/api/proxy/v1' }), /must be an origin URL/);

  process.env.ULTRON_API_URL = 'https://user:pass@backend.example.test';
  assert.throws(() => getTargetUrl({ query: { path: ['v1'] }, url: '/api/proxy/v1' }), /must be an origin URL/);
});

test('injects the server-side key and never forwards a client-supplied Authorization header', async () => {
  let forwarded;
  globalThis.fetch = async (url, init) => {
    forwarded = { url: String(url), authorization: init.headers.get('authorization') };
    return new Response(null, { status: 200, headers: { 'cache-control': 'no-store' } });
  };
  const response = makeResponse();

  await handler({
    method: 'GET',
    query: { path: ['v1', 'models'] },
    url: '/api/proxy/v1/models?limit=5',
    headers: { authorization: 'Bearer client-controlled-value' },
  }, response);

  assert.deepEqual(forwarded, {
    url: 'https://backend.example.test/v1/models?limit=5',
    authorization: 'Bearer test-server-only-key',
  });
  assert.equal(response.statusCode, 200);
  assert.equal(response.ended, true);
});

test('fails closed when the server-side API key is missing', async () => {
  delete process.env.OPENJARVIS_API_KEY;
  let fetchCalled = false;
  globalThis.fetch = async () => {
    fetchCalled = true;
    throw new Error('must not be called');
  };
  const response = makeResponse();

  await handler({ method: 'GET', query: { path: ['v1'] }, url: '/api/proxy/v1', headers: {} }, response);

  assert.equal(response.statusCode, 503);
  assert.equal(response.body.detail, 'Server API authentication is not configured');
  assert.equal(fetchCalled, false);
});

test('applies a per-client best-effort limit to ordinary proxy traffic', async () => {
  globalThis.fetch = async () => new Response(null, { status: 200 });
  let lastResponse;
  for (let i = 0; i < 121; i++) {
    const response = makeResponse();
    await handler({
      method: 'GET',
      query: { path: ['v1', 'models'] },
      url: '/api/proxy/v1/models',
      headers: { 'x-forwarded-for': `spoofed-${i}, 198.51.100.77` },
    }, response);
    lastResponse = response;
  }
  assert.equal(lastResponse.statusCode, 429);
  assert.equal(lastResponse.headers['retry-after'], '60');
  assert.equal(lastResponse.body.detail, 'Too many requests. Please wait before trying again.');
});

test('uses a tighter per-client limit for costly inference and speech endpoints', async () => {
  globalThis.fetch = async () => new Response(null, { status: 200 });
  let lastResponse;
  for (let i = 0; i < 31; i++) {
    const response = makeResponse();
    await handler({
      method: 'POST',
      query: { path: ['v1', 'speech', 'transcribe'] },
      url: '/api/proxy/v1/speech/transcribe',
      headers: { 'x-forwarded-for': '198.51.100.78', 'content-length': '10' },
    }, response);
    lastResponse = response;
  }
  assert.equal(lastResponse.statusCode, 429);
  assert.equal(lastResponse.headers['retry-after'], '60');
});
