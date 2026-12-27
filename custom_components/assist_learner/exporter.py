"""Write approved entries to custom_sentences, safely."""

from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any

import yaml

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, floor_registry as fr
from homeassistant.util import language as language_util

from .const import (
    METADATA_KEY,
    REPLAY_INTENT,
    REPLAY_SLOT,
    SENTENCES_FILENAME,
    STATUS_APPROVED,
)
from .normalize import normalize_text
from .store import LearnerStore
from .targets import entity_names, exposed_states

_LOGGER = logging.getLogger(__name__)

# Slot list -> (name, domain, entity or area id).
type SlotNames = dict[str, list[tuple[str, str | None, str]]]

# The default agent tags custom sentences with this metadata key and prefers them.
HASS_CUSTOM_SENTENCE = "hass_custom_sentence"
_HEADER = (
    "# Written by the Assist Learner integration. Entries you edit by hand are\n"
    "# kept as-is. Deleting this file removes every learned sentence.\n"
)


@dataclass(slots=True)
class ExportResult:
    """What an export did."""

    written: list[str] = field(default_factory=list)
    exported: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    file_error: str | None = None
    # What each written file held before, so a bad write can be taken back.
    previous: dict[Path, str | None] = field(default_factory=dict)


class ExportValidationError(Exception):
    """The generated file would break local intents."""


def resolve_language_variant(language: str) -> str | None:
    """Return the intents language variant the default agent will load, e.g. en for en-US."""
    from home_assistant_intents import get_languages  # noqa: PLC0415

    matches = language_util.matches(language, set(get_languages()))
    return matches[0] if matches else None


def sentences_path(hass: HomeAssistant, variant: str) -> Path:
    """Path of the owned sentences file for a language variant."""
    return Path(hass.config.path("custom_sentences", variant, SENTENCES_FILENAME))


def is_exportable(entry: dict[str, Any], replay: bool) -> bool:
    """Approved, not stale, and either a plain sentence or replay is enabled."""
    return (
        entry["status"] == STATUS_APPROVED
        and entry.get("enabled", True)
        and (replay or entry.get("origin") == "voice" or not entry.get("replay_only"))
        and not entry.get("stale")
    )


def _response_key(
    intent_type: str,
    slots: dict[str, Any],
    responses: dict[str, Any],
    lists: frozenset[str] = frozenset(),
) -> str | None:
    """The built-in response key named after the entry's single domain, if one exists.

    The default reply for an intent only names a fixed list of domains, so a lock
    would get "Turned off None". The built-in sentences pick a domain-specific
    reply (for example "Unlocking") with a `response` key; `responses` is the same
    table the default agent uses, so we only reuse keys that really exist.
    """
    available = responses.get(intent_type) or {}
    if intent_type == "HassLightSet":
        # Named after what is set. Without one, the light changes and nothing is said.
        return next(
            (key for key in ("brightness", "color", "temperature") if key in {*slots, *lists}
             and key in available),
            None,
        )
    domain = slots.get("domain")
    if isinstance(domain, list):
        domain = domain[0] if len(domain) == 1 else None
    if isinstance(domain, str) and domain != "default" and domain in (responses.get(intent_type) or {}):
        return domain
    return None


def _slots_in(sentence: str) -> frozenset[str]:
    """The slots a template fills, such as brightness in {brightness:brightness}."""
    return frozenset(ref.rpartition(":")[2] for ref in re.findall(r"\{([^{}]*)\}", sentence))


def build_block(
    entry: dict[str, Any], responses: dict[str, Any] | None = None
) -> tuple[str, dict[str, Any]]:
    """Return (intent type, hassil data block) for an exportable entry.

    `responses` is the built-in `responses.intents` table for the language.
    """
    block: dict[str, Any] = {"sentences": [entry["sentence"]]}
    if entry.get("replay_only"):
        intent_type = REPLAY_INTENT
        block["slots"] = {REPLAY_SLOT: entry["id"]}
    else:
        call = entry["calls"][0]
        intent_type = call["name"].partition("__")[2]
        if call["slots"]:
            block["slots"] = dict(call["slots"])
            if response := _response_key(
                intent_type, block["slots"], responses or {}, _slots_in(entry["sentence"])
            ):
                block["response"] = response
    context: dict[str, Any] = {}
    if entry.get("room_relative"):
        context["area"] = {"slot": True}
    if "{name}" in entry["sentence"] and entry.get("domain"):
        # Keeps "make {name} warmer" to lights.
        context["domain"] = entry["domain"]
    if context:
        block["requires_context"] = context
    block["metadata"] = {METADATA_KEY: entry["id"]}
    return intent_type, block


def block_hash(intent_type: str, block: dict[str, Any]) -> str:
    """Hash of a block's meaning, ignoring metadata."""
    body = {k: v for k, v in block.items() if k != "metadata"}
    payload = json.dumps([intent_type, body], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _iter_blocks(doc: dict[str, Any] | None):
    for intent_type, intent_data in ((doc or {}).get("intents") or {}).items():
        for block in (intent_data or {}).get("data") or []:
            yield intent_type, block


def _read_yaml(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as file:
        loaded = yaml.safe_load(file)
    return loaded if isinstance(loaded, dict) else None


def _other_custom_docs(directory: Path, own: Path) -> list[dict[str, Any]]:
    docs = []
    if directory.is_dir():
        for path in sorted(directory.rglob("*.yaml")):
            if path.resolve() == own.resolve():
                continue
            if (doc := _read_yaml(path)) is not None:
                docs.append(doc)
    return docs


def _merge(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


def _tag_custom(doc: dict[str, Any]) -> dict[str, Any]:
    doc = json.loads(json.dumps(doc, default=str))
    for _, block in _iter_blocks(doc):
        block.setdefault("metadata", {})[HASS_CUSTOM_SENTENCE] = True
    return doc


def _recognize(text: str, intents: Any, slot_lists: dict, context: dict | None, variant: str):
    from hassil.errors import MissingListError  # noqa: PLC0415
    from hassil.intents import TextSlotList  # noqa: PLC0415
    from hassil.recognize import recognize_best  # noqa: PLC0415

    lists = dict(slot_lists)
    for _ in range(20):
        try:
            return recognize_best(
                text,
                intents,
                slot_lists=lists,
                intent_context=context,
                language=variant,
                best_metadata_key=HASS_CUSTOM_SENTENCE,
                best_slot_name="name",
            )
        except MissingListError as err:
            missing = str(err).split("{")[-1].rstrip("}")
            lists[missing] = TextSlotList.from_strings([])
        except Exception as err:
            raise ExportValidationError(f"sentences don't parse: {err}") from err
    raise ExportValidationError("too many missing slot lists")


def _spoken(name: str) -> str:
    """A name the way the default agent matches it, without punctuation."""
    from hassil.util import remove_punctuation  # noqa: PLC0415

    return " ".join(remove_punctuation(name).split())


class _Validator:
    """Runs in the executor. Mirrors how the default agent merges sentence files."""

    def __init__(
        self,
        variant: str,
        other_docs: list[dict[str, Any]],
        names: SlotNames,
        area_names: dict[str, str],
    ) -> None:
        from hassil.intents import TextSlotList  # noqa: PLC0415
        from home_assistant_intents import get_intents  # noqa: PLC0415

        self.variant = variant
        self.builtin = get_intents(variant) or {}
        self.responses: dict[str, Any] = (self.builtin.get("responses") or {}).get("intents") or {}
        self.other_docs = [_tag_custom(doc) for doc in other_docs]
        self.slot_lists = {
            key: TextSlotList.from_tuples(
                [
                    (_spoken(name), name, {"domain": domain} if domain else {})
                    for name, domain, _ in values
                    if _spoken(name)
                ],
                allow_template=False,
            )
            for key, values in names.items()
        }
        self.names = names
        self.area_names = area_names
        self._existing: Any = None
        self._manual_intents: Any = None

    def _base(self) -> dict[str, Any]:
        base = json.loads(json.dumps(self.builtin))
        for doc in self.other_docs:
            _merge(base, doc)
        return base

    def _intents(self, own: dict[str, Any] | None):
        from hassil import Intents  # noqa: PLC0415

        merged = self._base()
        if own:
            _merge(merged, _tag_custom(own))
        try:
            intents = Intents.from_dict(merged)
            if own:
                # hassil parses templates lazily; a bad one would only fail at recognition time.
                for intent_type in (own.get("intents") or {}):
                    for data in intents.intents[intent_type].data:
                        _ = data.sentences
        except Exception as err:
            raise ExportValidationError(f"sentences don't parse: {err}") from err
        return intents

    def _existing_intents(self) -> Any:
        """Everything except our own sentences. Slow to build, so only once."""
        if self._existing is None:
            self._existing = self._intents(None)
        return self._existing

    def sample(self, entry: dict[str, Any]) -> tuple[str, dict[str, str]] | None:
        """Return a wording that must match, and the names it must resolve to.

        A general rule outlives the lamp it was learned with, so its wording is
        filled in with that lamp's current name, or else with any other one.
        """
        if not entry.get("general"):
            return entry["raw_text"], {}
        text, expect = entry["sample"], {}
        for key, original in (entry.get("expect") or {}).items():
            choices = [
                (name, entity_id)
                for name, domain, entity_id in self.names[key]
                if key == "area" or not entry.get("domain") or domain == entry["domain"]
            ]
            if not choices:
                return None
            name = next(
                (n for n, _ in choices if normalize_text(n) == original),
                next((n for n, e in choices if e in entry["entities"]), choices[0][0]),
            )
            text = text.replace(f"{{{key}}}", _spoken(name))
            expect[key] = name
        return text, expect

    def _matches(self, entry: dict[str, Any], intents: Any) -> bool:
        if (sample := self.sample(entry)) is None:
            return True
        text, expect = sample
        result = _recognize(text, intents, self.slot_lists, self._context(entry), self.variant)
        if result is None or (result.intent_metadata or {}).get(METADATA_KEY) != entry["id"]:
            return False
        found = {key: str(entity.value).casefold() for key, entity in result.entities.items()}
        return all(found.get(key) == value.casefold() for key, value in expect.items())

    def _context(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        area_name = self.area_names.get(entry.get("area_id") or "")
        if not area_name:
            return None
        return {"area": {"value": area_name, "text": area_name}}

    def check_entry(self, entry: dict[str, Any], intent_type: str, block: dict) -> None:
        """Validate one new block in isolation and against existing sentences."""
        own = {"language": self.variant, "intents": {intent_type: {"data": [block]}}}
        context = self._context(entry)
        if entry.get("room_relative") and context is None:
            raise ExportValidationError("room-relative entry has no source area")

        # Shadowing: if existing sentences already match, ours would override them.
        if not entry.get("user_sentence") and (sample := self.sample(entry)) is not None:
            existing = _recognize(
                sample[0], self._existing_intents(), self.slot_lists, context, self.variant
            )
            if existing is not None and not existing.unmatched_entities:
                raise ExportValidationError(
                    f"an existing sentence already handles it ({existing.intent.name})"
                )
            self._check_reach(entry, intent_type, context)

        # Alone, so that a broken template can be blamed on this entry.
        self._parse(own)

    @staticmethod
    def _parse(own: dict[str, Any]) -> None:
        from hassil import Intents  # noqa: PLC0415

        try:
            for data in Intents.from_dict(own).intents.values():
                for item in data.data:
                    _ = item.sentences
        except Exception as err:
            raise ExportValidationError(f"the pattern doesn't parse: {err}") from err

    def _manual(self) -> Any:
        """Only the sentences the user wrote, or None without any."""
        if self._manual_intents is None:
            docs = [doc for doc in self.other_docs if any(True for _ in _iter_blocks(doc))]
            if not docs:
                return None
            merged: dict[str, Any] = {
                key: json.loads(json.dumps(value))
                for key, value in self.builtin.items()
                if key not in ("intents", "responses")
            }
            merged["intents"] = {}
            for doc in docs:
                _merge(merged, json.loads(json.dumps(doc)))
            from hassil import Intents  # noqa: PLC0415

            self._manual_intents = Intents.from_dict(merged)
        return self._manual_intents

    def _check_reach(
        self, entry: dict[str, Any], intent_type: str, context: dict[str, Any] | None
    ) -> None:
        """Refuse a wide rule that would take over sentences with another meaning."""
        if not entry.get("general") or (sample := self.sample(entry)) is None:
            return
        for text in _wordings(entry["sentence"], sample[1]):
            other = _recognize(
                text, self._existing_intents(), self.slot_lists, context, self.variant
            )
            if (
                other is not None
                and not other.unmatched_entities
                and other.intent.name != intent_type
            ):
                raise ExportValidationError(
                    f"“{text}” already means something else ({other.intent.name})"
                )
        # A sentence the user wrote wins over a learned one, whichever device it names.
        if (manual := self._manual()) is None:
            return
        for key in sample[1]:
            for name, domain, _ in self.names[key]:
                if key == "name" and entry.get("domain") and domain != entry["domain"]:
                    continue
                for text in _wordings(entry["sentence"], {**sample[1], key: name}):
                    found = _recognize(text, manual, self.slot_lists, context, self.variant)
                    if found is not None and not found.unmatched_entities:
                        raise ExportValidationError(f"you already have a sentence for “{text}”")

    def check_file(
        self, doc: dict[str, Any], entries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Check the whole file merged with everything else. Returns entries that fail."""
        intents = self._intents(doc)
        return [
            entry
            for entry in entries
            if not entry.get("user_sentence") and not self._matches(entry, intents)
        ]


def _wordings(sentence: str, names: dict[str, str], limit: int = 24) -> list[str]:
    """Spell out a generated template. It only has flat groups, so this stays small."""
    texts = [sentence]
    for group in re.findall(r"\[[^\[\]]*\]|\([^()]*\)", sentence):
        options = group[1:-1].split("|") + ([""] if group[0] == "[" else [])
        texts = [text.replace(group, option, 1) for text in texts for option in options]
    filled = []
    for text in texts[:limit]:
        for key, name in names.items():
            text = text.replace(f"{{{key}}}", _spoken(name))
        text = text.replace("{color}", "red")
        filled.append(" ".join(re.sub(r"\{[^}]*\}", "50", text).split()))
    return filled


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".assist_learner.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _configured_intents(hass: HomeAssistant) -> dict[str, Any]:
    """Return the sentences from configuration.yaml."""
    from homeassistant.components.conversation import async_get_agent  # noqa: PLC0415

    config = getattr(async_get_agent(hass), "_config_intents_config", None)
    return {"intents": dict((config or {}).get("intents") or {})}


def _slot_names(hass: HomeAssistant) -> tuple[SlotNames, dict[str, str]]:
    """Return the names the default agent will match: exposed entities, rooms and floors."""
    areas: list[tuple[str, str | None, str]] = []
    area_names: dict[str, str] = {}
    for area in ar.async_get(hass).async_list_areas():
        area_names[area.id] = area.name
        areas.extend((name, None, area.id) for name in (area.name, *(area.aliases or ())))
    floors = [
        (name, None, floor.floor_id)
        for floor in fr.async_get(hass).async_list_floors()
        for name in (floor.name, *(floor.aliases or ()))
    ]
    names = [
        (name, state.domain, state.entity_id)
        for state in exposed_states(hass)
        for name in entity_names(hass, state.entity_id)
    ]
    return {"name": names, "area": areas, "floor": floors}, area_names


def _plan_variant(
    path: Path,
    variant: str,
    entries: list[dict[str, Any]],
    known: dict[str, dict[str, Any]],
    validator: _Validator,
    result: ExportResult,
    replay: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """Build the new file contents. Runs in the executor."""
    existing = _read_yaml(path)
    kept: list[tuple[str, dict[str, Any]]] = []
    handled: set[str] = set()
    # Already in the file and checked before.
    unchanged: set[str] = set()
    for intent_type, block in _iter_blocks(existing):
        entry_id = (block.get("metadata") or {}).get(METADATA_KEY)
        if not entry_id:
            kept.append((intent_type, block))
            continue
        entry = known.get(entry_id)
        if entry is None or entry["status"] != STATUS_APPROVED or not entry.get("enabled", True):
            # Off means off, also for a block that was edited by hand.
            continue
        by_hand = (
            entry.get("export_hash") and block_hash(intent_type, block) != entry["export_hash"]
        )
        if by_hand and not entry.get("replace_block"):
            # Hand-edited: never rewrite it.
            kept.append((intent_type, block))
            handled.add(entry_id)
        elif not by_hand:
            unchanged.add(entry_id)

    hashes: dict[str, str] = {}
    exported: list[dict[str, Any]] = []
    seen_sentences: dict[str, str] = {
        s.strip().lower(): intent_type for intent_type, b in kept for s in b.get("sentences", [])
    }
    for entry in entries:
        if entry["id"] in handled:
            continue
        if entry.get("replay_only") and "{" in entry["sentence"]:
            # The stored calls have no place to put a spoken number.
            result.errors[entry["id"]] = "replayed commands can't contain numbers"
            continue
        intent_type, block = build_block(entry, validator.responses)
        sentence = entry["sentence"].strip().lower()
        if sentence in seen_sentences:
            result.errors[entry["id"]] = "another learned sentence has the same wording"
            continue
        try:
            if (
                entry["id"] not in unchanged
                or block_hash(intent_type, block) != entry["export_hash"]
            ):
                validator.check_entry(entry, intent_type, block)
        except ExportValidationError as err:
            result.errors[entry["id"]] = str(err)
            continue
        seen_sentences[sentence] = intent_type
        kept.append((intent_type, block))
        hashes[entry["id"]] = block_hash(intent_type, block)
        exported.append(entry)

    def build() -> dict[str, Any]:
        doc: dict[str, Any] = {"language": variant, "intents": {}}
        for intent_type, block in kept:
            doc["intents"].setdefault(intent_type, {"data": []})["data"].append(block)
        return doc

    doc = build()
    failing = validator.check_file(doc, exported)
    # What already worked stays. A renamed lamp or a device that is still starting
    # can make the test wording fail while the sentence itself is fine.
    new = [
        entry
        for entry in failing
        if entry["id"] not in unchanged or hashes[entry["id"]] != entry["export_hash"]
    ]
    for entry in new:
        result.errors[entry["id"]] = "the sentence does not recognize its own utterance"
        del hashes[entry["id"]]
    if new:
        bad = {entry["id"] for entry in new}
        kept = [
            (kind, block)
            for kind, block in kept
            if (block.get("metadata") or {}).get(METADATA_KEY) not in bad
        ]
        exported = [entry for entry in exported if entry["id"] not in bad]
        doc = build()
    return doc, exported, hashes


def _export_variant_sync(
    path: Path,
    variant: str,
    entries: list[dict[str, Any]],
    known: dict[str, dict[str, Any]],
    other_docs_dir: Path,
    names: SlotNames,
    area_names: dict[str, str],
    result: ExportResult,
    replay: bool,
    yaml_intents: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, str], bool]:
    others = [*_other_custom_docs(other_docs_dir, path), yaml_intents]
    validator = _Validator(variant, others, names, area_names)
    doc, exported, hashes = _plan_variant(
        path, variant, entries, known, validator, result, replay
    )
    text = _HEADER + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    if current == text or (current is None and not doc["intents"]):
        return exported, hashes, False
    _write_atomic(path, text)
    result.previous[path] = current
    return exported, hashes, True


def _restore_sync(previous: dict[Path, str | None]) -> None:
    for path, text in previous.items():
        if text is None:
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, text)


async def async_export(
    hass: HomeAssistant, store: LearnerStore, default_language: str, replay: bool
) -> ExportResult:
    """Export approved entries for every language, then reload conversation.

    With replay on, replay-only entries are written as REPLAY_INTENT sentences;
    the replay intent handler must be registered for them to run.
    """
    result = ExportResult()
    by_variant: dict[str, list[dict[str, Any]]] = {}
    for entry in store.entries.values():
        variant = resolve_language_variant(entry.get("language") or default_language)
        if variant is None:
            continue
        by_variant.setdefault(variant, [])
        if is_exportable(entry, replay):
            by_variant[variant].append(entry)
    if (default_variant := resolve_language_variant(default_language)) is not None:
        by_variant.setdefault(default_variant, [])

    names, area_names = _slot_names(hass)
    yaml_intents = _configured_intents(hass)
    wrote_any = False
    for variant, entries in by_variant.items():
        path = sentences_path(hass, variant)
        try:
            exported, hashes, wrote = await hass.async_add_executor_job(
                _export_variant_sync,
                path,
                variant,
                entries,
                dict(store.entries),
                path.parent,
                names,
                area_names,
                result,
                replay,
                yaml_intents,
            )
        except (ExportValidationError, OSError, yaml.YAMLError) as err:
            _LOGGER.error("Assist Learner export for %s failed: %s", variant, err)
            result.file_error = f"{variant}: {err}"
            continue
        for entry in entries:
            entry.pop("replace_block", None)
        for entry in exported:
            entry["export_hash"] = hashes[entry["id"]]
            entry["export_error"] = None
            result.exported.append(entry["id"])
        if wrote:
            result.written.append(str(path))
            wrote_any = True

    for entry_id, error in result.errors.items():
        _LOGGER.warning("Assist Learner left %s out of the sentences file: %s", entry_id, error)
        if entry := store.get(entry_id):
            entry["export_error"] = error
    store.async_schedule_save()
    _LOGGER.debug(
        "Export finished: exported=%s written=%s errors=%s file_error=%s",
        result.exported,
        result.written,
        result.errors,
        result.file_error,
    )

    if wrote_any:
        try:
            await hass.services.async_call("conversation", "reload", {}, blocking=True)
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("Reloading sentences failed, so the old file is back")
            await hass.async_add_executor_job(_restore_sync, result.previous)
            await hass.services.async_call("conversation", "reload", {}, blocking=True)
            result.file_error = f"reload failed: {err}"
    return result
