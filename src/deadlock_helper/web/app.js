// Hash router.
//   #/                     my games (home)        #/player/<account>   someone else's games
//   #/review/<match>/<acc> match review (?tab=)   #/match/<id>         replay (?t=, ?slot=)
//   #/heroes               hero grid              #/heroes/<id>        hero (?tab=, ?top=1)
//   #/builds/<id>          a published build      #/pro                high-level matches
//   #/plan?hero=&vs=       pre-game plan          #/about              data sources and accuracy checks
//   #/counters?hero=&item=&side=  threat -> answer table and buy-vs-buy explorer
//   #/settings             Claude key and model, account, deadlock-api key, cache, data updates
//   #/friends              friends and people you queue with  #/friends/<acc>  together, compare, teamwork, badges (?tab=)
import { clearTasks, h, hideTip } from "./ui.js";
import { renderMatches } from "./views/matches.js";
import { renderReplay } from "./views/replay.js";
import { renderHero, renderHeroes } from "./views/heroes.js";
import { renderMe } from "./views/me.js";
import { renderReview } from "./views/review.js";
import { renderBuild } from "./views/builds.js";
import { renderPlan } from "./views/plan.js";
import { renderAbout } from "./views/about.js";
import { renderCounters } from "./views/counterplay.js";
import { renderSettings } from "./views/settings.js";
import { renderFriends } from "./views/friends.js";

let cleanup = null;

function parseHash() {
  const raw = location.hash.slice(1) || "/";
  const [path, query = ""] = raw.split("?");
  const [, section = "", id = "", sub = ""] = path.split("/");
  return { section, id, sub, params: new URLSearchParams(query) };
}

const NAV = { plan: "plan", "": "home", player: "home", review: "home", heroes: "heroes", builds: "heroes", pro: "pro", counters: "counters", settings: "settings", friends: "friends" };
// a replay belongs to the section it was opened from (your review, a friend, pro matches); opened directly, to pro matches
let lastNav = "pro";

async function route() {
  cleanup?.();
  cleanup = null;
  hideTip();
  clearTasks();  // the previous page's background jobs no longer show
  const view = document.getElementById("view");
  view.style.removeProperty("--hero");
  const { section, id, sub, params } = parseHash();
  const nav = section === "match" ? lastNav : NAV[section];
  if (nav) lastNav = nav;
  for (const a of document.querySelectorAll("[data-nav]")) {
    if (a.dataset.nav === nav) {
      a.setAttribute("aria-current", "page");
      const bar = a.parentElement;  // narrow screens scroll the nav row sideways: keep the current section in view
      if (bar.scrollWidth > bar.clientWidth) bar.scrollTo({ left: a.offsetLeft - bar.offsetLeft - 16 });
    } else a.removeAttribute("aria-current");
  }
  view.replaceChildren(h("p", { class: "loading" }, "Loading…"));
  try {
    if (section === "match" && id) cleanup = await renderReplay(view, Number(id), params);
    else if (section === "review" && id && sub) cleanup = await renderReview(view, Number(id), Number(sub), params);
    else if (section === "player" && id) cleanup = await renderMe(view, Number(id), params);
    else if (section === "heroes" && id) cleanup = await renderHero(view, Number(id), params);
    else if (section === "builds" && id) cleanup = await renderBuild(view, Number(id), params);
    else if (section === "heroes") cleanup = await renderHeroes(view, params);
    else if (section === "pro") cleanup = await renderMatches(view, params);
    else if (section === "plan") cleanup = await renderPlan(view, params);
    else if (section === "about") cleanup = await renderAbout(view, params);
    else if (section === "counters") cleanup = await renderCounters(view, params);
    else if (section === "settings") cleanup = await renderSettings(view);
    else if (section === "friends") cleanup = await renderFriends(view, id ? Number(id) : null, params);
    else cleanup = await renderMe(view, null, params);
  } catch (err) {
    console.error(err);
    view.replaceChildren(h("p", { class: "error" }, `Couldn't load this page: ${err.message}`));
  }
  view.focus({ preventScroll: true });
}

window.addEventListener("hashchange", route);
route();
