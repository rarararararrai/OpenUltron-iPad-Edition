import { Readable } from 'node:stream';

export const config = {
  api: { bodyParser: false },
  maxDuration: 300,
};

// Best-effort abuse protection for the free Vercel plan. Function instances do
// not share memory, so this is deliberately a soft guard, not an authentication
// boundary or a substitute for a shared rate-limit store.
const RATE_WINDOW_MS = 60_000;
const GENERAL_LIMIT = 120;
const EXPENSIVE_LIMIT = 30;
const MAX_BODY_BYTES = 32 * 1024 * 1024;
const rateBuckets = new Map();

function clientIp(req) {
  // Vercel appends the connecting client address to x-forwarded-for. Use the
  // last value rather than the first, which may be supplied by the caller.
  const forwarded = req.headers?.['x-forwarded-for'];
  if (typeof forwarded === 'string' && forwarded.trim()) {
    const parts = forwarded.split(',').map((part) => part.trim()).filter(Boolean);
    if (parts.length) return parts[parts.length - 1];
  }
  const realIp = req.headers?.['x-real-ip'];
  if (typeof realIp === 'string' && realIp.trim()) return realIp.trim();
  return req.socket?.remoteAddress || 'unknown';
}

function rateLimit(req, now = Date.now()) {
  const ip = clientIp(req);
  const rawPath = req.query?.path;
  const segments = Array.isArray(rawPath) ? rawPath : rawPath ? [rawPath] : [];
  const path = segments.map(String).join('/');
  const expensive = path === 'v1/chat/completions' || path.startsWith('v1/speech/transcribe') || path.startsWith('v1/speech/synthesize') || path === 'v1/models/pull';
  const limit = expensive ? EXPENSIVE_LIMIT : GENERAL_LIMIT;
  const key = `${ip}:${expensive ? 'expensive' : 'general'}`;
  let bucket = rateBuckets.get(key);
  if (!bucket || now - bucket.startedAt >= RATE_WINDOW_MS) {
    bucket = { startedAt: now, count: 0 };
    rateBuckets.set(key, bucket);
  }
  bucket.count += 1;

  // Opportunistically prune stale entries to keep the instance map bounded.
  if (rateBuckets.size > 5000) {
    for (const [entryKey, entry] of rateBuckets) {
      if (now - entry.startedAt >= RATE_WINDOW_MS) rateBuckets.delete(entryKey);
    }
  }

  return bucket.count > limit
    ? { limited: true, retryAfter: Math.max(1, Math.ceil((bucket.startedAt + RATE_WINDOW_MS - now) / 1000)) }
    : { limited: false };
}

const HOP_BY_HOP = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
  'host',
  'content-length',
  'authorization',
  'cookie',
  'accept-encoding',
]);

export function getTargetUrl(req) {
  const base = process.env.ULTRON_API_URL;
  if (!base) throw new Error('ULTRON_API_URL is not configured');

  const origin = new URL(base);
  if (origin.protocol !== 'https:' && origin.hostname !== 'localhost' && origin.hostname !== '127.0.0.1') {
    throw new Error('ULTRON_API_URL must use HTTPS');
  }
  if (origin.pathname !== '/' || origin.search || origin.hash || origin.username || origin.password) {
    throw new Error('ULTRON_API_URL must be an origin URL without credentials, path, query, or fragment');
  }

  const rawPath = req.query?.path;
  const segments = Array.isArray(rawPath) ? rawPath : rawPath ? [rawPath] : [];
  const path = segments.map((part) => encodeURIComponent(String(part))).join('/');
  const target = new URL(path, `${origin.origin}/`);
  const requestUrl = new URL(req.url || '/', 'https://vercel.invalid');
  target.search = requestUrl.search;
  return target;
}

export default async function handler(req, res) {
  if (req.method === 'OPTIONS') {
    res.status(204).end();
    return;
  }

  if (!['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method || '')) {
    res.setHeader('Allow', 'GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS');
    res.status(405).json({ detail: 'Method not allowed' });
    return;
  }

  const contentLength = Number(req.headers?.['content-length'] || 0);
  if (Number.isFinite(contentLength) && contentLength > MAX_BODY_BYTES) {
    res.status(413).json({ detail: 'Request body exceeds the 32 MB limit' });
    return;
  }

  const limit = rateLimit(req);
  if (limit.limited) {
    res.setHeader('Retry-After', String(limit.retryAfter));
    res.setHeader('Cache-Control', 'no-store');
    res.status(429).json({ detail: 'Too many requests. Please wait before trying again.' });
    return;
  }

  const apiKey = process.env.OPENJARVIS_API_KEY;
  if (!apiKey) {
    res.status(503).json({ detail: 'Server API authentication is not configured' });
    return;
  }

  let upstream;
  const upstreamController = new AbortController();
  const abortUpstream = () => upstreamController.abort();
  const upstreamTimeout = setTimeout(abortUpstream, 295_000);
  upstreamTimeout.unref?.();
  const cleanupUpstream = () => clearTimeout(upstreamTimeout);
  req.on?.('aborted', abortUpstream);
  res.on?.('close', () => {
    // Stop expensive inference after Safari abandons the response.
    if (!res.writableEnded) abortUpstream();
    cleanupUpstream();
  });
  res.on?.('finish', cleanupUpstream);
  try {
    const target = getTargetUrl(req);
    const headers = new Headers();
    for (const [name, value] of Object.entries(req.headers)) {
      const lower = name.toLowerCase();
      if (HOP_BY_HOP.has(lower) || value == null) continue;
      headers.set(name, Array.isArray(value) ? value.join(', ') : String(value));
    }
    headers.set('Authorization', `Bearer ${apiKey}`);

    const method = req.method || 'GET';
    const hasBody = !['GET', 'HEAD'].includes(method);
    const body = hasBody ? Readable.toWeb(req) : undefined;

    upstream = await fetch(target, {
      method,
      headers,
      body,
      ...(hasBody ? { duplex: 'half' } : {}),
      redirect: 'manual',
      signal: upstreamController.signal,
    });

    res.status(upstream.status);
    for (const name of ['content-type', 'cache-control', 'content-disposition', 'retry-after', 'etag', 'last-modified', 'www-authenticate', 'allow']) {
      const value = upstream.headers.get(name);
      if (value) res.setHeader(name, value);
    }
    res.setHeader('Cache-Control', upstream.headers.get('cache-control') || 'no-store');

    if (!upstream.body || method === 'HEAD') {
      res.end();
      return;
    }

    Readable.fromWeb(upstream.body).on('error', () => {
      if (!res.headersSent) res.status(502);
      res.end();
    }).pipe(res);
  } catch (error) {
    cleanupUpstream();
    if (res.headersSent) {
      res.end();
      return;
    }
    res.status(502).json({
      detail: 'Could not reach the Ultron backend',
      error: error instanceof Error ? error.message : 'Upstream request failed',
    });
  }
}
