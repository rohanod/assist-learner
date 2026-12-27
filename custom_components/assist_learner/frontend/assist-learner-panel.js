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
  main {
    display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 380px); gap: 24px;
    align-items: start; max-width: 1160px; margin: 0 auto; padding: 24px 16px 48px;
  }
  .column { display: grid; gap: 24px; min-width: 0; }
  @media (max-width: 870px) {
    main { grid-template-columns: minmax(0, 1fr); padding: 16px 12px 40px; gap: 16px; }
    .column { gap: 16px; }
  }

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
  .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }

  .row { padding: 14px 16px; border-top: 1px solid var(--line); display: grid; gap: 6px; }
  .top { display: flex; align-items: flex-start; gap: 12px; }
  .top > :first-child { flex: 1; min-width: 0; }
  .phrase { font-size: 15px; font-weight: 500; overflow-wrap: anywhere; }
  .off .phrase { color: var(--muted); }
  code {
    font-family: var(--ha-font-family-code, ui-monospace, Menlo, monospace); font-size: 12.5px;
    overflow-wrap: anywhere; color: var(--muted);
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
  h3 { font-size: 14px; font-weight: 500; }
  .recent { max-height: 420px; overflow-y: auto; border-top: 1px solid var(--line); }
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

class AssistLearnerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._query = "";
    // Row id -> { mode: "edit" | "delete", text, error, busy }
    this._open = new Map();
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
    this._stop = this._hass.connection
      .subscribeMessage((data) => this._update(data), { type: `${API}/subscribe` })
      .catch((error) => {
        this._stop = null;
        this._commands.replaceChildren(
          h("div", { class: "pad stack" },
            note("bad", "mdi:alert-circle", `Couldn't load your commands: ${error.message ?? error.code}`),
            h("div", {}, h("button", { class: "btn", onclick: () => this._start() }, "Try again")),
          ),
        );
      });
  }

  _build() {
    this._menu = h("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this._status = h("div", { class: "stack pad" });
    this._commands = h("div");
    this._names = h("div");
    this._stats = h("div", { class: "pad stack" });
    this._recent = h("div");
    this._testResult = h("div", { role: "status", class: "stack" });
    this._room = h("select", {}, h("option", { value: "" }, "No room"));
    this._sentence = h("input", {
      type: "text", maxlength: 250, autocomplete: "off", enterkeyhint: "go", required: true,
    });
    const search = h("input", {
      type: "search", "aria-label": "Search commands and names", placeholder: "Search commands and names",
      oninput: (event) => {
        this._query = event.target.value.trim().toLowerCase();
        this._drawLists();
      },
    });

    this.shadowRoot.replaceChildren(
      h("style", {}, STYLES),
      h("header", {}, this._menu, h("h1", {}, "Learned commands")),
      h("main", {},
        h("div", { class: "column" },
          h("section", { "aria-labelledby": "commands" },
            h("div", { class: "head" },
              h("h2", { id: "commands" }, "Commands"),
              h("p", { class: "muted" }, "These work without AI. Say yes when Assist asks to remember something, and it appears here."),
            ),
            this._status,
            h("div", { class: "pad" }, search),
            this._commands,
          ),
          h("section", { "aria-labelledby": "names" },
            h("div", { class: "head" },
              h("h2", { id: "names" }, "Other names"),
              h("p", { class: "muted" }, "Second names you approved. They are normal Home Assistant aliases."),
            ),
            this._names,
          ),
        ),
        h("div", { class: "column" },
          h("section", { "aria-labelledby": "try" },
            h("div", { class: "head" },
              h("h2", { id: "try" }, "Try a sentence"),
              h("p", { class: "muted" }, "Shows what would happen. Nothing is switched."),
            ),
            h("form", { class: "pad stack", onsubmit: (event) => this._test(event) },
              h("label", { class: "field" }, "Sentence", this._sentence),
              h("label", { class: "field" }, "Said in", this._room),
              h("div", {}, h("button", { class: "btn primary", type: "submit" }, "Try it")),
              this._testResult,
            ),
          ),
          h("section", { "aria-labelledby": "usage" },
            h("div", { class: "head" }, h("h2", { id: "usage" }, "Last 30 days")),
            this._stats,
          ),
          h("section", { "aria-labelledby": "recent" },
            h("div", { class: "head" }, h("h2", { id: "recent" }, "Recent requests")),
            this._recent,
          ),
        ),
      ),
    );
    this._commands.append(h("p", { class: "pad muted" }, "Loading…"));
  }

  _update(data) {
    this._data = data;
    if (!data.loaded) {
      this._commands.replaceChildren(
        h("p", { class: "pad" }, "Assist Learner isn't running. Check it in Settings, under Devices & services."),
      );
      return;
    }
    this._drawStatus();
    this._drawLists();
    this._drawStats();
    this._drawRecent();
    const chosen = this._room.value;
    this._room.replaceChildren(
      h("option", { value: "" }, "No room"),
      ...data.rooms.map((room) => h("option", { value: room.id }, room.name)),
    );
    this._room.value = chosen;
  }

  _drawStatus() {
    const { ai, approvals } = this._data;
    this._status.replaceChildren(
      ...[
        !ai.available && note("warn", "mdi:cloud-off-outline",
          ai.name ? `${ai.name} isn't reachable. Saved and built-in commands still work.`
            : "No AI agent is set up, so only saved and built-in commands work."),
        !approvals && note("warn", "mdi:cellphone-off",
          "No phone can approve sensitive actions, so Assist won't control locks, gates or alarms. Choose one in the Assist Learner options."),
      ].filter(Boolean),
    );
    this._status.hidden = !this._status.childElementCount;
  }

  _drawLists() {
    if (!this._data?.loaded) return;
    // Redrawing would throw away the caret of someone who is typing.
    const focused = this.shadowRoot.activeElement;
    const editing = focused?.dataset?.edit;
    const caret = editing ? focused.selectionStart : null;

    const matches = (...texts) => texts.join(" ").toLowerCase().includes(this._query);
    const { rules, aliases } = this._data;
    this._drawList(this._commands, rules.filter((r) => matches(r.readable, r.sentence, r.heard, r.action)),
      rules.length, (rule) => this._rule(rule),
      "Nothing saved yet. Ask Assist for something it needs AI for, such as “make the bedside lamp warmer”.");
    this._drawList(this._names, aliases.filter((a) => matches(a.alias, a.name, a.entity_id)),
      aliases.length, (alias) => this._alias(alias),
      "No other names yet. When you correct a name, Assist offers to save it.");

    if (editing) {
      const input = this.shadowRoot.querySelector(`[data-edit="${CSS.escape(editing)}"]`);
      input?.focus();
      input?.setSelectionRange(caret, caret);
    }
  }

  _drawList(target, items, total, draw, empty) {
    target.replaceChildren(
      items.length
        ? h("ul", {}, items.map(draw))
        : h("p", { class: "pad muted" }, total ? `Nothing matches “${this._query}”.` : empty),
    );
  }

  _rule(rule) {
    const uses = rule.uses ? `Used ${plural(rule.uses, "time")}, last ${this._ago(rule.last_used)}` : "Not used yet";
    return this._row(rule, {
      title: `“${rule.readable}”`,
      name: rule.readable,
      details: [
        h("p", {}, h("code", {}, rule.sentence)),
        h("p", { class: "small muted" }, `${rule.action}. ${uses}.`),
        rule.problem && rule.enabled && note("warn", "mdi:alert", `Not in use: ${rule.problem}.`),
      ],
      text: rule.sentence,
      label: "Pattern",
      hint: "[word] is optional, (one|other) is a choice, and parts in braces stay as they are.",
      gone: "Delete this command? Assist will need AI for it again.",
      update: (change) => ({ type: `${API}/rule/update`, rule_id: rule.id, rev: rule.rev, ...change }),
      edit: (text) => ({ sentence: text }),
      remove: { type: `${API}/rule/delete`, rule_id: rule.id },
    });
  }

  _alias(alias) {
    return this._row(alias, {
      title: `“${alias.alias}”`,
      name: alias.alias,
      details: [h("p", { class: "small muted" }, `Another name for ${alias.name}`)],
      text: alias.alias,
      label: "Name",
      gone: `Delete this name? ${alias.name} keeps its other names.`,
      update: (change) => ({ type: `${API}/alias/update`, alias_id: alias.id, ...change }),
      edit: (text) => ({ alias: text }),
      remove: { type: `${API}/alias/delete`, alias_id: alias.id },
    });
  }

  _row(item, view) {
    const open = this._open.get(item.id) ?? {};
    const close = () => { this._open.delete(item.id); this._drawLists(); };
    const show = (mode) => {
      this._open.set(item.id, { mode, text: view.text });
      this._drawLists();
      this.shadowRoot.querySelector(`[data-focus="${CSS.escape(item.id)}"], [data-edit="${CSS.escape(item.id)}"]`)?.focus();
    };
    const send = async (message) => {
      this._open.set(item.id, { ...open, error: null, busy: true });
      this._drawLists();
      try {
        await this._hass.callWS(message);
        this._open.delete(item.id);
      } catch (error) {
        this._open.set(item.id, { ...open, busy: false, error: error.message ?? String(error) });
      }
      this._drawLists();
    };

    let body;
    if (open.mode === "edit") {
      body = h("form", {
        class: "stack",
        onsubmit: (event) => { event.preventDefault(); send(view.update(view.edit(open.text))); },
        onkeydown: (event) => { if (event.key === "Escape") close(); },
      },
        h("label", { class: "field" }, view.label,
          h("input", {
            type: "text", value: open.text, required: true, maxlength: 250, "data-edit": item.id,
            autocomplete: "off", spellcheck: "false", oninput: (event) => { open.text = event.target.value; },
          })),
        view.hint && h("p", { class: "small muted" }, view.hint),
        h("div", { class: "actions" },
          h("button", { class: "btn primary", type: "submit", disabled: open.busy }, open.busy ? "Checking…" : "Save"),
          h("button", { class: "btn", type: "button", onclick: close }, "Cancel")),
      );
    } else if (open.mode === "delete") {
      body = h("div", { class: "stack" }, h("p", {}, view.gone),
        h("div", { class: "actions" },
          h("button", { class: "btn danger", disabled: open.busy, onclick: () => send(view.remove) }, "Delete"),
          h("button", { class: "btn", "data-focus": item.id, onclick: close }, "Keep")));
    } else {
      body = h("div", { class: "actions" },
        h("button", { class: "btn quiet", "aria-label": `Edit ${view.name}`, onclick: () => show("edit") }, "Edit"),
        h("button", { class: "btn quiet", "aria-label": `Delete ${view.name}`, onclick: () => show("delete") }, "Delete"));
    }
    return h("li", { class: `row ${item.enabled ? "" : "off"}` },
      h("div", { class: "top" },
        h("p", { class: "phrase" }, view.title),
        h("label", { class: "toggle" },
          h("input", {
            type: "checkbox", role: "switch", checked: item.enabled, disabled: open.busy,
            "aria-label": `Use ${view.name}`,
            onchange: (event) => send(view.update({ enabled: event.target.checked })),
          }),
          h("span", { "aria-hidden": "true" }, item.enabled ? "On" : "Off"))),
      view.details,
      open.error && h("div", { role: "alert" }, note("bad", "mdi:alert-circle", open.error)),
      body,
    );
  }

  _drawStats() {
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
      this._stats.replaceChildren(h("p", { class: "muted" }, "Nothing yet. Requests to Local-first Assist are counted here."));
      return;
    }
    const top = Math.max(...days.map((day) => day.local + day.ai));
    const label = (date) => date.toLocaleDateString(this._hass.language, { day: "numeric", month: "short" });
    this._stats.replaceChildren(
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
      ...(repeated.length ? [h("div", {},
        h("h3", {}, "Asked of the AI more than once"),
        h("ul", { class: "plain" }, repeated.map((item) =>
          h("li", {}, h("span", {}, `“${item.text}”`), h("span", {}, plural(item.count, "time"))))))] : []),
    );
  }

  _drawRecent() {
    const { history } = this._data;
    if (!history.length) {
      this._recent.replaceChildren(h("p", { class: "pad muted" }, "No requests yet."));
      return;
    }
    const clear = this._clearing
      ? h("div", { class: "actions" },
          h("button", { class: "btn danger", onclick: () => this._clear() }, "Clear history"),
          h("button", { class: "btn", onclick: () => { this._clearing = false; this._drawRecent(); } }, "Keep"))
      : h("button", { class: "btn quiet", onclick: () => { this._clearing = true; this._drawRecent(); } }, "Clear history and counts");
    this._recent.replaceChildren(
      h("ul", { class: "recent", tabindex: "0", "aria-label": "Recent requests" }, history.map((item) =>
        h("li", {},
          h("p", { style: "overflow-wrap:anywhere" }, item.text),
          h("p", { class: "small muted" }, [
            HANDLED[item.source] ?? item.source,
            item.ok === false && (item.source === "approval" ? item.note : item.note === "approval" ? "held for approval" : "didn't work"),
            item.ms !== undefined && `${(item.ms / 1000).toFixed(1)} s`,
            this._ago(item.at),
          ].filter(Boolean).join(" · "))))),
      h("div", { class: "pad", style: "padding-top:12px" }, clear),
    );
  }

  async _clear() {
    this._clearing = false;
    await this._hass.callWS({ type: `${API}/history/clear` });
  }

  async _test(event) {
    event.preventDefault();
    const text = this._sentence.value.trim();
    if (!text) return;
    const button = event.submitter;
    if (button) button.disabled = true;
    try {
      const result = await this._hass.callWS({ type: `${API}/test`, text, area_id: this._room.value || null });
      this._testResult.replaceChildren(...this._explain(result));
    } catch (error) {
      this._testResult.replaceChildren(note("bad", "mdi:alert-circle", `Couldn't try that: ${error.message ?? error}`));
    } finally {
      if (button) button.disabled = false;
    }
  }

  _explain(result) {
    if (result.outcome === "ai") {
      return [note("warn", "mdi:creation", "Nothing local matches, so Assist would ask the AI.")];
    }
    const rule = this._data.rules.find((item) => item.id === result.rule_id);
    const source = { rule: `your command “${rule?.readable ?? "saved command"}”`, custom: "one of your own custom sentences", builtin: "a built-in sentence" }[result.outcome];
    const lines = [note("good", "mdi:check-circle", `Works without AI, using ${source}.`)];
    const settings = Object.entries(result.slots).map(([key, value]) => `${key.replaceAll("_", " ")} ${value}`).join(", ");
    if (settings) lines.push(h("p", { class: "small muted" }, `Settings: ${settings}`));
    if (result.targets.length) {
      lines.push(h("ul", { class: "plain" }, result.targets.map((target) =>
        h("li", {}, h("span", {}, target.name), h("span", {}, target.approval ? "Needs approval" : "Runs directly")))));
    } else if (!result.question) {
      lines.push(note("warn", "mdi:help-circle", "It matches, but no device fits, so nothing would happen."));
    }
    return lines;
  }

  _ago(iso) {
    if (!iso) return "";
    const seconds = (Date.parse(iso) - Date.now()) / 1000;
    const format = new Intl.RelativeTimeFormat(this._hass.language, { numeric: "auto" });
    for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
      if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
    }
    return "just now";
  }
}

customElements.define("assist-learner-panel", AssistLearnerPanel);
