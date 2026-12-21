# Lost & Found — frontend

Next.js 16 client for the BITS Hyderabad Lost & Found. See the [repository README](../README.md)
and [docs/deployment.md](../docs/deployment.md).

```bash
cp .env.example .env.local   # NEXT_PUBLIC_API_BASE, NEXT_PUBLIC_GOOGLE_CLIENT_ID (both public)
npm install
npm run dev        # http://localhost:3000
npm test           # vitest + Testing Library
npm run typecheck
npm run build
```

All API calls go through `src/lib/api.ts`, which attaches the session token and turns API
errors into readable messages. The session lives in `src/lib/auth.ts`.
