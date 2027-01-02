# Tark frontend

**Google Earth for game developers.** Click anywhere, get game-ready 3D meshes in seconds.

## setup

```bash
pnpm install
pnpm dev
```

opens at `http://localhost:3000`

### env vars

create `.env`:

```
NEXT_PUBLIC_API_URL=http://localhost:8000
```

## structure

```
app/
  page.tsx          # landing page
  layout.tsx        # root layout
components/         # react components (next phase)
lib/
  api.ts           # backend api client
```

## scripts

```bash
pnpm dev           # dev server (turbopack)
pnpm build         # production build
pnpm lint          # biome, lint and formatting
pnpm format        # fix formatting
pnpm react-doctor  # react checks
pnpm type-check    # typescript check
```

## api client

```typescript
import { generateMesh, calculateAreaSize } from "@/lib/api";

// generate mesh
const result = await generateMesh({
  north: 37.8,
  south: 37.75,
  east: -122.4,
  west: -122.45,
});

// calculate area
const { width, height, area } = calculateAreaSize(bbox);
```

## next steps

- leaflet map integration
- rectangle selection tool
- area preview ui
- validation feedback
