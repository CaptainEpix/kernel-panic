"use strict";

const CampaignNavigation = (() => {
  const lastOrderKey = "kernel-panic-last-order-v1";
  const route = order => `${order.engine_version === 2 ? "/construction" : "/"}?assignment=${encodeURIComponent(order.puzzle_id)}`;
  const home = id => id ? `/campaign?order=${encodeURIComponent(id)}` : "/campaign";
  const current = order => order.completed && !order.requires_revalidation;
  const established = orders => orders.some(order => order.completed || order.has_saved_solution || order.last_result);

  function cue(name, detail = {}) {
    document.dispatchEvent(new CustomEvent("kernel-panic:audio-cue", { detail: { name, ...detail } }));
  }

  function remember(id) {
    try { localStorage.setItem(lastOrderKey, id); } catch { /* Assignment links remain usable. */ }
  }

  function recent() {
    try { return localStorage.getItem(lastOrderKey); } catch { return null; }
  }

  function resume(orders) {
    const latest = recent();
    return orders.find(order => order.available && order.puzzle_id === latest) ||
      orders.find(order => order.available && !current(order)) ||
      orders.findLast(order => order.available);
  }

  function launch(orders, requested, training) {
    if (requested) {
      const order = orders.find(item => item.puzzle_id === requested);
      return order?.available && order.engine_version === 1 ? null :
        order?.available ? route(order) : home(requested);
    }
    if (!training.restarting && (training.started || established(orders))) return home();
    return null;
  }

  function bindLeave(leave) {
    window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
    for (const link of document.querySelectorAll("[data-leave-workspace]")) {
      link.addEventListener("click", event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        void leave(link.getAttribute("href"));
      });
    }
  }

  function certificationCues(before, after) {
    const unlocked = after.filter(item => item.available && !before.some(previous =>
      previous.puzzle_id === item.puzzle_id && previous.available));
    cue("campaign-progress");
    if (unlocked.length) cue("assignment-unlocked", { assignments: unlocked.map(item => item.puzzle_id) });
  }

  return { route, home, current, established, remember, recent, resume, launch, bindLeave, cue, certificationCues };
})();

if (typeof module !== "undefined") module.exports = CampaignNavigation;
