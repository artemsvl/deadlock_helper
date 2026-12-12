// Settings: whose games, the Claude key and model, the deadlock-api key, the game cache and data updates.
// Saved by the server in <data dir>/settings.json; keys are never sent back to the page, only their last 4 characters.
import { h, api, post, parseAccount, setStoredAccount, storedAccount, forgetMe } from "../ui.js";

const SOURCE = { settings: "saved here", env: "from .env" };
const mb = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)} GB` : `${Math.round(v)} MB`);
const when = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–");

export async function renderSettings(view) {
  let s = await api("/api/settings");
  let timer = null;
  const root = h("div", { class: "settings" });
  view.replaceChildren(
    h("div", { class: "page-head" },
      h("h1", {}, "Settings"),
      h("p", { class: "lede" }, "Saved on this computer, in the app's data folder. Nothing here goes into a benchmark pack, ",
        "and a value saved here is used instead of the one in .env.")),
    root);

  const draw = () => root.replaceChildren(accountSection(), claudeSection(), dataSection(), cacheSection(), deadlockSection());
  const refresh = (next) => { s = next; draw(); };

  // a status line under a form: ok (green), bad (stamp red) or plain
  function status() {
    const p = h("p", { class: "settings-status small", role: "status" });
    p.set = (text, kind = "") => { p.textContent = text; p.className = `settings-status small ${kind}`; };
    return p;
  }

  async function run(button, line, fn) {
    button.disabled = true;
    try { await fn(); } catch (err) { line.set(err.message, "bad"); } finally { button.disabled = false; }
  }

  function section(title, lede, ...body) {
    return h("section", { class: "section" },
      h("h2", {}, title),
      lede ? h("p", { class: "lede" }, lede) : null,
      h("div", { class: "panel settings-panel" }, ...body));
  }

  // ------------------------------------------------------------------ account
  function accountSection() {
    const line = status();
    const input = h("input", { name: "account", type: "search", placeholder: "Account id or Steam profile link",
      "aria-label": "Your account id or Steam profile link", value: s.account_id ?? "" });
    const browser = storedAccount();
    const save = h("button", { class: "btn primary", type: "submit" }, "Save");
    const form = h("form", { class: "settings-row", onsubmit: (e) => {
      e.preventDefault();
      const id = parseAccount(input.value);
      if (id == null) return line.set("That doesn't look like an account id or a Steam profile link with a number in it.", "bad");
      run(save, line, async () => {
        refresh(await post("/api/settings", { account_id: id }));
        setStoredAccount(id); // this browser follows the saved account
        forgetMe();
      });
    } }, input, save);
    return section("Your account", null,
      h("p", {}, s.account_id
        ? ["My games shows account ", h("strong", {}, s.account_id), ` (${SOURCE[s.account_source] ?? "saved"}).`]
        : "No account saved: My games asks for one."),
      browser != null && browser !== s.account_id
        ? h("p", { class: "small muted" }, `This browser is set to show account ${browser} (chosen on My games). Saving here switches it back.`)
        : null,
      form, line);
  }

  // ------------------------------------------------------------------ Claude
  function claudeSection() {
    const c = s.claude;
    const line = status();
    const key = h("input", { type: "password", name: "claude-key", autocomplete: "off", spellcheck: "false",
      placeholder: c.set ? "Paste a new key to replace it" : "sk-ant-…", "aria-label": "Claude API key" });
    const model = () => root.querySelector("input[name=coach-model]:checked")?.value ?? c.model;
    const check = h("button", { class: "btn", type: "button", onclick: () => run(check, line, async () => {
      line.set("Checking…");
      const r = await post("/api/settings/check-claude", { key: key.value.trim() || null, model: model() });
      line.set(r.message, r.ok ? "ok" : "bad");
    }) }, "Check");
    const save = h("button", { class: "btn primary", type: "submit" }, "Save key");
    const remove = c.source === "settings"
      ? h("button", { class: "btn small", type: "button", onclick: () => run(remove, line, async () => {
        refresh(await post("/api/settings", { anthropic_api_key: "" }));
      }) }, "Remove saved key")
      : null;
    const form = h("form", { class: "settings-row", onsubmit: (e) => {
      e.preventDefault();
      const v = key.value.trim();
      if (!v) return line.set("Paste a key first.", "bad");
      run(save, line, async () => {
        const r = await post("/api/settings/check-claude", { key: v, model: model() });
        if (!r.ok) return line.set(r.message, "bad");
        refresh(await post("/api/settings", { anthropic_api_key: v }));
        forgetMe();
      });
    } }, key, check, save);

    const models = h("fieldset", { class: "settings-models" },
      h("legend", {}, "Model for written reviews"),
      c.models.map((m) => h("label", { class: "settings-model" },
        h("input", { type: "radio", name: "coach-model", value: m.id, checked: m.id === c.model,
          onchange: () => run(save, line, async () => {
            refresh(await post("/api/settings", { coach_model: m.id }));
            forgetMe();
          }) }),
        h("span", {}, h("strong", {}, m.name), h("span", { class: "small muted" }, m.note)))));

    return section("Written reviews (Claude)",
      "Reviews, the numbers and the replay all work without this. With a key, a match review and your recent-games page get a short written plan from Claude, paid from your own API account.",
      h("p", {}, c.set ? ["Key ", h("strong", {}, c.hint), ` (${SOURCE[c.source]}).`] : "No key yet. ",
        c.set ? null : ["Create one at ", h("a", { href: "https://console.anthropic.com/settings/keys", target: "_blank", rel: "noopener" }, "console.anthropic.com"), "."]),
      form, line, remove, models,
      h("p", { class: "small muted" }, "Each written review is one request and is kept, so opening it again costs nothing. ",
        "Saving a key checks it first with a free token count."));
  }

  // ------------------------------------------------------------------ benchmark data
  function dataSection() {
    const d = s.data;
    const line = status();
    const range = d.matches
      ? `${d.matches.toLocaleString()} benchmark matches, ${new Date(d.first).toLocaleDateString()} to ${new Date(d.last).toLocaleDateString()}.`
      : "No benchmark matches loaded.";
    if (!d.lite) {
      return section("Benchmark data", null,
        h("p", {}, range),
        h("p", { class: "small muted" }, "Built on this computer in ", h("code", {}, d.root), ". Update it with ",
          h("code", {}, "deadlock-helper refresh"), ", or share it with ", h("code", {}, "deadlock-helper pack"), "."));
    }
    const job = d.sync;
    const p = d.pack;
    const checkBtn = h("button", { class: "btn", type: "button", disabled: job.running, onclick: () => run(checkBtn, line, async () => {
      line.set("Looking at the pack…");
      refresh(await post("/api/settings/check-update"));
    }) }, "Check for updates");
    const updateBtn = h("button", { class: "btn primary", type: "button", disabled: job.running, onclick: () => run(updateBtn, line, async () => {
      refresh(await post("/api/settings/update"));
      poll();
    }) }, "Update now");
    let state = null;
    if (job.running) state = h("p", { class: "settings-status small" }, `Updating… ${job.log.at(-1) ?? ""}`);
    else if (job.error) state = h("p", { class: "settings-status small bad" }, `The update failed: ${job.error}`);
    else if (job.result) state = h("p", { class: "settings-status small ok" },
      `Updated: ${job.result.fetched} files fetched, ${job.result.removed} removed. Reload the page to see the new data.`);
    else if (job.check) state = h("p", { class: `settings-status small ${job.check.fetch ? "" : "ok"}` },
      job.check.fetch ? `${job.check.fetch} new files, ${mb(job.check.bytes / 1e6)} to download (pack made ${when(job.check.created)}).`
        : "Up to date.");
    return section("Benchmark data", "The matches your games are compared with, from the pack you were given.",
      h("p", {}, range),
      h("dl", { class: "settings-facts small" },
        h("dt", {}, "Pack"), h("dd", {}, h("code", {}, p?.source ?? "–")),
        h("dt", {}, "Made"), h("dd", {}, when(p?.created)),
        h("dt", {}, "Last synced"), h("dd", {}, when(p?.synced)),
        h("dt", {}, "Size"), h("dd", {}, p?.total_bytes ? mb(p.total_bytes / 1e6) : "–")),
      h("div", { class: "settings-row" }, checkBtn, job.check?.fetch || job.running ? updateBtn : null),
      state, line);
  }

  function poll() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const next = await api("/api/settings");
        refresh(next);
        if (next.data.sync.running) poll();
      } catch { poll(); }
    }, 1000);
  }

  // ------------------------------------------------------------------ cache
  function cacheSection() {
    const c = s.cache;
    const line = status();
    if (!c.lite) {
      return section("Downloaded matches", null,
        h("p", {}, `${c.raw_games.toLocaleString()} matches on disk (${mb(c.raw_mb)}).`),
        h("p", { class: "small muted" }, "With full data these are what the tables are built from, so the app never deletes them."));
    }
    const size = h("input", { type: "number", min: 50, step: 50, value: c.limit_mb, "aria-label": "Cache size in MB", style: { width: "7rem" } });
    const save = h("button", { class: "btn", type: "submit" }, "Save");
    const clear = h("button", { class: "btn small", type: "button", onclick: () => run(clear, line, async () => {
      const r = await post("/api/settings/clear-cache");
      refresh(r);
    }) }, "Clear downloaded matches");
    const used = Math.min(1, c.raw_mb / c.limit_mb);
    return section("Downloaded matches",
      "Games and replays you open are downloaded from deadlock-api.com and kept here. When the cache is full the matches opened longest ago are deleted; they download again if you open them.",
      h("div", { class: "settings-meter", role: "img", "aria-label": `${mb(c.raw_mb)} of ${mb(c.limit_mb)} used` },
        h("span", { style: { width: `${(used * 100).toFixed(1)}%` } })),
      h("p", { class: "small" }, `${c.raw_games} matches, ${mb(c.raw_mb)} of ${mb(c.limit_mb)}.`,
        c.local_games ? ` Plus ${c.local_games} of your games kept as small tables (${mb(c.local_mb)}) for the map and progress pages; those stay.` : ""),
      h("form", { class: "settings-row", onsubmit: (e) => {
        e.preventDefault();
        run(save, line, async () => refresh(await post("/api/settings", { cache_mb: size.value })));
      } }, h("label", { class: "field" }, "Keep up to", size, "MB"), save, clear),
      line);
  }

  // ------------------------------------------------------------------ deadlock-api
  function deadlockSection() {
    const k = s.deadlock_api;
    const line = status();
    const key = h("input", { type: "password", autocomplete: "off", spellcheck: "false", "aria-label": "deadlock-api.com key",
      placeholder: k.set ? "Paste a new key to replace it" : "Optional" });
    const save = h("button", { class: "btn", type: "submit" }, "Save key");
    const remove = k.source === "settings"
      ? h("button", { class: "btn small", type: "button", onclick: () => run(remove, line, async () => {
        refresh(await post("/api/settings", { deadlock_api_key: "" }));
      }) }, "Remove saved key")
      : null;
    return section("deadlock-api.com key", "Optional. Match data comes from deadlock-api.com, which works without a key; a key only raises its rate limits.",
      h("p", {}, k.set ? ["Key ", h("strong", {}, k.hint), ` (${SOURCE[k.source]}).`] : "No key (fine for normal use)."),
      h("form", { class: "settings-row", onsubmit: (e) => {
        e.preventDefault();
        if (!key.value.trim()) return line.set("Paste a key first.", "bad");
        run(save, line, async () => refresh(await post("/api/settings", { deadlock_api_key: key.value.trim() })));
      } }, key, save),
      line, remove);
  }

  draw();
  if (s.data.sync?.running) poll();
  return () => clearTimeout(timer);
}
