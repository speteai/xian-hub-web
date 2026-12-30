/* Runs before the page is drawn, so the colours and the scroll position are right from the start. */
(() => {
  const root = document.documentElement;
  const PLACE = "hub-place";

  const system = matchMedia("(prefers-color-scheme: dark)");
  const chosen = () => localStorage.getItem("theme");
  const paint = () => {
    const dark = chosen() === "dark" || (chosen() !== "light" && system.matches);
    root.classList.toggle("dark", dark);
  };
  paint();
  system.addEventListener("change", paint);

  // An action on a page leads back to the same page: keep the visitor where they were.
  const place = JSON.parse(sessionStorage.getItem(PLACE) ?? "null");
  sessionStorage.removeItem(PLACE);
  const stays = place !== null && place.path === location.pathname;
  root.toggleAttribute("data-still", stays);
  const keepPlace = () =>
    sessionStorage.setItem(PLACE, JSON.stringify({ path: location.pathname, top: scrollY }));

  const fade = (box) => setTimeout(() => box?.remove(), 4000);
  const toast = (message) => {
    document.querySelector(".hub-toast")?.remove();
    const box = document.createElement("div");
    box.className = "hub-toast";
    box.setAttribute("role", "status");
    document.body.append(box);
    box.textContent = message;
    fade(box);
  };

  const showTab = (tab) => {
    for (const other of tab.parentElement.children) {
      const open = other === tab;
      other.setAttribute("aria-selected", open);
      other.tabIndex = open ? 0 : -1;
      const panel = document.getElementById(other.hash.slice(1));
      panel.hidden = !open;
      panel.parentElement.dataset.ready = "";
    }
  };
  const openTab = (tab) => {
    showTab(tab);
    history.replaceState(null, "", tab.hash === "#source" ? location.pathname + location.search : tab.hash);
  };

  const actions = {
    theme() {
      localStorage.setItem("theme", root.classList.contains("dark") ? "light" : "dark");
      paint();
    },
    copy(button) {
      const target = button.dataset.copyFrom;
      const text = target ? document.getElementById(target).textContent : button.dataset.copy;
      navigator.clipboard.writeText(text).then(
        () => toast(button.dataset.done),
        () => toast("Your browser did not allow copying"),
      );
    },
    ask: (button) => button.nextElementSibling.showModal(),
  };

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (button) actions[button.dataset.action](button);
    const tab = event.target.closest("[role=tab]");
    if (tab && !(event.metaKey || event.ctrlKey || event.shiftKey)) {
      event.preventDefault();
      openTab(tab);
    }
    const menu = document.querySelector(".hub-menu[open]");
    if (menu && !menu.contains(event.target)) menu.open = false;
  });

  document.addEventListener("keydown", (event) => {
    const menu = document.querySelector(".hub-menu[open]");
    const tab = event.target.closest?.("[role=tab]");
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (menu && event.key === "Escape") {
      menu.open = false;
      menu.querySelector("summary").focus();
    } else if (step && (menu?.contains(event.target) || tab)) {
      const list = [...(tab ? tab.parentElement.children : menu.querySelectorAll("[role=menuitem]"))];
      const next = list.at((list.indexOf(event.target) + step) % list.length);
      event.preventDefault();
      next.focus();
      if (tab) openTab(next);
    }
  });

  document.addEventListener("change", (event) => {
    if (event.target.matches("[data-submits]")) event.target.form.requestSubmit();
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (form.method === "post") {
      // Pressing twice must not do things twice. The pressed button still has to be sent along.
      if (form.dataset.sent !== undefined) return event.preventDefault();
      form.dataset.sent = "";
      form.setAttribute("aria-busy", "true");
      const busy = event.submitter?.dataset.busy;
      if (busy) event.submitter.textContent = busy;
      keepPlace();
    }
  });

  // An address holds only the filters that say something.
  document.addEventListener("formdata", (event) => {
    const form = event.target;
    if (form.method !== "get") return;
    for (const [name, value] of [...event.formData]) {
      const word = value.trim();
      if (word && word !== form.elements.namedItem(name).dataset?.idle) event.formData.set(name, word);
      else event.formData.delete(name);
    }
  });

  // The back button may show a page just as it was left.
  addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    paint();
    for (const form of document.forms) {
      delete form.dataset.sent;
      form.removeAttribute("aria-busy");
      if (form.method === "get") form.reset();
    }
  });

  // The token of a mailed link is behind the "#", which no request, log or referrer contains.
  const openLink = async (main) => {
    const body = new URLSearchParams({ token: location.hash.slice(1), step: "check" });
    const answer = await fetch(location.pathname, { method: "POST", body });
    const page = new DOMParser().parseFromString(await answer.text(), "text/html");
    main.replaceChildren(...page.getElementById(main.id).childNodes);
  };

  document.addEventListener("DOMContentLoaded", () => {
    fade(document.querySelector(".hub-toast"));
    const tabs = [...document.querySelectorAll("[role=tab]")];
    if (tabs.length) showTab(tabs.find((tab) => tab.hash === location.hash) ?? tabs[0]);
    if (stays) scrollTo({ top: place.top, behavior: "instant" });
    if (document.querySelector("[data-opens-link]")) openLink(document.getElementById("main-content"));
  });
})();
