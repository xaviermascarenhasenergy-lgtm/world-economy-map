# World economy map

Interactive world map with today's economic news pinned where it happens, major trade routes
(shipping lanes, chokepoints, pipelines, rail corridors) and the headquarters and key sites of the
biggest companies by sector. Base maps: vector atlas, Esri satellite, OpenTopoMap terrain, CARTO streets.

## Files
- `index.html` – the page (Leaflet + topojson from CDNs).
- `data/static.js` – routes, chokepoints, sectors and companies. Edit to add more.
- `data/news.json` – news pins. Rewritten by the updater.
- `data/countries-50m.json` – country outlines (Natural Earth via world-atlas).
- `scripts/update_news.py` – pulls ~13 free RSS feeds, geotags by keyword, ranks, writes `data/news.json`. No API keys.
- `.github/workflows/update-news.yml` – runs the updater every 3 hours and commits the result.

## Host on GitHub Pages
1. Push this folder to a repository.
2. Settings → Pages → Deploy from branch → `main` / root.
3. Actions → "Update news" → Run workflow (first fill), then it runs on its own.

## Limits
- Geotagging is keyword-based: a story about "China" lands on Beijing. Wrong pins are possible.
- RSS feeds change URLs now and then; the script skips any that fail.
- Scheduled GitHub Actions can be delayed and are paused after 60 days without repository activity.
- Tile providers have fair-use limits; fine for personal use.
