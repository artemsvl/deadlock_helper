// Hash router: #/ (matches), #/match/<id>, #/heroes, #/heroes/<id>
import { day, getMeta, h, hideTip } from "./ui.js";
import { renderMatches } from "./views/matches.js";
import { renderReplay } from "./views/replay.js";
import { renderHero, renderHeroes } from "./views/heroes.js";
import { renderMe } from "./views/me.js";
import { renderReview } from "./views/review.js";

let cleanup = null;

function parseHash() {
  const raw = location.hash.slice(1) || "/";
  const [path, query = ""] = raw.split("?");
  const [, section = "", id = "", sub = ""] = path.split("/");
  return { section, id, sub, params: new URLSearchParams(query) };
}

async function route() {
  cleanup?.();
  cleanup = null;
  hideTip();
  const view = document.getElementById("view");
  const { section, id, sub, params } = parseHash();
  const navKey = section === "heroes" ? "heroes" : ["me", "player", "review"].includes(section) ? "me" : "matches";
  for (const a of document.querySelectorAll("[data-nav]")) {
    if (a.dataset.nav === navKey) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  view.replaceChildren(h("p", { class: "loading" }, "Loading…"));
  try {
    if (section === "match" && id) cleanup = await renderReplay(view, Number(id), params);
    else if (section === "review" && id && sub) cleanup = await renderReview(view, Number(id), Number(sub));
    else if (section === "me") cleanup = await renderMe(view, null);
    else if (section === "player" && id) cleanup = await renderMe(view, Number(id));
    else if (section === "heroes" && id) cleanup = await renderHero(view, Number(id), params);
    else if (section === "heroes") cleanup = await renderHeroes(view, params);
    else cleanup = await renderMatches(view, params);
  } catch (err) {
    console.error(err);
    view.replaceChildren(h("p", { class: "error" }, `Couldn't load this page: ${err.message}`));
  }
  view.focus({ preventScroll: true });
}

async function showDataset() {
  const { dataset } = await getMeta();
  const el = document.getElementById("dataset");
  el.textContent = dataset.matches
    ? `${dataset.matches.toLocaleString()} high-level matches, ${day(dataset.first)} to ${day(dataset.last)}`
    : "No matches built yet";
}

window.addEventListener("hashchange", route);
route();
showDataset().catch(() => {});
