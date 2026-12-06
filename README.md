# Feedroom

Instagram profile and feed planner. See how your grid will look before you post.

- Run `run.bat` (Windows) or `./run.sh`, then go to http://localhost:8791 (set `PORT` to change it). It updates itself: pulls the latest on start, checks every 5 minutes, and the page reloads when idle (`FEEDROOM_NO_UPDATE=1` turns this off)
- Or just open `index.html` directly in a browser
- Add, remove and drag photos to plan your feed
- Edit username, bio, link, stats, profile photo and highlights
- 4:5 or 1:1 grid crop, per-post crop, caption notes, planned/posted badge
- **Connect Instagram**: one-click login (Instagram API with Instagram Login) syncs your real grid, captions, profile and counts. Needs a Creator/Business account, a Meta app, and the `supabase/functions/ig-auth` edge function (secrets `IG_APP_ID`, `IG_APP_SECRET`). You can also paste a token from the Meta dashboard instead.
- **Schedule & post from the grid**: photos, carousels (up to 10), reels and stories. Scheduled posts publish from Supabase even when your PC is off (cron every 2 min). Photos are auto-converted to JPEG and cropped into Instagram's allowed 4:5–1.91:1 range.
- **Stats**: likes, comments and views on each tile; per-post reach, saves, shares
- **Insights**: 30-day account totals, best time to post heatmap, audience ages/gender/cities/countries, top posts
- **Inbox**: recent comments across posts (reply, hide, delete) and Instagram DMs
- **Import from data download**: load your current grid + profile from Instagram's official "Download your information" export (JSON, zip or unzipped folder)
- **Add photos from**: this device (on a phone this opens the Photos app), **Google Photos** (Picker API, reuses Cutroom's `google_client.json` from `../cutroom` or this folder), and **iCloud & photo folders** (iCloud for Windows syncs to `Pictures\iCloud Photos`; add any folder). Use the + on a tile to insert at that spot
- Everything saves locally in your browser (IndexedDB)

Note: saved data belongs to the address you open it from, so localhost and the opened-file version keep separate grids.

## Backend (Supabase project `media-tools`)
- `supabase/functions/ig-auth`: OAuth code exchange (secrets `IG_APP_ID`, `IG_APP_SECRET`)
- `supabase/functions/ig-api`: media upload (public `ig-media` bucket), scheduling/publishing, Graph proxy for comments, DMs and insights. Optional secret `IG_OWNER_ID` locks it to one Instagram account
- `supabase/migrations/`: tables `ig_accounts`, `scheduled_posts` (RLS on, service role only) and the pg_cron job
- Deploy both functions with JWT verification off (they authenticate with the Instagram token)
