// Feedroom Instagram API backend: media upload, scheduling/publishing, and a Graph proxy
// (comments, DMs, insights). Auth: "Authorization: Bearer <Instagram user token>".
// The cron job calls ?action=run_due every 2 minutes (only publishes posts that are already due).
import { createClient } from "npm:@supabase/supabase-js@2";

const GRAPH = "https://graph.instagram.com";
const sb = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, { auth: { persistSession: false } });
const OWNER = (Deno.env.get("IG_OWNER_ID") ?? "").trim(); // optional: lock to one IG account
const cors = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET,POST,DELETE,OPTIONS",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey, x-client-info, x-file-ext" };
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { ...cors, "Content-Type": "application/json" } });
const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

async function graph(method: string, path: string, token: string, params: Record<string, string> = {}, body?: unknown) {
  const q = new URLSearchParams({ ...params, access_token: token });
  const init: RequestInit = { method };
  if (body !== undefined) { init.body = JSON.stringify(body); init.headers = { "Content-Type": "application/json" }; }
  const r = await fetch(`${GRAPH}${path}?${q}`, init);
  const j = await r.json().catch(() => ({}));
  if (j.error) throw new Error(j.error.error_user_msg || j.error.message || JSON.stringify(j.error));
  return j;
}

async function whoami(req: Request) {
  const token = (req.headers.get("authorization") ?? "").replace(/^Bearer\s+/i, "").trim();
  if (!token) throw new Error("not connected");
  const me = await graph("GET", "/me", token, { fields: "user_id,username" });
  const igId = String(me.user_id ?? me.id);
  if (OWNER && igId !== OWNER) throw new Error("this backend is locked to another Instagram account");
  return { token, igId, username: me.username as string };
}

// ---------- publishing ----------
type Row = { id: string; ig_user_id: string; kind: string; media: { url: string; type: string; path?: string }[];
  caption: string; container_id: string | null; attempts: number };

async function containerStatus(id: string, token: string) {
  const s = await graph("GET", `/${id}`, token, { fields: "status_code,status" });
  return s.status_code as string; // FINISHED | IN_PROGRESS | ERROR | EXPIRED | PUBLISHED
}
async function waitFinished(id: string, token: string, maxMs = 40000) {
  const t0 = Date.now();
  while (true) {
    const st = await containerStatus(id, token);
    if (st === "FINISHED" || st === "PUBLISHED") return st;
    if (st === "ERROR" || st === "EXPIRED") throw new Error(`Instagram could not process the media (${st})`);
    if (Date.now() - t0 > maxMs) return st;
    await sleep(4000);
  }
}
async function createContainer(row: Row, token: string): Promise<string> {
  const ig = row.ig_user_id, m = row.media;
  if (row.kind === "CAROUSEL") {
    const kids: string[] = [];
    for (const it of m.slice(0, 10)) {
      const p: Record<string, string> = { is_carousel_item: "true" };
      if (it.type === "VIDEO") { p.media_type = "VIDEO"; p.video_url = it.url; } else p.image_url = it.url;
      const c = await graph("POST", `/${ig}/media`, token, p);
      kids.push(c.id);
    }
    for (const k of kids) { const st = await waitFinished(k, token, 60000); if (st !== "FINISHED") throw new Error("carousel video still processing, will retry"); }
    return (await graph("POST", `/${ig}/media`, token, { media_type: "CAROUSEL", children: kids.join(","), caption: row.caption })).id;
  }
  const first = m[0];
  if (row.kind === "REELS") return (await graph("POST", `/${ig}/media`, token, { media_type: "REELS", video_url: first.url, caption: row.caption })).id;
  if (row.kind === "STORIES") {
    const p: Record<string, string> = { media_type: "STORIES" };
    if (first.type === "VIDEO") p.video_url = first.url; else p.image_url = first.url;
    return (await graph("POST", `/${ig}/media`, token, p)).id;
  }
  return (await graph("POST", `/${ig}/media`, token, { image_url: first.url, caption: row.caption })).id;
}

async function step(row: Row) {
  const { data: acct } = await sb.from("ig_accounts").select("token").eq("ig_user_id", row.ig_user_id).single();
  if (!acct) throw new Error("account token missing");
  const token = acct.token as string;
  const upd = (v: Record<string, unknown>) => sb.from("scheduled_posts").update({ ...v, updated_at: new Date().toISOString() }).eq("id", row.id);
  try {
    let cid = row.container_id;
    if (!cid) { cid = await createContainer(row, token); await upd({ container_id: cid }); }
    const st = await waitFinished(cid, token);
    if (st !== "FINISHED") { await upd({ status: "publishing", attempts: row.attempts + 1 }); return { id: row.id, status: "processing" }; }
    const pub = await graph("POST", `/${row.ig_user_id}/media_publish`, token, { creation_id: cid });
    let permalink: string | null = null;
    try { permalink = (await graph("GET", `/${pub.id}`, token, { fields: "permalink" })).permalink ?? null; } catch { /* stories have none */ }
    await upd({ status: "published", ig_media_id: pub.id, permalink, error: null });
    const paths = row.media.map(x => x.path).filter(Boolean) as string[];
    if (paths.length) await sb.storage.from("ig-media").remove(paths);
    return { id: row.id, status: "published", ig_media_id: pub.id, permalink };
  } catch (e) {
    const msg = (e as Error).message;
    const retry = /retry|temporar|try again|rate/i.test(msg) && row.attempts < 5;
    await upd({ status: retry ? "publishing" : "failed", error: msg, attempts: row.attempts + 1, ...(retry ? {} : { container_id: null }) });
    return { id: row.id, status: retry ? "processing" : "failed", error: msg };
  }
}

async function runDue() {
  const now = new Date().toISOString();
  const stale = new Date(Date.now() - 60_000).toISOString();
  const { data: due } = await sb.from("scheduled_posts").select("*").eq("status", "scheduled").lte("publish_at", now).order("publish_at").limit(5);
  const { data: busy } = await sb.from("scheduled_posts").select("*").eq("status", "publishing").lt("updated_at", stale).lt("attempts", 30).limit(5);
  const out = [];
  for (const r of [...(due ?? []), ...(busy ?? [])]) {
    // claim the row so two runs don't publish twice
    const { data: claimed } = await sb.from("scheduled_posts").update({ status: "publishing", updated_at: new Date().toISOString() })
      .eq("id", r.id).eq("status", r.status).eq("updated_at", r.updated_at).select("id");
    if (claimed?.length) out.push(await step(r as Row));
  }
  // keep tokens alive (long-lived tokens last 60 days; refresh weekly)
  const old = new Date(Date.now() - 7 * 86400e3).toISOString();
  const { data: accts } = await sb.from("ig_accounts").select("ig_user_id,token").lt("token_refreshed_at", old);
  for (const a of accts ?? []) {
    try {
      const r = await graph("GET", "/refresh_access_token", a.token, { grant_type: "ig_refresh_token" });
      if (r.access_token) await sb.from("ig_accounts").update({ token: r.access_token, token_refreshed_at: new Date().toISOString() }).eq("ig_user_id", a.ig_user_id);
    } catch (_) { /* ignore */ }
  }
  return out;
}

const PATH_OK = /^\/(me|\d+)(\/(media|insights|comments|replies|conversations|messages|children|tags|stories|mentioned_media))?$/;

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  const url = new URL(req.url);
  const action = url.searchParams.get("action") ?? "";
  try {
    if (action === "run_due") return json({ ran: await runDue() });

    const me = await whoami(req);
    // remember the latest token so scheduled posts can publish while Feedroom is closed
    await sb.from("ig_accounts").upsert({ ig_user_id: me.igId, username: me.username, token: me.token, token_refreshed_at: new Date().toISOString(), updated_at: new Date().toISOString() });

    if (action === "whoami") return json({ ig_user_id: me.igId, username: me.username });

    if (action === "upload" && req.method === "POST") {
      const ext = (req.headers.get("x-file-ext") ?? "jpg").replace(/[^a-z0-9]/gi, "").slice(0, 5) || "jpg";
      const type = req.headers.get("content-type") ?? "application/octet-stream";
      const path = `${me.igId}/${crypto.randomUUID()}.${ext}`;
      const { error } = await sb.storage.from("ig-media").upload(path, await req.arrayBuffer(), { contentType: type, upsert: false });
      if (error) throw new Error(error.message);
      return json({ path, url: sb.storage.from("ig-media").getPublicUrl(path).data.publicUrl });
    }

    if (action === "schedule" && req.method === "POST") {
      const b = await req.json();
      if (!["IMAGE", "CAROUSEL", "REELS", "STORIES"].includes(b.kind)) throw new Error("bad kind");
      if (!Array.isArray(b.media) || !b.media.length) throw new Error("no media");
      const publishAt = b.publish_at ? new Date(b.publish_at) : new Date();
      const { data, error } = await sb.from("scheduled_posts").insert({ ig_user_id: me.igId, kind: b.kind, media: b.media,
        caption: String(b.caption ?? "").slice(0, 2200), publish_at: publishAt.toISOString(), client_ref: b.client_ref ?? null }).select("*").single();
      if (error) throw new Error(error.message);
      if (publishAt.getTime() <= Date.now() + 30_000) {
        await sb.from("scheduled_posts").update({ status: "publishing" }).eq("id", data.id);
        const res = await step(data as Row);
        return json({ ...data, ...res });
      }
      return json(data);
    }

    if (action === "list") {
      const { data } = await sb.from("scheduled_posts").select("id,kind,caption,publish_at,status,error,ig_media_id,permalink,client_ref,media")
        .eq("ig_user_id", me.igId).neq("status", "cancelled").order("publish_at", { ascending: false }).limit(200);
      return json({ data });
    }

    if ((action === "cancel" || action === "publish_now" || action === "reschedule") && req.method === "POST") {
      const b = await req.json();
      const { data: row } = await sb.from("scheduled_posts").select("*").eq("id", b.id).eq("ig_user_id", me.igId).single();
      if (!row) throw new Error("not found");
      if (action === "cancel") {
        if (row.status === "published") throw new Error("already published");
        await sb.from("scheduled_posts").update({ status: "cancelled" }).eq("id", row.id);
        const paths = (row.media as Row["media"]).map(x => x.path).filter(Boolean) as string[];
        if (paths.length) await sb.storage.from("ig-media").remove(paths);
        return json({ ok: true });
      }
      if (action === "reschedule") {
        await sb.from("scheduled_posts").update({ publish_at: new Date(b.publish_at).toISOString(), caption: b.caption ?? row.caption, status: "scheduled", error: null, attempts: 0 }).eq("id", row.id);
        return json({ ok: true });
      }
      await sb.from("scheduled_posts").update({ status: "publishing" }).eq("id", row.id);
      return json(await step({ ...row, attempts: 0 } as Row));
    }

    if (action === "graph") {
      const path = url.searchParams.get("path") ?? "";
      const method = (url.searchParams.get("method") ?? req.method).toUpperCase();
      if (!PATH_OK.test(path) || !["GET", "POST", "DELETE"].includes(method)) return json({ error: { message: "path not allowed" } }, 400);
      const params: Record<string, string> = {};
      url.searchParams.forEach((v, k) => { if (!["action", "path", "method", "token", "access_token"].includes(k)) params[k] = v; });
      let body: unknown;
      if (req.method === "POST" && (req.headers.get("content-type") ?? "").includes("json")) body = await req.json();
      return json(await graph(method, path, me.token, params, body));
    }

    return json({ error: { message: "unknown action" } }, 400);
  } catch (e) {
    return json({ error: { message: (e as Error).message } }, 400);
  }
});
