// Assist Learner sidebar panel. Plain JavaScript, served and loaded by the integration.

const API = "assist_learner/panel";

const STYLES = `
  :host {
    display: block; min-height: 100%; box-sizing: border-box;
    color: var(--primary-text-color); background: var(--primary-background-color);
    font-family: var(--ha-font-family-body, var(--paper-font-body1_-_font-family, system-ui, sans-serif));
    font-size: 14px; line-height: 1.45;
    --surface: var(--ha-card-background, var(--card-background-color, #fff));
    --line: var(--divider-color, #e0e0e0);
    --muted: var(--secondary-text-color);
    --local: #2a78d6; --ai: #eb6834;
  }
  :host([dark]) { --local: #3987e5; --ai: #d95926; }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  h1, h2, h3, p, ul, dl, dd { margin: 0; padding: 0; }
  ul { list-style: none; }
  button, input, select { font: inherit; color: inherit; }
  :focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }

  header {
    position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 4px;
    height: var(--header-height, 56px); padding: 0 12px;
    color: var(--app-header-text-color, var(--text-primary-color));
    background: var(--app-header-background-color, var(--primary-color));
    border-bottom: var(--app-header-border-bottom, none);
  }
  h1 { font-size: 20px; font-weight: 400; margin-inline-start: 12px; }
  nav { position: sticky; top: var(--header-height, 56px); z-index: 2; background: var(--surface); border-bottom: 1px solid var(--line); }
  nav div { display: flex; gap: 4px; max-width: 960px; margin: 0 auto; padding: 0 8px; overflow-x: auto; scrollbar-width: none; }
  nav button {
    flex: none; min-height: 48px; padding: 0 16px; border: 0; background: none; cursor: pointer;
    font-weight: 500; color: var(--muted); border-bottom: 2px solid transparent;
  }
  nav button:hover { color: var(--primary-text-color); }
  nav button[aria-selected="true"] { color: var(--primary-text-color); border-bottom-color: var(--primary-color); }
  nav button:focus-visible { outline-offset: -4px; }
  nav .count { color: var(--muted); font-weight: 400; margin-inline-start: 6px; font-variant-numeric: tabular-nums; }
  main { max-width: 960px; margin: 0 auto; padding: 16px 12px 88px; display: grid; gap: 16px; }
  main > div { display: grid; gap: 16px; min-width: 0; }

  section {
    background: var(--surface); border: 1px solid var(--line);
    border-radius: var(--ha-card-border-radius, 12px); overflow: clip;
  }
  .head { padding: 16px 16px 12px; display: grid; gap: 4px; }
  h2 { font-size: 17px; font-weight: 500; line-height: 1.3; text-wrap: balance; }
  .muted { color: var(--muted); }
  .pad { padding: 0 16px 16px; }
  .small { font-size: 13px; }

  input[type="text"], input[type="search"], select {
    width: 100%; min-height: 40px; padding: 8px 12px; font-size: 16px;
    background: var(--input-fill-color, var(--secondary-background-color));
    border: 1px solid var(--input-outlined-idle-border-color, var(--muted)); border-radius: 8px;
  }
  label.field { display: grid; gap: 4px; font-size: 13px; color: var(--muted); }
  label.field > * { color: var(--primary-text-color); }

  .btn {
    min-height: 36px; padding: 6px 14px; border-radius: 18px; cursor: pointer; font-weight: 500;
    border: 1px solid var(--line); background: transparent; transition: background-color 150ms;
  }
  .btn:hover { background: var(--secondary-background-color); }
  .btn.primary {
    color: var(--text-primary-color, #fff); background: var(--primary-color); border-color: transparent;
  }
  .btn.primary:hover { filter: brightness(0.93); }
  .btn.danger { color: var(--error-color); border-color: currentColor; }
  .btn.quiet { border-color: transparent; padding-inline: 10px; }
  .btn:disabled { opacity: 0.55; cursor: progress; }
  .actions > .quiet:first-child, .pad > .quiet { margin-inline-start: -10px; }
  .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }

  .tools { display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; gap: 8px; }
  .tools select { width: auto; max-width: 100%; }
  @media (max-width: 640px) {
    .tools { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .tools input { grid-column: 1 / -1; }
    .tools .btn { grid-column: 1 / -1; }
  }
  .group > button {
    display: flex; align-items: center; gap: 8px; width: 100%; min-height: 44px; padding: 8px 16px;
    border: 0; background: none; cursor: pointer; font-weight: 500; text-align: start;
  }
  .group > button:hover { background: var(--secondary-background-color); }
  .group > button ha-icon { --mdc-icon-size: 20px; color: var(--muted); transition: rotate 150ms; }
  .group > button[aria-expanded="false"] ha-icon { rotate: -90deg; }
  .group + .group { border-top: 1px solid var(--line); }
  .row { border-top: 1px solid var(--line); }
  .line { display: flex; align-items: center; gap: 12px; padding: 0 16px; min-height: 52px; }
  .line input[type="checkbox"].pick { width: 20px; height: 20px; margin: 0; accent-color: var(--primary-color); }
  .open {
    flex: 1; min-width: 0; display: grid; gap: 1px; padding: 8px 0; border: 0; background: none;
    text-align: start; cursor: pointer;
  }
  .phrase { font-size: 15px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .row.expanded .phrase { white-space: normal; overflow-wrap: anywhere; }
  .off .phrase { color: var(--muted); }
  .meta { font-size: 13px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .meta.bad { color: var(--error-color); }
  .detail { padding: 4px 16px 16px; display: grid; gap: 12px; }
  .facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 16px; }
  .facts dt { color: var(--muted); }
  .facts dd { overflow-wrap: anywhere; }
  .more { padding: 8px 16px; border-top: 1px solid var(--line); }
  .bulk {
    position: fixed; inset: auto 0 0 0; z-index: 3; background: var(--surface); border-top: 1px solid var(--line);
    padding: 12px max(12px, env(safe-area-inset-left)) calc(12px + env(safe-area-inset-bottom));
  }
  .bulk > div { max-width: 936px; margin: 0 auto; display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .bulk p { flex: 1; min-width: 120px; }
  code {
    font-family: var(--ha-font-family-code, ui-monospace, Menlo, monospace); font-size: 12.5px;
    overflow-wrap: anywhere;
  }
  .toggle { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; min-height: 28px; }
  .toggle input {
    appearance: none; position: relative; width: 36px; height: 20px; margin: 0; cursor: pointer;
    border-radius: 10px; background: var(--muted); transition: background-color 150ms;
  }
  .toggle input::after {
    content: ""; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px;
    border-radius: 50%; background: #fff; transition: translate 150ms;
  }
  .toggle input:checked { background: var(--primary-color); }
  .toggle input:checked::after { translate: 16px 0; }
  .toggle input:disabled { opacity: 0.55; }
  .toggle span { min-width: 22px; font-size: 13px; color: var(--muted); }

  .note { display: flex; gap: 8px; align-items: flex-start; }
  .note ha-icon { --mdc-icon-size: 18px; flex: none; }
  .note.bad ha-icon { color: var(--error-color); }
  .note.warn ha-icon { color: var(--warning-color); }
  .note.good ha-icon { color: var(--success-color); }
  .stack { display: grid; gap: 12px; }

  .bars { display: flex; align-items: flex-end; gap: 2px; height: 72px; border-bottom: 1px solid var(--line); }
  .day { flex: 1; min-width: 0; height: 100%; display: flex; flex-direction: column; justify-content: flex-end; gap: 2px; }
  .day:hover { background: var(--secondary-background-color); }
  .day i { display: block; max-width: 24px; width: 100%; margin: 0 auto; }
  .day i:first-of-type { border-radius: 4px 4px 0 0; }
  .day .is-ai { background: var(--ai); }
  .day .is-local { background: var(--local); }
  .axis { display: flex; justify-content: space-between; }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 16px; }
  .legend span::before {
    content: ""; display: inline-block; width: 10px; height: 10px; margin-inline-end: 6px;
    border-radius: 2px; background: var(--swatch);
  }
  .plain li { display: flex; justify-content: space-between; gap: 12px; padding: 6px 0; }
  .plain li > :first-child { min-width: 0; overflow-wrap: anywhere; }
  .plain li > :last-child { flex: none; color: var(--muted); font-variant-numeric: tabular-nums; }
  .parts { display: grid; gap: 20px; margin: 0; padding-inline-start: 24px; }
  .parts li > .stack { margin-top: 8px; }
  h3 { font-size: 14px; font-weight: 500; }
  .recent { border-top: 1px solid var(--line); }
  .recent li { padding: 10px 16px; border-bottom: 1px solid var(--line); }
  .recent li:last-child { border-bottom: 0; }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
  @media (forced-colors: active) {
    .toggle input { border: 1px solid; }
    .day i, .legend span::before { forced-color-adjust: none; }
  }
`;

const HANDLED = {
  rule: "Saved command",
  local: "Built-in command",
  clarified: "After a question",
  ai: "AI",
  offline: "AI not reachable",
  approval: "Phone approval",
};
const LOCAL = ["rule", "local", "clarified"];
const AI = ["ai", "offline"];

/** Create an element. Text is always set as text, never as HTML. */
const h = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value" || key === "checked" || key === "disabled") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
};
const note = (kind, icon, ...text) =>
  h("p", { class: `note ${kind}` }, h("ha-icon", { icon, "aria-hidden": "true" }), h("span", {}, ...text));
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const sum = (day, keys) => keys.reduce((total, key) => total + (day[key] ?? 0), 0);

const KINDS = {
  light: "Lights", media_player: "Speakers and TVs", climate: "Heating and cooling", cover: "Covers",
  fan: "Fans", switch: "Switches", script: "Scripts", scene: "Scenes", vacuum: "Vacuums",
  routine: "Several steps", other: "Everything else",
};
const STATUS = {
  all: "All", on: "On", off: "Off", problem: "Needs attention", unused: "Not used in 90 days",
};
const SORTS = { recent: "Newest first", used: "Most used", name: "A to Z" };
const TABS = ["commands", "names", "activity", "try"];
const PAGE = 50;
const DAY = 86400000;
const VIEW_KEY = "assist-learner-panel";

const statusMatches = {
  all: () => true,
  on: (rule) => rule.enabled,
  off: (rule) => !rule.enabled,
  problem: (rule) => rule.enabled && Boolean(rule.problem),
  unused: (rule) => Date.now() - Date.parse(rule.last_used ?? rule.created) > 90 * DAY,
};
const sorters = {
  recent: (a, b) => b.created.localeCompare(a.created),
  used: (a, b) => b.uses - a.uses || a.readable.localeCompare(b.readable),
  name: (a, b) => a.readable.localeCompare(b.readable),
};

class AssistLearnerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._rules = new Map();
    // Row id -> { mode: "edit" | "delete" | null, text, error, busy }
    this._open = new Map();
    this._picked = null; // A Set while selecting.
    this._shown = new Map(); // Group -> how many rows are drawn.
    this._view = { tab: "commands", status: "all", sort: "recent", closed: [], query: "", activity: "all" };
    try {
      Object.assign(this._view, JSON.parse(localStorage.getItem(VIEW_KEY)), { query: "" });
    } catch {
      // Defaults are fine.
    }
    // Another version may have saved something this one doesn't know.
    const view = this._view;
    if (!TABS.includes(view.tab)) view.tab = "commands";
    if (!(view.status in STATUS)) view.status = "all";
    if (!(view.sort in SORTS)) view.sort = "recent";
    if (!Array.isArray(view.closed)) view.closed = [];
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this.toggleAttribute("dark", Boolean(hass.themes?.darkMode));
    if (this._menu) this._menu.hass = hass;
    if (first && this.isConnected) this._start();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  connectedCallback() {
    if (this._hass) this._start();
  }

  disconnectedCallback() {
    this._stop?.then((unsubscribe) => unsubscribe?.()).catch(() => {});
    this._stop = null;
  }

  _start() {
    if (!this._menu) this._build();
    if (this._stop) return;
    // A new subscription starts with everything again.
    this._rules.clear();
    this._data = null;
    this._stop = this._hass.connection
      .subscribeMessage((update) => this._update(update), { type: `${API}/subscribe` })
      .catch((error) => {
        this._stop = null;
        this._body.replaceChildren(
          h("section", {}, h("div", { class: "pad stack", style: "padding-top:16px" },
            note("bad", "mdi:alert-circle", `Couldn't load your commands: ${error.message ?? error.code}`),
            h("div", {}, h("button", { class: "btn", onclick: () => this._start() }, "Try again")))),
        );
      });
  }

  _build() {
    this._menu = h("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this._tabs = h("div", { role: "tablist", "aria-label": "Learned commands" });
    this._body = h("div", { role: "tabpanel", id: "view" });
    this._bulk = h("div", { class: "bulk", hidden: true, role: "region", "aria-label": "Selected commands" });
    this._body.append(h("p", { class: "muted" }, "Loading…"));
    this.shadowRoot.replaceChildren(
      h("style", {}, STYLES),
      h("header", {}, this._menu, h("h1", {}, "Learned commands")),
      h("nav", {}, this._tabs),
      h("main", {}, this._body),
      this._bulk,
    );
  }

  _update(update) {
    const { rules, ...rest } = update;
    this._data = { ...this._data, ...rest };
    const sent = new Set(rules?.set.map((rule) => rule.id));
    const gone = rules?.all ? [...this._rules.keys()].filter((id) => !sent.has(id)) : rules?.gone ?? [];
    for (const id of gone) {
      this._rules.delete(id);
      this._open.delete(id);
      this._picked?.delete(id);
    }
    for (const rule of rules?.set ?? []) {
      const open = this._open.get(rule.id);
      // An error about an old version doesn't apply to the new one.
      if (open?.error && !open.mode) open.error = null;
      // Someone else changed the pattern that is being edited here. Keeping the old
      // revision makes saving fail instead of undoing their change.
      const old = this._rules.get(rule.id);
      if (open?.mode === "edit" && old && old.sentence !== rule.sentence) open.rev ??= old.rev;
      this._rules.set(rule.id, rule);
    }
    this._draw();
  }

  _set(change) {
    // What is selected must stay visible.
    if (this._picked && !("closed" in change)) this._picked.clear();
    Object.assign(this._view, change);
    if (!("closed" in change)) this._shown.clear();
    const { query, ...saved } = this._view;
    try {
      localStorage.setItem(VIEW_KEY, JSON.stringify(saved));
    } catch {
      // Private browsing. The view just isn't remembered.
    }
    this._draw();
    if ("tab" in change) {
      this.scrollIntoView({ block: "start" });
      this.shadowRoot.getElementById(`tab-${change.tab}`)?.scrollIntoView({ block: "nearest", inline: "center" });
    }
  }

  /** Redraw, and put focus and caret back where they were. */
  _draw(focus) {
    const active = this.shadowRoot.activeElement;
    const key = focus ?? active?.dataset?.key;
    const caret = !focus && active?.matches?.("input:not([type=checkbox])") ? active.selectionStart : null;

    this._drawTabs();
    if (!this._data?.loaded) {
      this._body.replaceChildren(h("section", {}, h("p", { class: "pad", style: "padding-top:16px" },
        "Assist Learner isn't running. Check it in Settings, under Devices & services.")));
      return;
    }
    const { tab } = this._view;
    this._body.setAttribute("aria-labelledby", `tab-${tab}`);
    this._body.replaceChildren(...{
      commands: () => this._commandsView(),
      names: () => this._namesView(),
      activity: () => this._activityView(),
      try: () => this._tryView(),
    }[tab]().filter(Boolean));
    this._drawBulk();

    if (!key) return;
    const find = (name) => this.shadowRoot.querySelector(`[data-key="${CSS.escape(name)}"]`);
    // After a delete the row is gone, so go somewhere useful.
    const target = find(key) ?? (focus ? find("search") : null);
    if (!target || target === this.shadowRoot.activeElement) return;
    target.focus({ preventScroll: !focus });
    if (caret !== null) target.setSelectionRange?.(caret, caret);
  }

  _drawTabs() {
    const tabs = [
      ["commands", "Commands", this._rules.size],
      ["names", "Other names", this._data?.aliases?.length ?? 0],
      ["activity", "Activity"],
      ["try", "Try a sentence"],
    ];
    const move = (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const index = tabs.findIndex(([id]) => id === this._view.tab);
      const next = tabs[(index + step + tabs.length) % tabs.length][0];
      this._set({ tab: next });
      this.shadowRoot.getElementById(`tab-${next}`).focus();
    };
    this._tabs.replaceChildren(...tabs.map(([id, label, count]) =>
      h("button", {
        role: "tab", id: `tab-${id}`, "data-key": `tab-${id}`, "aria-controls": "view",
        "aria-selected": String(id === this._view.tab), tabindex: id === this._view.tab ? "0" : "-1",
        onclick: () => { this._picked = null; this._set({ tab: id }); }, onkeydown: move,
      }, label, count !== undefined && h("span", { class: "count" }, count))));
  }

  // -- commands --------------------------------------------------------------

  _commandsView() {
    const { ai, approvals } = this._data;
    const { query, status, sort, closed } = this._view;
    const words = query.toLowerCase();
    const found = [...this._rules.values()]
      .filter((rule) => statusMatches[status](rule))
      .filter((rule) => [rule.readable, rule.sentence, rule.heard, rule.action].join(" ").toLowerCase().includes(words))
      .sort(sorters[sort]);

    this._found = found.map((rule) => rule.id);
    if (this._picked) {
      // A live change can move a command out of view. It must not stay selected.
      const visible = new Set(this._found);
      for (const id of this._picked) if (!visible.has(id)) this._picked.delete(id);
    }
    const groups = new Map(Object.keys(KINDS).map((kind) => [kind, []]));
    for (const rule of found) (groups.get(rule.kind) ?? groups.get("other")).push(rule);
    const problems = [...this._rules.values()].filter(statusMatches.problem).length;

    return [
      !ai.available && note("warn", "mdi:cloud-off-outline",
        ai.name ? `${ai.name} isn't reachable. Saved and built-in commands still work.`
          : "No AI agent is set up, so only saved and built-in commands work."),
      !approvals && note("warn", "mdi:cellphone-off",
        "No phone can approve sensitive actions, so Assist won't control locks, gates or alarms. Choose one in the Assist Learner options."),
      problems > 0 && status !== "problem" && h("div", { class: "actions" },
        note("warn", "mdi:alert", `${plural(problems, "command")} can't be used right now.`),
        h("button", { class: "btn", onclick: () => this._set({ status: "problem", query: "" }) }, "Show")),
      this._rules.size > 0 && h("div", { class: "tools" },
        h("input", {
          type: "search", value: query, "data-key": "search", "aria-label": "Search commands",
          placeholder: "Search commands", oninput: (event) => this._set({ query: event.target.value }),
        }),
        this._select("status", "Show", STATUS),
        this._select("sort", "Sort", SORTS),
        h("button", {
          class: "btn", "data-key": "select", "aria-pressed": String(Boolean(this._picked)),
          onclick: () => {
            this._picked = this._picked ? null : new Set();
            this._bulkDelete = false;
            this._bulkError = null;
            this._draw();
          },
        }, this._picked ? "Done" : "Select")),
      h("section", { "aria-label": "Commands" }, this._rules.size === 0
        ? h("p", { class: "pad muted", style: "padding-top:16px" },
          "Nothing saved yet. Ask Assist for something it needs AI for, such as “make the bedside lamp warmer”, and say yes when it asks to remember it.")
        : found.length === 0
          ? h("p", { class: "pad muted", style: "padding-top:16px" }, "No commands match. Try another word or show all.")
          : [...groups].filter(([, rules]) => rules.length).map(([kind, rules]) => {
            // A search result is never hidden in a closed group.
            const open = Boolean(query) || !closed.includes(kind);
            const shown = this._shown.get(kind) ?? PAGE;
            return h("div", { class: "group" },
              h("button", {
                "aria-expanded": String(open), "data-key": `group-${kind}`,
                onclick: () => this._set({ closed: open ? [...closed, kind] : closed.filter((k) => k !== kind) }),
              }, h("ha-icon", { icon: "mdi:chevron-down", "aria-hidden": "true" }), KINDS[kind],
              h("span", { class: "muted" }, rules.length)),
              open && h("ul", {}, rules.slice(0, shown).map((rule) => this._rule(rule))),
              open && rules.length > shown && h("div", { class: "more" },
                h("button", {
                  class: "btn quiet", "data-key": `more-${kind}`,
                  onclick: () => { this._shown.set(kind, shown + PAGE); this._draw(); },
                }, `Show ${Math.min(PAGE, rules.length - shown)} more of ${rules.length}`)));
          })),
    ];
  }

  _select(key, label, options) {
    return h("select", {
      "aria-label": label, "data-key": key, onchange: (event) => this._set({ [key]: event.target.value }),
    }, Object.entries(options).map(([value, text]) =>
      h("option", { value, selected: value === this._view[key] }, text)));
  }

  _rule(rule) {
    const uses = rule.uses ? `Used ${plural(rule.uses, "time")}, last ${this._ago(rule.last_used)}` : "Not used yet";
    const bad = rule.enabled && rule.problem;
    return this._row(rule, {
      name: rule.readable,
      meta: bad ? "Can't be used right now" : uses,
      bad,
      facts: [
        ["Does", rule.action],
        ["Pattern", h("code", {}, rule.sentence)],
        ["First said", rule.heard],
        ["Saved", new Date(rule.created).toLocaleDateString(this._hass.language, { dateStyle: "medium" })],
        ["Use", uses],
        bad && ["Problem", rule.problem],
      ],
      text: rule.sentence,
      label: "Pattern",
      hint: "[word] is optional, (one|other) is a choice, and parts in braces stay as they are.",
      gone: "Delete this command? Assist will need AI for it again.",
      update: (change) => ({ type: `${API}/rule/update`, rule_id: rule.id, rev: rule.rev, ...change }),
      edit: (text) => ({ sentence: text, rev: this._open.get(rule.id)?.rev ?? rule.rev }),
      remove: { type: `${API}/rule/delete`, rule_id: rule.id },
    });
  }

  _drawBulk() {
    const picked = this._picked;
    this._bulk.hidden = !picked || this._view.tab !== "commands";
    if (this._bulk.hidden) return;
    const count = picked.size;
    const run = async (change) => {
      this._bulkBusy = true;
      this._bulkError = null;
      this._draw();
      try {
        await this._hass.callWS({ type: `${API}/rule/bulk`, rule_ids: [...picked], change });
        this._picked = null;
      } catch (error) {
        this._bulkError = error.message ?? String(error);
      }
      this._bulkBusy = this._bulkDelete = false;
      this._draw(this._picked ? undefined : "select");
    };
    const button = (label, key, onclick, kind = "") =>
      h("button", { class: `btn ${kind}`, "data-key": key, disabled: !count || this._bulkBusy, onclick }, label);
    this._bulk.replaceChildren(h("div", {},
      h("p", { role: "status" }, this._bulkError ?? (this._bulkDelete
        ? `Delete ${plural(count, "command")}? Assist will need AI for them again.`
        : count ? `${plural(count, "command")} selected` : "Select commands to change")),
      this._bulkDelete
        ? [button("Delete", "bulk-yes", () => run("delete"), "danger"),
          h("button", { class: "btn", "data-key": "bulk-no", onclick: () => { this._bulkDelete = false; this._draw("bulk-delete"); } }, "Keep")]
        : [h("button", {
          class: "btn", "data-key": "bulk-all", disabled: this._bulkBusy || !this._found.length,
          onclick: () => {
            this._picked = new Set(count === this._found.length ? [] : this._found);
            this._bulkError = null;
            this._draw();
          },
        }, count === this._found.length && count ? "Select none" : `Select all ${this._found.length}`),
          button("Turn on", "bulk-on", () => run("enable")),
          button("Turn off", "bulk-off", () => run("disable")),
          button("Delete", "bulk-delete", () => { this._bulkDelete = true; this._bulkError = null; this._draw("bulk-no"); })]));
  }

  // -- names -----------------------------------------------------------------

  _namesView() {
    const words = this._view.query.toLowerCase();
    const { aliases } = this._data;
    const found = aliases.filter((a) => `${a.alias} ${a.name} ${a.entity_id}`.toLowerCase().includes(words));
    const shown = this._shown.get("names") ?? PAGE;
    return [
      h("p", { class: "muted" }, "Second names you approved. They are normal Home Assistant aliases."),
      aliases.length > 0 && h("input", {
        type: "search", value: this._view.query, "data-key": "search", "aria-label": "Search names",
        placeholder: "Search names", oninput: (event) => this._set({ query: event.target.value }),
      }),
      h("section", { "aria-label": "Other names" },
        found.length
          ? h("ul", { class: "group" }, found.slice(0, shown).map((alias) => this._row(alias, {
            name: alias.alias,
            meta: alias.name,
            facts: [["Name for", alias.name], ["Entity", h("code", {}, alias.entity_id)]],
            text: alias.alias,
            label: "Name",
            gone: `Delete this name? ${alias.name} keeps its other names.`,
            update: (change) => ({ type: `${API}/alias/update`, alias_id: alias.id, ...change }),
            edit: (text) => ({ alias: text }),
            remove: { type: `${API}/alias/delete`, alias_id: alias.id },
          })))
          : h("p", { class: "pad muted", style: "padding-top:16px" }, aliases.length ? "No names match."
            : "No other names yet. When you correct a name, Assist offers to save it."),
        found.length > shown && h("div", { class: "more" }, h("button", {
          class: "btn quiet", "data-key": "more-names",
          onclick: () => { this._shown.set("names", shown + PAGE); this._draw(); },
        }, `Show ${Math.min(PAGE, found.length - shown)} more of ${found.length}`))),
    ];
  }

  // -- one row ---------------------------------------------------------------

  _row(item, view) {
    const { id } = item;
    const open = this._open.get(id);
    const picking = this._picked && this._view.tab === "commands";
    const change = (state, focus) => {
      if (state) this._open.set(id, { ...this._open.get(id), ...state });
      else this._open.delete(id);
      this._draw(focus);
    };
    const send = async (message, keep) => {
      change({ error: null, busy: true });
      try {
        await this._hass.callWS(message);
        // Turning a row on or off leaves an open editor alone.
        if (keep) change(open ? { busy: false } : null, `use-${id}`);
        else change(null, `open-${id}`);
      } catch (error) {
        change({ busy: false, error: error.message ?? String(error) });
      }
    };
    const pick = () => {
      if (!this._picked.delete(id)) this._picked.add(id);
      this._bulkDelete = false;
      this._bulkError = null;
      this._draw();
    };
    return h("li", { class: `row ${item.enabled ? "" : "off"} ${open ? "expanded" : ""}` },
      h("div", { class: "line" },
        picking && h("input", {
          type: "checkbox", class: "pick", checked: this._picked.has(id), "data-key": `pick-${id}`,
          "aria-label": `Select ${view.name}`, onchange: pick,
        }),
        h("button", {
          class: "open", "data-key": `open-${id}`, "aria-expanded": picking ? null : String(Boolean(open)),
          onclick: () => (picking ? pick() : change(open ? null : {})),
        },
          h("span", { class: "phrase" }, view.name),
          h("span", { class: `meta ${view.bad ? "bad" : ""}` }, view.meta)),
        !picking && h("label", { class: "toggle" },
          h("input", {
            type: "checkbox", role: "switch", checked: item.enabled, disabled: open?.busy,
            "data-key": `use-${id}`, "aria-label": `Use ${view.name}`,
            onchange: (event) => send(view.update({ enabled: event.target.checked }), true),
          }),
          h("span", { "aria-hidden": "true" }, item.enabled ? "On" : "Off"))),
      open && !picking && h("div", { class: "detail" },
        open.error && h("div", { role: "alert" }, note("bad", "mdi:alert-circle", open.error)),
        open.mode === "edit"
          ? h("form", {
            class: "stack",
            onsubmit: (event) => { event.preventDefault(); send(view.update(view.edit(open.text))); },
            onkeydown: (event) => { if (event.key === "Escape") change({ mode: null, error: null }, `edit-${id}`); },
          },
            h("label", { class: "field" }, view.label, h("input", {
              type: "text", value: open.text, required: true, maxlength: 250, "data-key": `text-${id}`,
              autocomplete: "off", spellcheck: "false", oninput: (event) => { open.text = event.target.value; },
            })),
            view.hint && h("p", { class: "small muted" }, view.hint),
            h("div", { class: "actions" },
              h("button", { class: "btn primary", type: "submit", disabled: open.busy }, open.busy ? "Checking…" : "Save"),
              h("button", { class: "btn", type: "button", onclick: () => change({ mode: null, error: null }, `edit-${id}`) }, "Cancel")))
          : [
            h("dl", { class: "facts" }, view.facts.filter(Boolean).flatMap(([term, value]) => [h("dt", {}, term), h("dd", {}, value)])),
            open.mode === "delete"
              ? h("div", { class: "stack" }, h("p", {}, view.gone), h("div", { class: "actions" },
                h("button", { class: "btn danger", disabled: open.busy, onclick: () => send(view.remove) }, "Delete"),
                h("button", { class: "btn", "data-key": `keep-${id}`, onclick: () => change({ mode: null }, `delete-${id}`) }, "Keep")))
              : h("div", { class: "actions" },
                h("button", { class: "btn", "data-key": `edit-${id}`, onclick: () => change({ mode: "edit", text: view.text, rev: undefined }, `text-${id}`) }, "Edit"),
                h("button", { class: "btn", "data-key": `delete-${id}`, onclick: () => change({ mode: "delete" }, `keep-${id}`) }, "Delete")),
          ]),
    );
  }

  // -- activity --------------------------------------------------------------

  _activityView() {
    const { history } = this._data;
    const filters = {
      all: ["Everything", () => true],
      ai: ["Used AI", (item) => AI.includes(item.source)],
      local: ["Without AI", (item) => LOCAL.includes(item.source)],
      failed: ["Didn't work", (item) => item.ok === false],
    };
    const items = history.filter(filters[this._view.activity]?.[1] ?? filters.all[1]);
    const shown = this._shown.get("activity") ?? PAGE;
    return [
      h("section", { "aria-labelledby": "usage" },
        h("div", { class: "head" }, h("h2", { id: "usage" }, "Last 30 days")),
        h("div", { class: "pad stack" }, this._stats())),
      h("section", { "aria-labelledby": "recent" },
        h("div", { class: "head" }, h("h2", { id: "recent" }, "Recent requests"),
          h("p", { class: "muted" }, "The last 300 requests, kept only in your Home Assistant.")),
        history.length > 0 && h("div", { class: "pad actions" },
          h("label", { class: "field" }, "Show", this._select("activity", "Show",
            Object.fromEntries(Object.entries(filters).map(([key, [label]]) => [key, label]))))),
        items.length
          ? h("ul", { class: "recent" }, items.slice(0, shown).map((item) => h("li", {},
            h("p", { style: "overflow-wrap:anywhere" }, item.text),
            h("p", { class: "small muted" }, [
              HANDLED[item.source] ?? item.source,
              item.ok === false && (item.source === "approval" ? item.note : item.note === "approval" ? "held for approval" : "didn't work"),
              item.ms !== undefined && `${(item.ms / 1000).toFixed(1)} s`,
              this._ago(item.at),
            ].filter(Boolean).join(" · ")))))
          : h("p", { class: "pad muted" }, history.length ? "Nothing here." : "No requests yet."),
        items.length > shown && h("div", { class: "more" }, h("button", {
          class: "btn quiet", "data-key": "more-activity",
          onclick: () => { this._shown.set("activity", shown + PAGE); this._draw(); },
        }, `Show ${Math.min(PAGE, items.length - shown)} more of ${items.length}`)),
        history.length > 0 && h("div", { class: "more stack" },
          this._clearError && h("div", { role: "alert" }, note("bad", "mdi:alert-circle", this._clearError)),
          this._clearing
            ? h("div", { class: "actions" }, h("p", {}, "Clear all requests and counts? Saved commands stay."),
              h("button", { class: "btn danger", onclick: () => this._clear() }, "Clear"),
              h("button", { class: "btn", "data-key": "clear-no", onclick: () => { this._clearing = false; this._draw("clear"); } }, "Keep"))
            : h("div", {}, h("button", {
              class: "btn", "data-key": "clear", onclick: () => { this._clearing = true; this._draw("clear-no"); },
            }, "Clear history and counts")))),
    ];
  }

  _stats() {
    const { daily, repeated } = this._data;
    const days = [...Array(30)].map((_, index) => {
      const date = new Date();
      date.setDate(date.getDate() - 29 + index);
      const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
      const day = daily[key] ?? {};
      return { date, local: sum(day, LOCAL), ai: sum(day, AI) };
    });
    const local = days.reduce((total, day) => total + day.local, 0);
    const ai = days.reduce((total, day) => total + day.ai, 0);
    if (!local && !ai) {
      return h("p", { class: "muted" }, "Nothing yet. Requests to Local-first Assist are counted here.");
    }
    const top = Math.max(...days.map((day) => day.local + day.ai));
    const label = (date) => date.toLocaleDateString(this._hass.language, { day: "numeric", month: "short" });
    return [
      h("p", {}, h("strong", {}, `${local} of ${local + ai}`), " requests worked without AI."),
      h("div", {},
        h("div", { class: "bars", role: "img", "aria-label": `Requests per day. ${local} without AI and ${ai} with AI in 30 days, at most ${top} in a day.` },
          days.map((day) => h("div", { class: "day", title: `${label(day.date)}: ${day.local} without AI, ${day.ai} with AI` },
            day.ai > 0 && h("i", { class: "is-ai", style: `height:${(day.ai / top) * 92}%` }),
            day.local > 0 && h("i", { class: "is-local", style: `height:${(day.local / top) * 92}%` })))),
        h("div", { class: "axis small muted" }, h("span", {}, label(days[0].date)), h("span", {}, "Today"))),
      h("div", { class: "legend small" },
        h("span", { style: "--swatch:var(--local)" }, `Without AI: ${local}`),
        h("span", { style: "--swatch:var(--ai)" }, `With AI: ${ai}`)),
      repeated.length > 0 && h("div", {},
        h("h3", {}, "Asked of the AI more than once"),
        h("ul", { class: "plain" }, repeated.map((item) =>
          h("li", {}, h("span", {}, `“${item.text}”`), h("span", {}, plural(item.count, "time")))))),
    ];
  }

  async _clear() {
    this._clearing = false;
    try {
      await this._hass.callWS({ type: `${API}/history/clear` });
      this._clearError = null;
    } catch (error) {
      this._clearError = `The history is still there: ${error.message ?? error}`;
    }
    this._draw("clear");
  }

  // -- trying a sentence -----------------------------------------------------

  _tryView() {
    const state = (this._trial ??= { text: "", room: "", result: null });
    return [h("section", { "aria-labelledby": "try" },
      h("div", { class: "head" }, h("h2", { id: "try" }, "Try a sentence"),
        h("p", { class: "muted" }, "Shows what Assist would do. Nothing is switched.")),
      h("form", { class: "pad stack", onsubmit: (event) => { event.preventDefault(); this._test(); } },
        h("label", { class: "field" }, "Sentence", h("input", {
          type: "text", maxlength: 250, autocomplete: "off", enterkeyhint: "go", required: true,
          value: state.text, "data-key": "try-text", oninput: (event) => { state.text = event.target.value; },
        })),
        h("label", { class: "field" }, "Said in", h("select", {
          "data-key": "try-room", onchange: (event) => { state.room = event.target.value; },
        }, h("option", { value: "" }, "No room"), this._data.rooms.map((room) =>
          h("option", { value: room.id, selected: room.id === state.room }, room.name)))),
        h("div", {}, h("button", { class: "btn primary", type: "submit", "data-key": "try-go", disabled: state.busy }, "Try it")),
        h("div", { role: "status", class: "stack" }, state.error
          ? note("bad", "mdi:alert-circle", `Couldn't try that: ${state.error}`)
          : state.result && this._explain(state.result))))];
  }

  async _test() {
    const state = this._trial;
    if (!state.text.trim()) return;
    Object.assign(state, { busy: true, error: null });
    this._draw();
    try {
      state.result = await this._hass.callWS({ type: `${API}/test`, text: state.text.trim(), area_id: state.room || null });
    } catch (error) {
      state.error = error.message ?? String(error);
    }
    state.busy = false;
    this._draw("try-go");
  }

  _explain(result) {
    if (result.outcome === "ai") {
      return [note("warn", "mdi:creation", "Nothing local fits, so Assist would ask the AI.")];
    }
    if (result.outcome === "trigger") {
      return [note("good", "mdi:check-circle", "Starts one of your automations."),
        result.approval && note("warn", "mdi:cellphone-check", `Needs approval on your phone, because ${result.approval}.`)];
    }
    if (result.outcome === "parts") {
      return [
        note("good", "mdi:check-circle", `Works without AI, as ${result.parts.length} commands one after another.`),
        h("ol", { class: "parts" }, result.parts.map((part) =>
          h("li", {}, h("strong", {}, `“${part.text}”`), h("div", { class: "stack" }, this._explain(part))))),
      ];
    }
    const rule = this._rules.get(result.rule_id);
    const source = { rule: "a saved command", custom: "one of your own custom sentences", builtin: "a built-in sentence" }[result.outcome];
    const settings = Object.entries(result.slots).map(([key, value]) => `${key.replaceAll("_", " ")} ${value}`).join(", ");
    return [
      note("good", "mdi:check-circle", `Works without AI, using ${source}.`),
      rule && h("div", {}, h("button", {
        class: "btn", type: "button", onclick: () => {
          this._open.set(rule.id, {});
          this._set({ tab: "commands", status: "all", query: rule.readable });
        },
      }, `Show “${rule.readable}”`)),
      settings && h("p", { class: "small muted" }, `Settings: ${settings}`),
      result.targets.length > 0 && h("ul", { class: "plain" }, result.targets.map((target) =>
        h("li", {}, h("span", {}, target.name), h("span", {}, target.approval ? "Needs approval" : "Runs directly")))),
    ].filter(Boolean);
  }

  _ago(iso) {
    if (!iso) return "";
    const seconds = (Date.parse(iso) - Date.now()) / 1000;
    const format = new Intl.RelativeTimeFormat(this._hass.language, { numeric: "auto" });
    for (const [unit, size] of [["year", 31536000], ["month", 2592000], ["day", 86400], ["hour", 3600], ["minute", 60]]) {
      if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
    }
    return "just now";
  }
}

customElements.define("assist-learner-panel", AssistLearnerPanel);
