# Feedroom

Instagram profile and feed planner. See how your grid will look before you post.

- Run `run.bat` (Windows) or `./run.sh`, then go to http://localhost:8791 (set `PORT` to change it)
- Or just open `index.html` directly in a browser
- Add, remove and drag photos to plan your feed
- Edit username, bio, link, stats, profile photo and highlights
- 4:5 or 1:1 grid crop, per-post crop, caption notes, planned/posted badge
- **Connect Instagram**: one-click login (Instagram API with Instagram Login) syncs your real grid, captions, profile and counts. Needs a Creator/Business account, a Meta app, and the `supabase/functions/ig-auth` edge function (secrets `IG_APP_ID`, `IG_APP_SECRET`). You can also paste a token from the Meta dashboard instead.
- **Import from data download**: load your current grid + profile from Instagram's official "Download your information" export (JSON, zip or unzipped folder)
- Everything saves locally in your browser (IndexedDB)

Note: saved data belongs to the address you open it from, so localhost and the opened-file version keep separate grids.
