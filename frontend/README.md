# Shadow Ship Spotter map

React, TypeScript and Leaflet front end for the radar-versus-AIS reveal.

```sh
npm install
npm run build    # strict type check and production build into dist/
```

Then start the backend from the repository root (`run.py --online serve --port 8000`) and open http://127.0.0.1:8000/: it serves this build and the API together. For development with live reload, run `npm run dev` and open http://localhost:5173; it proxies `/api` to the backend. `npm test` runs the unit tests (Vitest).

Features, URL parameters and checks are in [docs/map_app.md](../docs/map_app.md).
