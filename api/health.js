export default function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  res.status(200).json({
    status: 'ok',
    service: 'ultron-vercel-proxy',
    configured: Boolean(process.env.ULTRON_API_URL && process.env.OPENJARVIS_API_KEY),
  });
}
