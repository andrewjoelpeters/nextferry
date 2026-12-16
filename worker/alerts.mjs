// The random handle is a bearer credential. Keep it out of request URLs and live artifacts.
export async function arrivalAlert(request, env, prefix) {
  const reply = (status, body = "") => new Response(body, {status, headers: {"cache-control": "no-store"}});
  if (request.method !== "POST") return reply(405);
  if (request.headers.get("origin") !== new URL(request.url).origin ||
      request.headers.get("content-type") !== "application/json") return reply(403);
  if (Number(request.headers.get("content-length")) > 8192) return reply(413);
  const raw = await request.text();
  if (raw.length > 8192) return reply(413);
  let data;
  try { data = JSON.parse(raw); } catch { return reply(400); }
  if (!data || !/^\d{1,4}-\d{1,4}-\d{10}$/.test(data.trip) ||
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(data.handle)) return reply(400);

  const key = `private-alerts/${prefix}/${data.trip}/${data.handle}`;
  if (data.action === "remove") {
    await env.LIVE_BUCKET.delete(key);
    return reply(200);
  }
  if (data.action === "status") {
    const saved = await env.LIVE_BUCKET.get(key);
    if (!saved?.size) return reply(404);
    const {minutes, kind} = await saved.json();
    return Response.json({minutes, kind}, {headers: {"cache-control": "no-store"}});
  }
  const sub = data.subscription;
  if (data.action !== "set" || !Number.isInteger(data.minutes) || data.minutes < 1 || data.minutes > 60 ||
      typeof sub?.endpoint !== "string" || !/^https:\/\/(?:fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|web\.push\.apple\.com|[a-z0-9-]+\.notify\.windows\.com)\/[A-Za-z0-9_:/%.=-]+$/.test(sub.endpoint) ||
      !/^B[A-Za-z0-9_-]{86}$/.test(sub.keys?.p256dh) || !/^[A-Za-z0-9_-]{22}$/.test(sub.keys?.auth)) return reply(400);
  const snapshot = await env.LIVE_BUCKET.get(`${prefix}/meta.json`);
  if (!snapshot) return reply(503);
  const meta = await snapshot.json();
  if (!meta.push_key || Date.now() - Date.parse(meta.generated_at) > 15 * 60_000) return reply(503);
  const sailing = meta.alert_trips[data.trip];
  const kind = data.kind ?? "arrival";
  if (!["arrival", "departure"].includes(kind)) return reply(400);
  if (!sailing || sailing.state === "ended" || (kind === "departure") !== (sailing.state === "docked")) return reply(409);
  const subscription = {endpoint: sub.endpoint, keys: {p256dh: sub.keys.p256dh, auth: sub.keys.auth}};
  await env.LIVE_BUCKET.put(key, JSON.stringify({minutes: data.minutes, kind, subscription}));
  return reply(200);
}
