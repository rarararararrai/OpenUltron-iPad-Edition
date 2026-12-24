import { Readable } from 'node:stream';

export const config = {
  api: { bodyParser: false },
  maxDuration: 60,
};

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

function getTargetUrl(req) {
  const base = process.env.ULTRON_API_URL;
  if (!base) throw new Error('ULTRON_API_URL is not configured');

  const origin = new URL(base);
  if (origin.protocol !== 'https:' && origin.hostname !== 'localhost' && origin.hostname !== '127.0.0.1') {
    throw new Error('ULTRON_API_URL must use HTTPS');
  }

  const rawPath = req.query?._proxy_path;
  const path = Array.isArray(rawPath) ? rawPath[0] : rawPath;
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//') || path.includes('\\')) {
    throw new Error('Invalid upstream API path');
  }

  const target = new URL(path, origin.origin);
  const requestUrl = new URL(req.url || '/', 'https://vercel.invalid');
  requestUrl.searchParams.delete('_proxy_path');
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

  const apiKey = process.env.OPENJARVIS_API_KEY;
  if (!apiKey) {
    res.status(503).json({ detail: 'Server API authentication is not configured' });
    return;
  }

  try {
    // Temporary authenticated smoke-test branch. Removed after one live inference check.
    if (req.query?._smoke === '1') {
      const supplied = Array.isArray(req.query?.token) ? req.query.token[0] : req.query?.token;
      if (!process.env.ULTRON_SMOKE_TOKEN || supplied !== process.env.ULTRON_SMOKE_TOKEN) {
        res.status(404).json({ detail: 'Not found' });
        return;
      }
      const origin = new URL(process.env.ULTRON_API_URL);
      const target = new URL('/v1/chat/completions', origin.origin);
      const upstream = await fetch(target, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          model: 'qwen/qwen4-35b-a3b',
          messages: [{ role: 'user', content: 'Reply with exactly: NVIDIA connection test successful.' }],
          temperature: 0,
          max_tokens: 40,
          stream: false,
        }),
        signal: AbortSignal.timeout(55_000),
      });
      const result = await upstream.text();
      res.status(upstream.status);
      res.setHeader('Content-Type', upstream.headers.get('content-type') || 'application/json');
      res.setHeader('Cache-Control', 'no-store');
      res.send(result);
      return;
    }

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

    const upstream = await fetch(target, {
      method,
      headers,
      body,
      ...(hasBody ? { duplex: 'half' } : {}),
      redirect: 'manual',
      signal: AbortSignal.timeout(55_000),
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
