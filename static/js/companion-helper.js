/* Original Sakura flower helper. No third-party character assets or AI model are loaded. */
export function installCompanionHelper() {
  if (
    window.SAKURA_EDITION === "vtuber" ||
    document.getElementById("companion-task-helper")
  )
    return;
  const root = document.createElement("aside");
  root.id = "companion-task-helper";
  root.hidden = true;
  root.setAttribute("aria-label", "Sakura task helper");
  root.style.cssText =
    "position:fixed;right:min(460px,24vw);bottom:85px;z-index:1100;max-width:190px;text-align:center;pointer-events:auto;padding:8px;border-radius:18px;background:var(--panel-bg,#20272f);color:var(--text-primary,#f3f6fa);box-shadow:0 4px 20px #0003";
  root.innerHTML =
    '<svg viewBox="0 0 100 100" width="78" height="78" role="img" aria-label="Sakura flower assistant"><g data-petals fill="#f0a7ca"><ellipse cx="50" cy="26" rx="16" ry="23"/><ellipse cx="50" cy="26" rx="16" ry="23" transform="rotate(72 50 50)"/><ellipse cx="50" cy="26" rx="16" ry="23" transform="rotate(144 50 50)"/><ellipse cx="50" cy="26" rx="16" ry="23" transform="rotate(216 50 50)"/><ellipse cx="50" cy="26" rx="16" ry="23" transform="rotate(288 50 50)"/></g><circle cx="50" cy="50" r="25" fill="#ffe8ac"/><circle cx="41" cy="46" r="3"/><circle cx="59" cy="46" r="3"/><path data-mouth d="M40 57Q50 67 60 57" fill="none" stroke="#463b37" stroke-width="3" stroke-linecap="round"/></svg><p data-status role="status" style="margin:0;font-size:12px;overflow-wrap:anywhere"></p>';
  document.body.append(root);
  let enabled = false,
    local = false,
    busy = false,
    timer = null,
    animation = null;
  const text = root.querySelector("[data-status]"),
    petals = root.querySelector("[data-petals]");
  petals.style.transformOrigin = "50px 50px";
  function present(state) {
    const working = ["working", "running", "planning"].includes(state.state);
    text.textContent =
      (state.title || "Sakura helper") + (state.step ? " · " + state.step : "");
    root.dataset.state = state.state;
    if (working && !animation && !window.matchMedia('(prefers-reduced-motion: reduce)').matches)
      animation = petals.animate(
        [{ transform: "rotate(0deg)" }, { transform: "rotate(360deg)" }],
        { duration: 3500, iterations: Infinity },
      );
    if (!working && animation) {
      animation.cancel();
      animation = null;
    }
    root
      .querySelector("[data-mouth]")
      .setAttribute(
        "d",
        state.state === "failed"
          ? "M40 64Q50 54 60 64"
          : state.state === "awaiting_approval"
            ? "M47 58Q50 54 53 58Q50 65 47 58"
            : "M40 57Q50 67 60 57",
      );
  }
  async function poll() {
    if (
      !enabled ||
      busy ||
      document.visibilityState === "hidden" ||
      document.body.classList.contains("agent-mode") ||
      document.body.classList.contains("vtuber-mode")
    )
      return;
    busy = true;
    try {
      const response = await fetch("/api/features/task-monitor", {
        signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw Error();
      const data = await response.json();
      if (enabled)
        present(
          local && data.state === "idle"
            ? { state: "working", title: "Listening and preparing a reply" }
            : data,
        );
    } catch {
      if (enabled)
        present({ state: "unavailable", title: "Task status unavailable" });
    } finally {
      busy = false;
    }
  }
  const configure = (event) => {
    enabled = !!event.detail?.enabled;
    root.hidden = !enabled;
    clearInterval(timer);
    if (enabled) {
      void poll();
      timer = setInterval(poll, 2500);
    } else if (animation) {
      animation.cancel();
      animation = null;
    }
  };
  const progress = (event) => {
    local = !!event.detail?.active;
    if (enabled) {
      present(
        local
          ? { state: "working", title: "Preparing your reply" }
          : { state: "idle", title: "Ready" },
      );
      if (!local) void poll();
    }
  };
  window.addEventListener("sakura-helper-config", configure);
  window.addEventListener("sakura-task-progress", progress);
  const visibility = new MutationObserver(() => {
    root.hidden =
      !enabled ||
      document.body.classList.contains("agent-mode") ||
      document.body.classList.contains("vtuber-mode");
  });
  visibility.observe(document.body, {
    attributes: true,
    attributeFilter: ["class"],
  });
  window.addEventListener(
    "pagehide",
    () => {
      clearInterval(timer);
      animation?.cancel();
      visibility.disconnect();
      window.removeEventListener("sakura-helper-config", configure);
      window.removeEventListener("sakura-task-progress", progress);
    },
    { once: true },
  );
}
