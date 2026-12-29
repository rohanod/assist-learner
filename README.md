# Helpmeet: Assist Learner

A fork of [Helpmeeters/assist-learner](https://github.com/Helpmeeters/assist-learner) that adds a complete local-first Assist agent. A command that needs AI once can run without it next time.

> **You:** Make the reading lamp warmer.
> **Assist:** Did you mean the bedside lamp?
> **You:** No, the piano lamp.
> **Assist:** Made Piano Lamp warmer. Should I save “reading lamp” as another name for it?
> **You:** Yes.
> **Assist:** Saved “reading lamp”. Should I remember “make any light warmer” and “make any light cooler”, so it works without AI?

## Local-first Assist

The integration adds the conversation agent **Local-first Assist**. For each request it:

1. Uses the answer, if it just asked you something. Questions belong to one user, conversation and speaker, and expire after two minutes.
2. Tries your sentence triggers, saved commands and Home Assistant's built-in sentences.
3. Asks “Did you mean …?” when only the name is slightly off. This works without AI.
4. Asks your AI agent, once. It never retries, and never acts on a device you didn't name without asking first.
5. Offers to remember what worked. Nothing is saved without a yes, and names and commands are asked about separately.

Saved commands are Home Assistant sentences in `config/custom_sentences/<language>/assist_learner.yaml`. Names are normal entity aliases. A saved command covers as much as it safely can, such as every light, both directions, or any number. Before it is kept, the original wording is checked against Home Assistant itself, and it is narrowed or dropped if it doesn't resolve to the same devices. Sentences you wrote yourself always win.

“Warmer”, “cooler”, “brighter” and “dimmer” are worked out from each light's current state, within its limits.

### Set up

1. Add the integration, open its options, and choose the AI agent and the phones that may approve sensitive actions.
2. In **Settings > Voice assistants**, create an assistant with **Local-first Assist** as its conversation agent. Leave **Prefer handling commands locally** off, because the agent does that itself.

### Several things at once

- **Commands you already have combine freely.** “Turn off the fan and make the piano lamp warmer” runs without AI when each part works on its own. If any part doesn't, the AI gets the whole request and nothing runs before that. New parts are offered as separate commands, so they combine with others later.
- **A phrase can stand for several steps.** For something like “movie time”, the AI suggests the steps, Assist reads them out and does them after a yes, and then offers to remember the phrase for exactly those steps.

### Sensitive actions

Locks, alarm panels, cameras, sirens, valves, water heaters, plugs, and every cover that isn't a blind, curtain, shade, shutter, awning or window only run after someone taps **Approve** on a chosen phone or its mirrored watch notification within 30 seconds. So do switches, scripts, scenes, groups, helpers, template entities and automations that lead to one of these, or whose actions can't be read. The phone shows the exact action and device. Voice can cancel a request but never approve one.

This holds for every Assist pipeline, AI agent, sentence trigger and custom intent, not only for Local-first Assist. While the integration is loading or has failed to load, these actions are refused. Sensitive actions are never learned.

The entity's type decides, never its name. A plug is a switch whose device class is outlet. To exempt one, set **Show as** to **Switch** in its settings.

What it can't cover:

- A lock, garage door or appliance that shows up as an ordinary switch, button or helper. Add it to **Other entities that need approval**.
- Dashboards, the app, and automations that aren't started by Assist. They keep their own rules.
- Apps connected to Home Assistant's MCP server. They act directly with the rights of the account they use, also on locks. To limit one, turn on **Read-only** or offer fewer APIs in the MCP server's options. Don't connect Home Assistant to its own MCP server and give that to a voice assistant, because it would then skip the phone too.
- The first moments of a Home Assistant start, before this integration is set up.
- A helper that starts a sensitive automation through a chain it can't follow. Add such entities to **Other entities that need approval**.
- “Requires an unlocked phone” isn't the same as a fresh Face ID check. The Companion app decides that.

### Learned commands panel

Administrators get a **Learned commands** entry in the sidebar. Search, filter, sort and group commands, change many at once, edit patterns, and turn commands or names off. **Activity** shows how requests were handled and how often AI was needed. **Try a sentence** shows what would happen without doing it, also for several commands in one sentence.

## Learning from other agents

Pipelines that use another AI agent directly still work as in the original project: repeated commands are proposed for review in Repairs. The rest of this page describes that.

<img src="https://raw.githubusercontent.com/Helpmeeters/assist-learner/main/docs/images/repairs-list.png" alt="Settings > Repairs showing &quot;2 learned commands to review&quot; from Helpmeet: Assist Learner" width="650">

## How it works

1. You talk to your usual LLM agent (OpenAI, Anthropic, Google, Ollama, and so on). Its configuration doesn't change.
2. Assist Learner watches the conversation log. When a single-turn command succeeds using only action tools (turn on, set brightness, and so on), it records the wording and the actions.
3. Once the same wording has produced the same actions twice (configurable), it appears in **Settings > Repairs** as a learned command to review. The review shows the entities it actually affected.
4. You approve it (optionally editing the wording), reject it (it will never be proposed again), or choose **Decide when heard again**, which removes it from Repairs until you say it again. It then comes back with its updated count.
5. Approved commands are validated and written to the sentences file, and Assist reloads. From then on, with **Prefer handling commands locally** turned on in your Assist pipeline, the local matcher answers before the LLM is ever called.

<p>
  <img src="https://raw.githubusercontent.com/Helpmeeters/assist-learner/main/docs/images/review-too-dark-in-here.png" alt="Review dialog for &quot;it's too dark in here&quot;: turn on the lights in whichever area the speaking device is in, which affected the kitchen lights" width="400">
  <img src="https://raw.githubusercontent.com/Helpmeeters/assist-learner/main/docs/images/review-heading-to-bed.png" alt="Review dialog for &quot;I'm heading to bed&quot;: turn off the lights in the Living Room" width="400">
</p>

Room-relative commands stay room-relative. If you said "it's too dark in here" to the kitchen speaker and the LLM turned on the kitchen lights, the learned sentence turns on the lights in whichever room's device hears it. On a device with no area it matches nothing, rather than turning on every light in the house.

### What is never learned

- Commands that read state or answer questions ("what's the temperature?"), or that used any read tool.
- Follow-ups and corrections ("no, the other one"), clarifying questions, and commands that partly failed.
- Anything sensitive (see above), and anything in a domain you've chosen to block in the options.
- Utterances with fewer than 3 words, stop phrases ("okay", "do it"), sentence-template characters, or numbers that don't map to a slot.

Commands that can't be written as one ordinary sentence (several actions, or scripts) can still be learned if you turn on **Also learn multi-step commands and scripts** (see below).

## Requirements

- Home Assistant **2026.10** or newer. Tested with 2026.10.4 and 2026.12.3.
- At least one LLM conversation agent.
- An Assist pipeline that uses that agent with **Prefer handling commands locally** turned on. Without it, learned sentences are written but the LLM still answers first.

## Install

1. In the Home Assistant Marketplace (or HACS on older versions), add this repository as a custom repository of type Integration and install **Helpmeet: Assist Learner**.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration > Helpmeet: Assist Learner**.

The single setup screen has these options:

| Option | Default | Meaning |
|---|---|---|
| Agreeing runs before proposing | 2 | How many times the same wording must produce the same actions |
| Domains to never learn | none | Commands touching these domains are never learned |
| Language | your HA language | Used when a conversation didn't report one |
| Also learn multi-step commands and scripts | off | Replays approved commands that do several things or run a script, locally |

Want to see it work right away? Say a command to your LLM agent once, then run the `assist_learner.learn_last` action. That sends the command straight to Repairs for review.

## Dashboard card

Assist Learner includes a dashboard card, and loads it for you, so there's no resource to add. After installing or updating, restart Home Assistant and refresh your browser. Then edit a dashboard, choose **Add card**, switch to the **By card** tab, and search for **Assist Learner**. The **By entity** tab opens first and only suggests cards for entities, such as the Assist Learner status sensor, so the card isn't listed there. Or add it in YAML:

```yaml
type: custom:assist-learner-card
```

Collapsed, the card shows how many learned commands are waiting for review, and how many different commands Assist Learner has captured all-time. Tap **to review** or **captured** to open that list. Opening one closes the other, and tapping the open one collapses the card. In review, edit the wording, then **Approve** it, choose **Later** (decide when heard again), or **Reject** it (never proposed again). With two or more waiting, tick several and act on them all at once. Captured lists each custom phrase you've added and what it does, newest first. Both lists update live, including when you review in Repairs instead.

| Option | Default | Meaning |
|---|---|---|
| `entity` | the Assist Learner status sensor | Where the collapsed counts come from |
| `title` | `Assist Learner` | Card heading |
| `expanded` | `false` | Start with the review list open. Captured stays collapsed until tapped |

Anyone who can see the dashboard sees the counts. Only administrators can open either list, the same as in Repairs.

## Status and actions

`sensor.assist_learner_status` is `listening`, `paused`, or `error`. Its attributes have counts of candidates, proposed, deferred, approved, rejected, and stale commands, plus `captured_total` (every distinct command captured, including ones since forgotten), the last export time, the last error, and why the most recent command was skipped.

| Action | What it does |
|---|---|
| `assist_learner.approve` | Approve by `candidate_id`, with an optional replacement `sentence` |
| `assist_learner.reject` | Reject by `candidate_id`. The wording is never proposed again |
| `assist_learner.forget` | Delete by `candidate_id` and remove it from the file. It can be learned again |
| `assist_learner.learn_last` | Send the most recent learnable command to review without waiting for repeats |

Repair issues tell you when something needs attention:

- **learned commands to review**: open it to step through proposals.
- **stopped learning**: Home Assistant changed the internals Assist Learner relies on (see below). Learned sentences keep working.
- **hasn't learned anything in a week**: conversations are happening but no LLM actions were recognized. This usually means the same kind of change as above.
- **couldn't write some sentences**: an approved command failed validation, so it was left out and your existing local commands are untouched.
- **pipeline uses the removed Replay agent**: an Assist pipeline still points at the conversation agent that earlier versions asked you to set up. Switch it back to your LLM agent.

## Multi-step commands and scripts (optional)

Some approved commands can't be an ordinary sentence: several actions at once ("movie time" dims the living room and turns on the TV lamp), or scripts. Turn on **Also learn multi-step commands and scripts** and they're written to the same sentences file, pointing at an intent Assist Learner handles. Your pipeline and its LLM agent stay exactly as they are; the local matcher picks these up the same way it does learned sentences. When one is heard, Assist Learner:

- Runs the approved actions through a fresh Assist tool session built from the current request. Room-relative actions target the room you're in now.
- Rechecks the denylist against the entities the command would affect right now, and refuses if any are blocked.
- Answers "Done." without calling the LLM. If a room-relative command is said on a device with no area, it doesn't match, so your LLM answers as usual.

Commands with a spoken number (like "set it to 40 percent") aren't replayed yet.

## Trust and privacy

- **Dashboard card:** served by the integration at `/assist_learner/assist-learner-card.js`. It contains no utterances. The review list is fetched over an administrator-only websocket command.
- **Files written:** only `config/custom_sentences/<language>/assist_learner.yaml`. Writes are atomic: a temp file is validated, then swapped in. Every sentence is parsed with hassil and must recognize its original utterance before it's included. The merged result is checked the same way the built-in agent loads it, so a bad entry can't break your other local commands.
- **Hand edits:** you can edit the YAML. Assist Learner never rewrites an entry you've edited, and keeps any entries you add yourself.
- **Stored data:** raw utterances, the actions taken, and the affected entity IDs are kept in `config/.storage/assist_learner`. The last 300 requests and 90 days of daily counts are kept there too, and can be cleared in the panel. Diagnostics downloads redact utterances and entity IDs. Debug logging, which is off by default, writes utterances, tool calls, and the agent's full system prompt to `home-assistant.log` unredacted.
- **Internal APIs:** Home Assistant's public chat-log events don't include the tool-call arguments LLM agents send, or the request's language or device. Assist Learner reads them from the conversation integration's internal `current_chat_log` while the agent runs. All of that code is in `context_adapter.py` and checked against a minimum version. If a Home Assistant update changes it, capture pauses with a repair issue instead of guessing. CI runs against both Home Assistant stable and beta weekly.

## Debug logging

Turn on debug logging to see exactly what your LLM agent did with each request, whether or not it was learned. Either use **Enable debug logging** on the Assist Learner integration page (lasts until restart), or add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.assist_learner: debug
```

Each finished turn then writes to `home-assistant.log`:

- A `Turn:` line of JSON: the utterance, the device and area it came from, the agent, every tool call with its arguments and full result (including which entities it matched), the final reply, and the tools the agent was offered.
- `System prompt for conversation …`: the full prompt the agent was given, including the exposed-entity list it chose from.
- Why the turn was or wasn't learned, what each export did, and what each multi-step command replayed or why it refused.

## Uninstall

Remove the integration from **Devices & services**, then uninstall it in HACS. `custom_sentences/<language>/assist_learner.yaml` is left in place on purpose, so your learned sentences keep working. Multi-step commands and scripts need the integration to run, so turn that option off before removing it, or they'll answer with an error. Delete that file (and call `conversation.reload` or restart) if you want them gone too.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and what to include in a bug report, and [SECURITY.md](SECURITY.md) for reporting vulnerabilities privately.

## Written with AI assistance

Much of this integration's code, tests, and documentation was written with the help of AI coding assistants, and tested. Its behavior is covered by end-to-end tests. If something looks wrong, please [open an issue](https://github.com/rohanod/assist-learner/issues).

## License

[MIT](LICENSE). Assist Learner is part of Helpmeet, a family of Home Assistant integrations.
