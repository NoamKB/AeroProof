# AeroProof frontend

The reviewer's workspace (Next.js App Router, TypeScript, Tailwind, shadcn/ui). The browser talks only to
this app: `src/app/api/**` signs in, keeps compliance-api's JWT in an httpOnly cookie and forwards `/api/*` to
compliance-api (`docs/decisions.md` R22). Pages are under `src/app/(app)/`.

```bash
nvm use                                         # Node 22 (.nvmrc at the repo root)
npm install
API_URL=http://localhost:8000 npm run dev       # http://localhost:3000, against the local API (docs/runbook.md §6)
npm run lint && npm run build                   # what CI runs
```

In Docker (`docker-compose.yml`) the app serves port 80 and reaches the API at `http://compliance-api:8000`.
