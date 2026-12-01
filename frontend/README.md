# Shadow Ship Spotter map

React, TypeScript and Leaflet front end for the radar-versus-AIS reveal. Start the backend first (`run.py --online serve --port 8000` from the repository root), then:

```sh
npm install
npm run dev      # http://localhost:5173, proxies /api to the backend
npm test         # unit tests (Vitest)
npm run build    # strict type check and production build into dist/
```

Features, URL parameters and checks are in [docs/map_app.md](../docs/map_app.md).
