// Nova Cloud: un buzón mínimo para que el PC y el celular se sincronicen sin estar en la misma red ni encendidos a la vez.
// Solo guarda UN bloque cifrado (la agenda). Lo cifra el PC antes de subirlo: aquí nunca se ve ni un recordatorio en claro.
// Todo lo que pasa por aquí necesita el token («Authorization: Bearer …»), que solo conocen tu PC y tus celulares.

const MAX_BYTES = 1_500_000; // un campo de D1 admite ~2 MB; la agenda real pesa unos pocos KB
const MAX_CMD_BYTES = 8_000; // una orden (crear/quitar un recordatorio) pesa unos cientos de bytes
const MAX_QUEUE = 200; // órdenes esperando a que el PC encienda
const MAX_ACK = 100;
const KEEP_SECONDS = 30 * 86400; // lo que el PC no recoge en 30 días se descarta
const ID_RE = /^[A-Za-z0-9_-]{8,64}$/;
const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

let ready; // la tabla se crea la primera vez que llega una petición (sin pasos manuales para quien lo despliega)
function init(env) {
  // (D1 exige una sentencia por línea)
  ready ??= env.DB.exec(
    "CREATE TABLE IF NOT EXISTS box (name TEXT PRIMARY KEY, rev TEXT NOT NULL, blob TEXT NOT NULL, updated_at INTEGER NOT NULL)\n" +
    "CREATE TABLE IF NOT EXISTS cmds (id TEXT PRIMARY KEY, blob TEXT NOT NULL, created_at INTEGER NOT NULL)"
  ).catch((e) => { ready = undefined; throw e; });
  return ready;
}

const reply = (status, obj) => new Response(JSON.stringify(obj), { status, headers: JSON_HEADERS });

// comparación en tiempo constante (con una huella de cada texto, para que no dependa de la longitud)
async function sameSecret(a, b) {
  const enc = new TextEncoder();
  const [ha, hb] = await Promise.all([a, b].map(async (s) => new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(s)))));
  let diff = 0;
  for (let i = 0; i < ha.length; i++) diff |= ha[i] ^ hb[i];
  return diff === 0;
}

async function authorized(request, env) {
  const token = (env.NOVA_TOKEN || "").trim();
  if (token.length < 32) return null; // sin token largo configurado el buzón queda cerrado para todos
  const given = (request.headers.get("authorization") || "").replace(/^Bearer\s+/i, "").trim();
  return (await sameSecret(given, token)) ? true : false;
}

// Órdenes del celular para el PC (crear o quitar un recordatorio). Van cifradas con la clave: sin ella nadie puede inventar una.
// El celular las deja aquí; el PC las recoge cuando está encendido, las aplica y las borra (ack).
async function commands(request, env, isAck) {
  const now = Math.floor(Date.now() / 1000);
  if (isAck) {
    if (request.method !== "POST") return reply(405, { error: "método no permitido" });
    let body;
    try { body = JSON.parse(await request.text()); } catch { return reply(400, { error: "JSON no válido" }); }
    const ids = Array.isArray(body?.ids) ? body.ids.filter((i) => typeof i === "string" && ID_RE.test(i)) : [];
    if (!ids.length || ids.length > MAX_ACK) return reply(400, { error: "faltan ids (entre 1 y 100)" });
    await env.DB.batch(ids.map((id) => env.DB.prepare("DELETE FROM cmds WHERE id = ?1").bind(id)));
    return reply(200, { ok: true });
  }
  if (request.method === "GET") {
    await env.DB.prepare("DELETE FROM cmds WHERE created_at < ?1").bind(now - KEEP_SECONDS).run();
    const rows = await env.DB.prepare("SELECT id, blob, created_at FROM cmds ORDER BY created_at, rowid LIMIT 100").all();
    return reply(200, { commands: rows.results || [] });
  }
  if (request.method === "POST") {
    const text = await request.text();
    if (text.length > MAX_CMD_BYTES * 2) return reply(413, { error: "demasiado grande" });
    let body;
    try { body = JSON.parse(text); } catch { return reply(400, { error: "JSON no válido" }); }
    if (typeof body?.id !== "string" || !ID_RE.test(body.id) || typeof body?.blob !== "string" || !body.blob || body.blob.length > MAX_CMD_BYTES) {
      return reply(400, { error: "faltan id y blob (o son demasiado largos)" });
    }
    const count = await env.DB.prepare("SELECT COUNT(*) AS n FROM cmds").first();
    if ((count?.n ?? 0) >= MAX_QUEUE) return reply(429, { error: "hay demasiadas órdenes esperando: enciende el PC para que las aplique" });
    await env.DB.prepare("INSERT OR IGNORE INTO cmds (id, blob, created_at) VALUES (?1, ?2, ?3)").bind(body.id, body.blob, now).run();
    return reply(200, { ok: true });
  }
  return reply(405, { error: "método no permitido" });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/" && request.method === "GET") {
      return reply(200, { ok: true, service: "nova-cloud", version: 2 });
    }
    const isSnapshot = url.pathname === "/v1/snapshot";
    const isCommands = url.pathname === "/v1/commands";
    const isAck = url.pathname === "/v1/commands/ack";
    if (!isSnapshot && !isCommands && !isAck) return reply(404, { error: "no existe" });

    const auth = await authorized(request, env);
    if (auth === null) return reply(503, { error: "falta NOVA_TOKEN (mínimo 32 caracteres) en el Worker" });
    if (!auth) return reply(401, { error: "token no válido" });

    try {
      await init(env);
      if (isCommands || isAck) return await commands(request, env, isAck);
      if (request.method === "GET") {
        const row = await env.DB.prepare("SELECT rev, blob, updated_at FROM box WHERE name = 'snapshot'").first();
        if (!row) return reply(404, { error: "todavía no hay nada: Nova tiene que subir la agenda primero" });
        if (url.searchParams.get("since") === row.rev) return reply(200, { unchanged: true, rev: row.rev, updated_at: row.updated_at });
        return reply(200, { rev: row.rev, blob: row.blob, updated_at: row.updated_at });
      }
      if (request.method === "PUT") {
        const text = await request.text();
        if (text.length > MAX_BYTES) return reply(413, { error: "demasiado grande" });
        let body;
        try { body = JSON.parse(text); } catch { return reply(400, { error: "JSON no válido" }); }
        if (typeof body?.rev !== "string" || typeof body?.blob !== "string" || !body.rev || body.rev.length > 64 || !body.blob) {
          return reply(400, { error: "faltan rev y blob" });
        }
        const now = Math.floor(Date.now() / 1000);
        await env.DB.prepare(
          "INSERT INTO box (name, rev, blob, updated_at) VALUES ('snapshot', ?1, ?2, ?3) " +
          "ON CONFLICT(name) DO UPDATE SET rev = ?1, blob = ?2, updated_at = ?3"
        ).bind(body.rev, body.blob, now).run();
        return reply(200, { ok: true, rev: body.rev, updated_at: now });
      }
      return reply(405, { error: "método no permitido" });
    } catch (e) {
      return reply(500, { error: "error interno del buzón" });
    }
  },
};
