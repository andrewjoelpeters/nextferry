import assert from "node:assert/strict";
import test from "node:test";

import worker from "./index.mjs";

const HTML_TYPE = "text/html; charset=utf-8";
const JSON_TYPE = "application/json";
const CACHE_CONTROL = "public, no-cache";
const GITHUB_NEW_ISSUE_URL =
  "https://github.com/andrewjoelpeters/nextferry/issues/new";

function makeEnv({ objects = {}, assets } = {}) {
  return {
    LIVE_PREFIX: "live",
    LIVE_BUCKET: {
      async get(key) {
        const object = objects[key];
        if (!object) return null;
        return {
          body: object.body,
          httpEtag: object.etag,
          uploaded: object.uploaded,
          httpMetadata: { contentType: object.contentType },
          writeHttpMetadata(headers) {
            if (object.contentType) {
              headers.set("content-type", object.contentType);
            }
          },
        };
      },
    },
    ASSETS:
      assets ||
      {
        async fetch(request) {
          return new Response(`asset:${new URL(request.url).pathname}`, {
            status: 200,
            headers: { "content-type": HTML_TYPE },
          });
        },
      },
  };
}

test("serves the current sailings fragment from R2", async () => {
  const env = makeEnv({
    objects: {
      "live/next-sailings.html": {
        body: "<div>sailings</div>",
        etag: '"sailings"',
        contentType: HTML_TYPE,
      },
    },
  });

  const response = await worker.fetch(
    new Request("https://example.com/next-sailings"),
    env
  );

  assert.equal(response.status, 200);
  assert.equal(response.headers.get("content-type"), HTML_TYPE);
  assert.equal(response.headers.get("cache-control"), CACHE_CONTROL);
  assert.equal(response.headers.get("etag"), '"sailings"');
  assert.equal(await response.text(), "<div>sailings</div>");
});

test("serves ferry data from R2", async () => {
  const env = makeEnv({
    objects: {
      "live/ferry-data.json": {
        body: '[{"VesselName":"Walla Walla"}]',
        etag: '"vessels"',
        contentType: JSON_TYPE,
      },
    },
  });

  const response = await worker.fetch(
    new Request("https://example.com/ferry-data"),
    env
  );

  assert.equal(response.status, 200);
  assert.equal(response.headers.get("content-type"), JSON_TYPE);
  assert.equal(await response.text(), '[{"VesselName":"Walla Walla"}]');
});

test("serves live objects directly under /live", async () => {
  const env = makeEnv({
    objects: {
      "live/meta.json": {
        body: '{"vessel_count":2}',
        etag: '"meta"',
        contentType: JSON_TYPE,
      },
    },
  });

  const response = await worker.fetch(
    new Request("https://example.com/live/meta.json"),
    env
  );

  assert.equal(response.status, 200);
  assert.equal(await response.text(), '{"vessel_count":2}');
});

test("returns 304 when the R2 etag matches", async () => {
  const env = makeEnv({
    objects: {
      "live/ferry-data.json": {
        body: "[]",
        etag: '"vessels"',
        contentType: JSON_TYPE,
      },
    },
  });

  const response = await worker.fetch(
    new Request("https://example.com/ferry-data", {
      headers: { "if-none-match": '"vessels"' },
    }),
    env
  );

  assert.equal(response.status, 304);
  assert.equal(await response.text(), "");
});

test("exposes the returned outlook's R2 upload clock on GET, HEAD and 304", async () => {
  const uploaded = new Date("2026-12-02T12:00:03.125Z");
  const body = '{"now":1796212800,"sailings":[]}';
  const env = makeEnv({ objects: {
    "live/outlook.json": { body, etag: '"outlook"', uploaded },
    "live/meta.json": { body: '{}', uploaded },
  } });
  for (const [method, conditional, status] of [["GET", false, 200], ["HEAD", false, 200], ["GET", true, 304]]) {
    const response = await worker.fetch(new Request("https://example.com/live/outlook.json", {
      method, headers: conditional ? { "if-none-match": '"outlook"' } : {},
    }), env);
    assert.equal(response.status, status);
    assert.equal(response.headers.get("x-nextferry-uploaded-at"), uploaded.toISOString());
    assert.equal(response.headers.get("cache-control"), CACHE_CONTROL);
    assert.equal(response.headers.get("etag"), '"outlook"');
    assert.equal(await response.text(), method === "GET" && !conditional ? body : "");
  }
  const meta = await worker.fetch(new Request("https://example.com/live/meta.json"), env);
  assert.equal(meta.headers.get("x-nextferry-uploaded-at"), null);
});

test("returns 503 when live data has not been published yet", async () => {
  const response = await worker.fetch(
    new Request("https://example.com/ferry-data"),
    makeEnv()
  );

  assert.equal(response.status, 503);
});

test("passes clean tab URLs through to static assets", async () => {
  const seen = [];
  const env = makeEnv({
    assets: {
      async fetch(request) {
        seen.push(new URL(request.url).pathname);
        return new Response("asset");
      },
    },
  });

  await worker.fetch(new Request("https://example.com/"), env);
  await worker.fetch(new Request("https://example.com/map-tab"), env);
  await worker.fetch(new Request("https://example.com/sailings-tab"), env);

  assert.deepEqual(seen, ["/", "/map-tab", "/sailings-tab"]);
});

test("serves the service worker with no-cache", async () => {
  const env = makeEnv({
    assets: {
      async fetch() {
        return new Response("sw", { headers: { "content-type": "text/javascript" } });
      },
    },
  });

  const response = await worker.fetch(
    new Request("https://example.com/sw.js"),
    env
  );

  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-cache");
  assert.equal(await response.text(), "sw");
});

test("redirects prediction reports to a prefilled GitHub issue", async () => {
  const body = new URLSearchParams({
    route_name: "Seattle - Bainbridge",
    departing_terminal: "Seattle",
    arriving_terminal: "Bainbridge Island",
    scheduled_departure: "2026-07-02T13:10:00-07:00",
    displayed_time: "1:10 PM",
    time_until: "in 5 min",
    last_updated: "1:00:00 PM",
    vessel_name: "Walla Walla",
    delay_text: "",
  });

  const response = await worker.fetch(
    new Request("https://example.com/report-prediction-error", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body,
    }),
    makeEnv()
  );

  assert.equal(response.status, 303);
  const location = response.headers.get("location");
  assert.ok(location.startsWith(GITHUB_NEW_ISSUE_URL));

  const issueUrl = new URL(location);
  assert.match(issueUrl.searchParams.get("title"), /Prediction error/);
  assert.match(issueUrl.searchParams.get("body"), /Walla Walla/);
});

test("scopes private alert registration, update and deletion to a bearer handle", async () => {
  const origin = "https://example.com";
  const trip = "3-7-1800000000";
  const records = new Map();
  const sailing = {state: "waiting"};
  const env = {LIVE_BUCKET: {
    get: async key => key === "live/meta.json"
      ? {json: async () => ({generated_at: new Date().toISOString(), push_key: "public", alert_trips: {[trip]: sailing}})}
      : records.get(key) ? {size: records.get(key).length, json: async () => JSON.parse(records.get(key))} : null,
    put: (key, value) => records.set(key, value), head: key => records.has(key) ? {size: records.get(key).length} : null, delete: key => records.delete(key)
  }};
  const data = {action: "set", trip, handle: crypto.randomUUID(), minutes: 10, subscription: {
    endpoint: "https://fcm.googleapis.com/fcm/send/abc", keys: {p256dh: "B" + "a".repeat(86), auth: "a".repeat(22)}
  }};
  const send = (overrides, from = origin) => worker.fetch(new Request(origin + "/api/arrival-alert", {
    method: "POST", headers: {origin: from, "content-type": "application/json"}, body: JSON.stringify({...data, ...overrides})
  }), env);
  assert.equal((await send({}, "https://other.test")).status, 403);
  assert.equal((await send({subscription: {...data.subscription, endpoint: "http://localhost/"}})).status, 400);
  assert.equal((await send({trip: "3-7-1800000001"})).status, 409);
  assert.equal((await send({})).status, 200);
  assert.equal((await send({minutes: 5})).status, 200);
  assert.equal(records.size, 1);
  assert.deepEqual(await (await send({action: "status"})).json(), {minutes: 5, kind: "arrival"});
  sailing.state = "docked";
  assert.equal((await send({})).status, 409);
  assert.equal(JSON.parse(records.get(`private-alerts/live/${trip}/${data.handle}`)).minutes, 5);
  assert.equal((await send({kind: "departure"})).status, 200);
  assert.equal((await (await send({action: "status"})).json()).kind, "departure");
  sailing.state = "ended";
  assert.equal((await send({kind: "departure"})).status, 409);
  assert.equal((await send({action: "status", handle: crypto.randomUUID()})).status, 404);
  assert.equal((await send({action: "remove"})).status, 200);
  assert.equal(records.size, 0);
});

test("home screen installation preserves the selected sailing and app identity", async () => {
  const env = {ASSETS: {fetch: async () => Response.json({name: "Next Ferry", start_url: "/"})}};
  const trip = "3-7-1800000000";
  const response = await worker.fetch(new Request("https://example.com/api/reminder-manifest?trip=" + trip), env);
  assert.deepEqual(await response.json(), {name: "Next Ferry", id: "/", start_url: "/?reminder=" + trip});
});
