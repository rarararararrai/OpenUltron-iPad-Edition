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
  'origin',
  'cookie',
  'accept-encoding',
]);

async function readRequestBody(req, maxBytes = 4 * 1024 * 1024) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buffer.length;
    if (total > maxBytes) {
      const error = new Error('Request body exceeds the 4 MiB proxy limit');
      error.statusCode = 413;
      throw error;
    }
    chunks.push(buffer);
  }
  return Buffer.concat(chunks, total);
}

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
    // Buffer the small JSON/audio request before forwarding. Streaming an
    // IncomingMessage through fetch() intermittently fails in Vercel's Node
    // runtime with UND_ERR_SOCKET / "fetch failed" before Render sees the POST.
    // Voice utterances are short and stay below this explicit 4 MiB guard.
    const body = hasBody ? await readRequestBody(req) : undefined;

    const upstream = await fetch(target, {
      method,
      headers,
      body,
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
    const cause = error && typeof error === 'object' ? error.cause : undefined;
    console.error('[ultron-proxy] upstream request failed', {
      message: error instanceof Error ? error.message : String(error),
      causeCode: cause && typeof cause === 'object' ? cause.code : undefined,
    });
    const statusCode = error && typeof error === 'object' && Number.isInteger(error.statusCode) ? error.statusCode : 502;
    res.status(statusCode).json({
      detail: statusCode === 413 ? 'Request body is too large for the Ultron proxy' : 'Could not reach the Ultron backend',
      error: error instanceof Error ? error.message : 'Upstream request failed',
      cause: cause && typeof cause === 'object' && typeof cause.code === 'string' ? cause.code : undefined,
    });
  }
}
