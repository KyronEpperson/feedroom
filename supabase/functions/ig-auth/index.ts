// Instagram login for Feedroom (Instagram API with Instagram Login).
// Secrets: IG_APP_ID, IG_APP_SECRET. Optional: ALLOWED_RETURN (comma-separated URL prefixes).
// Flow: Feedroom -> instagram.com/oauth/authorize (redirect_uri = this function) -> here with ?code
//       -> exchange for long-lived token -> 302 back to Feedroom with #ig_token=...
// Also: ?action=refresh&token=...  and  ?action=graph&path=/me/media&token=... (CORS proxy fallback)
const APP_ID = Deno.env.get("IG_APP_ID") ?? "";
const APP_SECRET = Deno.env.get("IG_APP_SECRET") ?? "";
const GRAPH = "https://graph.instagram.com";
const cors = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "authorization, content-type, apikey, x-client-info" };
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { ...cors, "Content-Type": "application/json" } });

function allowedReturn(u: string): boolean {
  try {
    const url = new URL(u);
    if (["localhost", "127.0.0.1"].includes(url.hostname) && url.protocol === "http:") return true;
    const extra = (Deno.env.get("ALLOWED_RETURN") ?? "").split(",").map(s => s.trim()).filter(Boolean);
    return extra.some(p => u.startsWith(p));
  } catch { return false; }
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  const url = new URL(req.url);
  const base = Deno.env.get("SUPABASE_URL");
  const self = base ? `${base}/functions/v1/ig-auth` : `${url.origin}${url.pathname}`.replace(/^http:/, "https:");
  const action = url.searchParams.get("action");

  if (action === "config") return json({ app_id: APP_ID, redirect_uri: self });

  if (action === "refresh") {
    const t = url.searchParams.get("token") ?? "";
    const r = await fetch(`${GRAPH}/refresh_access_token?grant_type=ig_refresh_token&access_token=${encodeURIComponent(t)}`);
    return json(await r.json(), r.status);
  }

  if (action === "graph") {
    const path = url.searchParams.get("path") ?? "";
    if (!/^\/(v\d+\.\d+\/)?(me|\d+)(\/[a-z_]+)?$/.test(path)) return json({ error: "bad path" }, 400);
    const q = new URLSearchParams(url.searchParams); q.delete("action"); q.delete("path");
    if (q.has("token")) { q.set("access_token", q.get("token")!); q.delete("token"); }
    const r = await fetch(`${GRAPH}${path}?${q}`);
    return json(await r.json(), r.status);
  }

  // OAuth callback
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state") ?? "";
  const back = allowedReturn(state) ? state.split("#")[0] : null;
  const fail = (msg: string) => back
    ? Response.redirect(`${back}#ig_error=${encodeURIComponent(msg)}`, 302)
    : new Response(`Instagram connect failed: ${msg}`, { status: 400 });

  if (!back) return new Response("Missing or unapproved return address (state).", { status: 400 });
  if (url.searchParams.get("error")) return fail(url.searchParams.get("error_description") ?? "cancelled");
  if (!code) return fail("no code");
  if (!APP_ID || !APP_SECRET) return fail("IG_APP_ID / IG_APP_SECRET secrets are not set in Supabase");

  const form = new URLSearchParams({ client_id: APP_ID, client_secret: APP_SECRET, grant_type: "authorization_code", redirect_uri: self, code: code.replace(/#_$/, "") });
  const s = await (await fetch("https://api.instagram.com/oauth/access_token", { method: "POST", body: form })).json();
  if (!s.access_token) return fail(s.error_message ?? s.error?.message ?? "code exchange failed");

  const l = await (await fetch(`${GRAPH}/access_token?grant_type=ig_exchange_token&client_secret=${encodeURIComponent(APP_SECRET)}&access_token=${encodeURIComponent(s.access_token)}`)).json();
  const token = l.access_token ?? s.access_token;
  const exp = l.expires_in ?? 3600;
  return Response.redirect(`${back}#ig_token=${encodeURIComponent(token)}&expires_in=${exp}`, 302);
});
