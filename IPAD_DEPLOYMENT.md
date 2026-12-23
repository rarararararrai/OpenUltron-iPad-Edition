# OpenUltron iPad Edition — Vercel + Render

This fork keeps the upstream React interface and FastAPI agent backend, makes the web build installable as a Safari PWA, and selects NVIDIA NIM as the cloud inference engine.

## 1. Deploy the backend to Render

1. Push this repository to a GitHub repository you control.
2. In Render, create a Blueprint from that repository (the repository root contains `render.yaml`).
3. When prompted, set `NVIDIA_API_KEY` to the NVIDIA API key you already obtained. Do not put it in frontend environment variables or source files.
4. Render also generates `OPENJARVIS_API_KEY`. Keep it private.
5. Wait for the service to become Live and note its HTTPS URL, for example `https://openultron-ipad-api.onrender.com`.

The service uses NVIDIA NIM at `https://integrate.api.nvidia.com` through the existing `nim` engine. The configured default model is `meta/llama-3.3-70b-instruct`; model availability depends on NVIDIA account access and current NIM catalog. Render's free tier may sleep when idle and can have cold starts.

## 2. Deploy the frontend to Vercel

1. Import the same GitHub repository into Vercel.
2. Set **Root Directory** to `frontend`.
3. Framework: Vite. Build command: `npm run build:vercel`. Output directory: `dist`.
4. Add environment variable `VITE_API_URL` with the Render HTTPS URL (no trailing slash), then redeploy.

`VITE_API_URL` is a public backend address, not a secret. Never add `NVIDIA_API_KEY` or `OPENJARVIS_API_KEY` as a `VITE_` variable.

## 3. Connect the app to the protected backend

Open the Vercel URL, go to Settings, and enter the Render URL as the API URL and the Render-generated `OPENJARVIS_API_KEY` as the API key. These values are stored in the browser's local settings. Do not share the API key. If the Settings screen in this upstream revision does not expose the API key field, update the backend access configuration before public use; do not disable authentication on an internet-facing server.

## 4. Add to iPad Home Screen

Open the Vercel URL in Safari → Share → Add to Home Screen. The app remains a web app; native desktop/OS automation, local device control and unrestricted filesystem access are not available in iPad Safari.

## Notes

- NVIDIA inference runs on NVIDIA's hosted service; Render is the API bridge, not a GPU host.
- The NVIDIA key remains on Render.
- PWA caching covers the frontend shell only; chat requests still require network access.
- Review upstream tool permissions before exposing agent actions to the public internet.
