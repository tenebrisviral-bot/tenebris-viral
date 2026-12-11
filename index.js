/**
 * Tenebris Studio Remote MCP Worker  v1.4.0
 *
 * v1.2 adds the video pipeline: submit_job, render_status, POST /api/image (used by the
 * GitHub render job) and GET /media/<tag>/<file> (public link for Buffer, unguessable tag).
 *
 * What changed from v1.0.0
 *  - Works with Claude's FREE plan: Claude custom connectors accept "no sign-in" or OAuth,
 *    not a static bearer header. So the secret can now live in the URL path:
 *        https://YOUR-WORKER.workers.dev/mcp/<STUDIO_API_TOKEN>
 *    (the Authorization: Bearer header still works for clients that support it).
 *  - New tool generate_image: free AI images from Cloudflare Workers AI (FLUX.1 schnell),
 *    runs on Cloudflare, so it works while your PC is off. Needs the "AI" binding.
 *  - Optional R2 storage: if you add an R2 binding called STUDIO_FILES, images are saved
 *    and returned as a link; otherwise the image is returned inline.
 *
 * Secrets (Settings -> Variables and Secrets):  STUDIO_API_TOKEN, GITHUB_TOKEN
 * Variables:  GITHUB_OWNER, GITHUB_REPO, GITHUB_BRANCH (optional, default main)
 * Bindings:   AI (Workers AI)  [required for generate_image]
 *             STUDIO_FILES (R2 bucket)  [optional]
 */
const VERSION = "1.4.0";
const PRODUCE_WORKFLOW = "produce.yml";
const IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell";

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      ...extra
    }
  });
}
const rpcResult = (id, result) => json({ jsonrpc: "2.0", id, result });
const rpcError = (id, code, message) =>
  json({ jsonrpc: "2.0", id, error: { code, message } });
const textResult = (text, structuredContent) => ({
  content: [{ type: "text", text }],
  ...(structuredContent ? { structuredContent } : {})
});

// Compare secrets without bailing out at the first different character.
function safeEqual(a, b) {
  const x = new TextEncoder().encode(String(a));
  const y = new TextEncoder().encode(String(b));
  let diff = x.length ^ y.length;
  const n = Math.max(x.length, y.length);
  for (let i = 0; i < n; i++) diff |= (x[i] || 0) ^ (y[i] || 0);
  return diff === 0;
}

// Authorised if the bearer header matches, or the URL path / ?k= carries the secret.
function authorised(request, env, pathSecret) {
  const token = env.STUDIO_API_TOKEN;
  if (!token || token.length < 16) return false; // refuse to run with a weak/missing secret
  const header = request.headers.get("authorization") || "";
  if (safeEqual(header, `Bearer ${token}`)) return true;
  if (pathSecret && safeEqual(pathSecret, token)) return true;
  return false;
}

async function github(env, path, init = {}) {
  const response = await fetch(`https://api.github.com${path}`, {
    ...init,
    headers: {
      "Authorization": `Bearer ${env.GITHUB_TOKEN}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "tenebris-studio-cloud-worker",
      ...(init.headers || {})
    }
  });
  const bodyText = await response.text();
  let body;
  try { body = bodyText ? JSON.parse(bodyText) : null; }
  catch { body = { message: bodyText.slice(0, 1000) }; }
  if (!response.ok) {
    throw new Error(`GitHub API ${response.status}: ${body?.message || "request failed"}`);
  }
  return { response, body };
}

const PUSH_OK = [/^cloud\//, /^docs\//, /^jobs\//, /^README\.md$/];
function safePath(raw, forWrite) {
  const p = String(raw || "").replace(/^\/+/, "").trim();
  if (forWrite) {
    if (!p || p.length > 200 || p.includes("..") || p.includes("\\") || /(^|\/)\.git(\/|$)/.test(p)) throw new Error("Bad path.");
    if (!PUSH_OK.some(r => r.test(p))) throw new Error("Pushing is allowed only in cloud/, docs/, jobs/ and README.md.");
  } else if (p.includes("..") || p.length > 200) throw new Error("Bad path.");
  return p.split("/").map(encodeURIComponent).join("/");
}
function utf8ToB64(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = ""; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
function b64ToUtf8(b64) {
  const bin = atob(b64.replace(/\n/g, ""));
  return new TextDecoder().decode(Uint8Array.from(bin, c => c.charCodeAt(0)));
}

function toolsList() {
  return [
    {
      name: "studio_health",
      description: "Check that the Tenebris cloud Worker is online and which features are configured.",
      inputSchema: { type: "object", properties: {}, additionalProperties: false }
    },
    {
      name: "generate_image",
      description: "Generate one free AI image (FLUX.1 schnell on Cloudflare Workers AI). Free allowance is limited per day and resets 00:00 UTC; when it runs out, calls fail until the reset.",
      inputSchema: {
        type: "object",
        properties: {
          prompt: { type: "string", description: "What the image should show (max ~2000 characters)." },
          steps: { type: "integer", minimum: 1, maximum: 8, description: "Quality steps. 4 is the default; more costs more of the free allowance." }
        },
        required: ["prompt"],
        additionalProperties: false
      }
    },
    {
      name: "submit_job",
      description: "Start production of ONE finished vertical MP4 on GitHub Actions (free). Pass the job object (dept, title, caption, hashtags, cast, scenes[{speaker,text,image_prompt}], optional hook/music). Returns a job_id; poll render_status. Takes about 3-12 minutes.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string", description: "Short lowercase id such as drama-2026-11-15 (letters, digits, dashes). A random suffix is added." },
          job: { type: "object", description: "The job object (see docs/PIPELINE.md)." }
        },
        required: ["job_id", "job"],
        additionalProperties: false
      }
    },
    {
      name: "render_status",
      description: "Check a submitted job. When finished it returns public media URLs (video, thumbnail, subtitles) for Buffer and the quality report.",
      inputSchema: {
        type: "object",
        properties: { job_id: { type: "string", description: "The job_id returned by submit_job." } },
        required: ["job_id"],
        additionalProperties: false
      }
    },
    {
      name: "repo_list",
      description: "List files and folders in the studio GitHub repo (path '' = top level).",
      inputSchema: {
        type: "object",
        properties: { path: { type: "string" } },
        additionalProperties: false
      }
    },
    {
      name: "repo_read",
      description: "Read one text file from the studio GitHub repo (max 200 KB).",
      inputSchema: {
        type: "object",
        properties: { path: { type: "string" } },
        required: ["path"],
        additionalProperties: false
      }
    },
    {
      name: "repo_push",
      description: "Create or replace ONE text file in the studio GitHub repo (commit to the main branch). Allowed: cloud/, docs/, jobs/, README.md. Max 200 KB. Give the full new file content.",
      inputSchema: {
        type: "object",
        properties: {
          path: { type: "string", description: "For example cloud/produce.py" },
          content: { type: "string", description: "Full text of the file" },
          message: { type: "string", description: "Short commit message" }
        },
        required: ["path", "content"],
        additionalProperties: false
      }
    }
  ];
}

async function callTool(name, args, env, origin, token) {
  const owner = env.GITHUB_OWNER;
  const repo = env.GITHUB_REPO;
  const branch = env.GITHUB_BRANCH || "main";

  if (name === "studio_health") {
    const data = {
      status: "online",
      studio: "Tenebris Cloud Studio",
      version: VERSION,
      githubConfigured: Boolean(owner && repo && env.GITHUB_TOKEN),
      imageGenerationConfigured: Boolean(env.AI),
      imageStorageConfigured: Boolean(env.STUDIO_FILES),
      produceWorkflow: PRODUCE_WORKFLOW,
      mediaProxy: Boolean(owner && repo && env.GITHUB_TOKEN)
    };
    return textResult(JSON.stringify(data, null, 2), data);
  }

  if (name === "generate_image") {
    if (!env.AI) throw new Error('Workers AI is not connected. Add a binding named "AI" (Worker -> Settings -> Bindings -> Workers AI).');
    const prompt = String(args.prompt || "").trim();
    if (!prompt) throw new Error("prompt is required.");
    if (prompt.length > 2000) throw new Error("prompt is too long (max 2000 characters).");
    const steps = Math.max(1, Math.min(8, Number(args.steps) || 4));
    const out = await env.AI.run(IMAGE_MODEL, { prompt, steps });
    const b64 = out && typeof out.image === "string" ? out.image : null;
    if (!b64) throw new Error("Workers AI returned no image.");
    if (env.STUDIO_FILES) {
      const key = `img-${Date.now()}-${crypto.randomUUID().slice(0, 8)}.jpg`;
      const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
      await env.STUDIO_FILES.put(key, bytes, { httpMetadata: { contentType: "image/jpeg" } });
      const url = `${origin}/files/${key}?k=${encodeURIComponent(token)}`;
      return {
        content: [
          { type: "image", data: b64, mimeType: "image/jpeg" },
          { type: "text", text: `Saved to storage as ${key}. Private link: ${url}` }
        ]
      };
    }
    return {
      content: [
        { type: "image", data: b64, mimeType: "image/jpeg" },
        { type: "text", text: "Image generated (not saved; add an R2 binding named STUDIO_FILES to keep files)." }
      ]
    };
  }

  if (!owner || !repo || !env.GITHUB_TOKEN) {
    throw new Error("Missing GitHub configuration. Set GITHUB_OWNER, GITHUB_REPO and GITHUB_TOKEN.");
  }

  if (name === "repo_list" || name === "repo_read" || name === "repo_push") {
    const base = `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/contents`;
    if (name === "repo_list") {
      const { body } = await github(env, `${base}/${safePath(args.path, false)}?ref=${encodeURIComponent(branch)}`);
      const rows = Array.isArray(body) ? body.map(f => `${f.type === "dir" ? "[dir] " : ""}${f.path}${f.type === "file" ? ` (${f.size} bytes)` : ""}`) : [`${body.path} (file)`];
      return textResult(rows.join("\n"), { items: rows });
    }
    if (name === "repo_read") {
      const { body } = await github(env, `${base}/${safePath(args.path, false)}?ref=${encodeURIComponent(branch)}`);
      if (Array.isArray(body) || body.type !== "file") throw new Error("That path is a folder. Use repo_list.");
      if (body.size > 200000 || !body.content) throw new Error("File is too big to read here (max 200 KB).");
      return textResult(b64ToUtf8(body.content));
    }
    const path = safePath(args.path, true);
    const content = String(args.content ?? "");
    if (!content.trim()) throw new Error("content is empty. Send the full file text.");
    if (content.length > 200000) throw new Error("File is too big (max 200 KB).");
    let sha;
    try { sha = (await github(env, `${base}/${path}?ref=${encodeURIComponent(branch)}`)).body.sha; }
    catch (e) { if (!/ 404:/.test(String(e.message))) throw e; }
    const msg = String(args.message || `Update ${args.path} (via studio)`).slice(0, 200);
    const { body } = await github(env, `${base}/${path}`, {
      method: "PUT",
      body: JSON.stringify({ message: msg, content: utf8ToB64(content), branch, ...(sha ? { sha } : {}) })
    });
    const data = { path: body.content.path, commit: body.commit.sha.slice(0, 7), created: !sha, url: body.content.html_url };
    return textResult(`${sha ? "Updated" : "Created"} ${data.path} (commit ${data.commit}). ${data.url}`, data);
  }

  if (name === "submit_job") {
    const base = String(args.job_id || "").toLowerCase().replace(/[^a-z0-9-]/g, "-").replace(/-+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
    if (base.length < 3) throw new Error("job_id must be at least 3 letters/digits.");
    const job = args.job;
    if (!job || typeof job !== "object" || !Array.isArray(job.scenes) || job.scenes.length < 1 || job.scenes.length > 30) {
      throw new Error("job.scenes must be a list of 1-30 scenes.");
    }
    job.scenes.forEach((sc, i) => {
      if (!sc || typeof sc.text !== "string" || !sc.text.trim()) throw new Error(`scene ${i + 1} has no text. Silent scenes are not allowed.`);
    });
    const jobId = `${base}-${crypto.randomUUID().slice(0, 6)}`;
    job.id = jobId;
    const payload = JSON.stringify(job);
    if (payload.length > 60000) throw new Error("job is too large (max 60000 characters).");
    await github(
      env,
      `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions/workflows/${PRODUCE_WORKFLOW}/dispatches`,
      { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ref: branch, inputs: { job_id: jobId, job: payload } }) }
    );
    const data = { submitted: true, job_id: jobId, scenes: job.scenes.length, next: "Call render_status with this job_id in a few minutes." };
    return textResult(JSON.stringify(data, null, 2), data);
  }

  if (name === "render_status") {
    const jobId = String(args.job_id || "");
    if (!/^[a-z0-9-]{3,60}$/.test(jobId)) throw new Error("Bad job_id.");
    const tag = `tn-${jobId}`;
    const repoPath = `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;
    let release = null;
    try { release = (await github(env, `${repoPath}/releases/tags/${tag}`)).body; } catch (e) { release = null; }
    if (release) {
      const media = {};
      for (const a of release.assets || []) media[a.name] = `${origin}/media/${tag}/${a.name}`;
      const data = { state: "finished", job_id: jobId, media, note: "Media URLs are public but unguessable. Check meta.json in the release for the quality report and warnings." };
      return textResult(JSON.stringify(data, null, 2), data);
    }
    const { body } = await github(env, `${repoPath}/actions/workflows/${PRODUCE_WORKFLOW}/runs?per_page=20`);
    const run = (body.workflow_runs || []).find(r => (r.display_title || "").includes(jobId));
    if (!run) {
      const data = { state: "not_found", job_id: jobId, note: "No run yet. GitHub can take up to a minute to start it." };
      return textResult(JSON.stringify(data, null, 2), data);
    }
    const state = run.status !== "completed" ? "running" : (run.conclusion === "success" ? "finished_without_release" : "failed");
    const data = { state, job_id: jobId, status: run.status, conclusion: run.conclusion, runUrl: run.html_url };
    return textResult(JSON.stringify(data, null, 2), data);
  }

  throw new Error(`Unknown tool: ${name}`);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/health") {
      return json({ status: "online", studio: "Tenebris Cloud Studio", version: VERSION });
    }

    // Saved images: /files/<key>?k=<secret>
    if (request.method === "GET" && path.startsWith("/files/")) {
      if (!env.STUDIO_FILES || !authorised(request, env, url.searchParams.get("k"))) {
        return json({ error: "Unauthorized" }, 401);
      }
      const key = decodeURIComponent(path.slice("/files/".length));
      if (!/^[A-Za-z0-9._-]+$/.test(key)) return json({ error: "Bad key" }, 400);
      const object = await env.STUDIO_FILES.get(key);
      if (!object) return json({ error: "Not found" }, 404);
      return new Response(object.body, {
        headers: {
          "content-type": object.httpMetadata?.contentType || "application/octet-stream",
          "cache-control": "private, max-age=3600"
        }
      });
    }

    // Image endpoint used by the GitHub render job: POST /api/image  (Bearer secret)
    if (request.method === "POST" && path === "/api/image") {
      if (!authorised(request, env, "")) return json({ error: "Unauthorized" }, 401);
      if (!env.AI) return json({ error: "Workers AI binding missing" }, 500);
      try {
        const body = await request.json();
        const prompt = String(body.prompt || "").trim();
        if (!prompt || prompt.length > 2000) return json({ error: "prompt required (max 2000 characters)" }, 400);
        const steps = Math.max(1, Math.min(8, Number(body.steps) || 4));
        const out = await env.AI.run(IMAGE_MODEL, { prompt, steps });
        if (!out || typeof out.image !== "string") return json({ error: "Workers AI returned no image" }, 502);
        const bytes = Uint8Array.from(atob(out.image), c => c.charCodeAt(0));
        return new Response(bytes, { headers: { "content-type": "image/jpeg", "cache-control": "no-store" } });
      } catch (e) {
        return json({ error: e?.message || "image failed" }, 502);
      }
    }

    // Public media proxy for Buffer: GET /media/<tn-tag>/<file>. Tag contains a random suffix.
    const media = path.match(/^\/media\/(tn-[a-z0-9-]{3,70})\/([A-Za-z0-9._-]{1,80})$/);
    if (media && (request.method === "GET" || request.method === "HEAD")) {
      if (!env.GITHUB_TOKEN || !env.GITHUB_OWNER || !env.GITHUB_REPO) return json({ error: "Not configured" }, 500);
      const [, tag, file] = media;
      let rel;
      try {
        rel = (await github(env, `/repos/${encodeURIComponent(env.GITHUB_OWNER)}/${encodeURIComponent(env.GITHUB_REPO)}/releases/tags/${tag}`)).body;
      } catch { return json({ error: "Not found" }, 404); }
      const asset = (rel.assets || []).find(a => a.name === file);
      if (!asset) return json({ error: "Not found" }, 404);
      const headers = { "Authorization": `Bearer ${env.GITHUB_TOKEN}`, "Accept": "application/octet-stream", "User-Agent": "tenebris-studio-cloud-worker" };
      const range = request.headers.get("range");
      if (range) headers["Range"] = range;
      const upstream = await fetch(asset.url, { method: request.method, headers });
      const types = { mp4: "video/mp4", jpg: "image/jpeg", srt: "text/plain; charset=utf-8", json: "application/json" };
      const out = new Headers();
      out.set("content-type", types[file.split(".").pop()] || "application/octet-stream");
      for (const h of ["content-length", "content-range", "accept-ranges"]) {
        const v = upstream.headers.get(h); if (v) out.set(h, v);
      }
      if (!out.has("accept-ranges")) out.set("accept-ranges", "bytes");
      out.set("cache-control", "public, max-age=3600");
      return new Response(request.method === "HEAD" ? null : upstream.body, { status: upstream.status, headers: out });
    }

    // /mcp  or  /mcp/<secret>
    const match = path.match(/^\/mcp(?:\/([^/]+))?\/?$/);
    if (!match) return json({ error: "Not found. Use /health or /mcp." }, 404);
    const pathSecret = match[1] ? decodeURIComponent(match[1]) : "";

    if (!authorised(request, env, pathSecret)) {
      return json({ error: "Unauthorized" }, 401, { "www-authenticate": 'Bearer realm="Tenebris Studio"' });
    }
    if (request.method !== "POST") {
      return json({ error: "Use POST for MCP JSON-RPC requests." }, 405, { allow: "POST" });
    }

    let message;
    try { message = await request.json(); }
    catch { return rpcError(null, -32700, "Parse error"); }
    if (!message || message.jsonrpc !== "2.0" || typeof message.method !== "string") {
      return rpcError(message?.id ?? null, -32600, "Invalid Request");
    }
    // Notifications carry no id and get no JSON-RPC response.
    if (message.method.startsWith("notifications/")) return new Response(null, { status: 202 });

    const id = message.id ?? null;
    try {
      switch (message.method) {
        case "initialize":
          return rpcResult(id, {
            protocolVersion: message.params?.protocolVersion || "2025-03-26",
            capabilities: { tools: {} },
            serverInfo: { name: "tenebris-studio", version: VERSION }
          });
        case "ping":
          return rpcResult(id, {});
        case "tools/list":
          return rpcResult(id, { tools: toolsList() });
        case "tools/call": {
          const token = pathSecret || (request.headers.get("authorization") || "").replace(/^Bearer /, "");
          const result = await callTool(message.params?.name, message.params?.arguments || {}, env, url.origin, token);
          return rpcResult(id, result);
        }
        default:
          return rpcError(id, -32601, `Method not found: ${message.method}`);
      }
    } catch (error) {
      return rpcResult(id, { isError: true, content: [{ type: "text", text: error?.message || "Unexpected error" }] });
    }
  }
};
