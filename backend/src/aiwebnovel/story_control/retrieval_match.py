"""Pure, deterministic term matching for P1-04 material selection (no model, no index).

Works without any semantic service: a term or alias counts as present when it occurs
verbatim (case-insensitively) in the request's query text. Two active terms sharing a name
or alias (同名异物) are told apart by their other words (other aliases, the character's name)
found in the same query; when nothing tells them apart both stay matched and are reported as
ambiguous, never guessed.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from aiwebnovel.story_control.retrieval_models import StoryEntity

# Shorter terms match too much ordinary prose to be trusted verbatim.
MIN_TERM_LENGTH = 2


@dataclass(frozen=True, slots=True)
class EntityMatch:
    entity: StoryEntity
    # Terms of this entity found in the query, in the entity's own order.
    hits: tuple[str, ...]
    # Terms this entity shares with another matched entity.
    shared: tuple[str, ...] = ()
    # True when a shared term could not be attributed to one entity.
    ambiguous: bool = False
    # Every word that stands for this entity in facts (aliases the query did not spell
    # included), minus shared words the query attributes to another entity.
    terms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchResult:
    matched: tuple[EntityMatch, ...]
    # Entities whose only hits were shared terms that the query attributes to another entity.
    displaced: tuple[tuple[StoryEntity, str], ...] = ()
    notes: tuple[str, ...] = ()
    # term (casefolded) -> ids of matched entities it may stand for
    term_owners: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def entity_terms(self, entity_id: str) -> tuple[str, ...]:
        """All words that stand for a matched entity (shared terms only if it kept them)."""
        for item in self.matched:
            if item.entity.id == entity_id:
                return tuple(dict.fromkeys(item.hits))
        return ()


def entity_terms(entity: StoryEntity, character_names: Mapping[str, str]) -> tuple[str, ...]:
    terms = list(entity.terms())
    if entity.character_id is not None and entity.character_id in character_names:
        terms.append(character_names[entity.character_id])
    seen: dict[str, str] = {}
    for item in terms:
        if len(item.strip()) >= MIN_TERM_LENGTH:
            seen.setdefault(item.casefold(), item)
    return tuple(seen.values())


def match_entities(
    query: str,
    entities: Iterable[StoryEntity],
    character_names: Mapping[str, str] | None = None,
) -> MatchResult:
    names = character_names or {}
    folded_query = query.casefold()
    active = [item for item in entities if not item.archived]
    terms = {item.id: entity_terms(item, names) for item in active}
    hits = {
        item.id: tuple(term for term in terms[item.id] if term.casefold() in folded_query)
        for item in active
    }
    owners: dict[str, list[str]] = {}
    for item in active:
        for term in hits[item.id]:
            owners.setdefault(term.casefold(), []).append(item.id)
    shared = {term: ids for term, ids in owners.items() if len(ids) > 1}

    def unique_hits(entity_id: str) -> int:
        return sum(term.casefold() not in shared for term in hits[entity_id])

    matched: list[EntityMatch] = []
    displaced: list[tuple[StoryEntity, str]] = []
    notes: list[str] = []
    resolved: dict[str, tuple[str, ...]] = {}
    for term, ids in shared.items():
        scores = {entity_id: unique_hits(entity_id) for entity_id in ids}
        best = max(scores.values())
        winners = tuple(entity_id for entity_id in ids if scores[entity_id] == best)
        resolved[term] = winners if best > 0 else tuple(ids)
        label = next(t for t in hits[ids[0]] if t.casefold() == term)
        if best == 0 or len(winners) > 1:
            notes.append(f"“{label}”同名对应多个词条，按上下文无法区分，均作为候选并标注歧义")
        else:
            notes.append(f"“{label}”同名对应多个词条，按上下文取其中一项，其余视为同名异物")
    by_id = {item.id: item for item in active}
    for item in active:
        own = hits[item.id]
        if not own:
            continue
        kept = tuple(
            term
            for term in own
            if term.casefold() not in shared or item.id in resolved[term.casefold()]
        )
        if not kept:
            displaced.append((item, own[0]))
            continue
        shared_terms = tuple(term for term in kept if term.casefold() in shared)
        matched.append(
            EntityMatch(
                entity=by_id[item.id],
                hits=kept,
                shared=shared_terms,
                ambiguous=any(len(resolved[term.casefold()]) > 1 for term in shared_terms),
                terms=tuple(
                    term
                    for term in terms[item.id]
                    if term.casefold() not in shared or item.id in resolved[term.casefold()]
                ),
            )
        )
    term_owners = {term: tuple(resolved.get(term, ids)) for term, ids in owners.items()}
    return MatchResult(tuple(matched), tuple(displaced), tuple(notes), term_owners)


@dataclass(frozen=True, slots=True)
class FactMatch:
    score: int  # 2: linked to a matched term; 1: spells a matched word
    terms: tuple[str, ...]


def match_facts(
    facts: Iterable[tuple[str, str]],
    result: MatchResult,
    entities: Iterable[StoryEntity],
) -> dict[str, FactMatch]:
    """Which facts (id, searchable text) a match result points at, and why.

    A fact linked to a matched term always counts. A fact that only spells a word counts
    unless it is linked to a term the query attributes to a different thing (同名异物).
    """
    matched_ids = {item.entity.id for item in result.matched}
    linked: dict[str, set[str]] = {}
    for entity in entities:
        if entity.archived:
            continue
        for fact_id in entity.fact_ids:
            linked.setdefault(fact_id, set()).add(entity.id)
    words: list[tuple[str, str]] = []  # (word, entity id)
    for item in result.matched:
        for term in item.terms or item.hits:
            words.append((term, item.entity.id))
    out: dict[str, FactMatch] = {}
    for fact_id, text in facts:
        folded = text.casefold()
        owners = linked.get(fact_id, set())
        via_link = owners & matched_ids
        if via_link:
            terms = tuple(
                dict.fromkeys(term for term, owner in words if owner in via_link)
            ) or tuple(dict.fromkeys(term for term, _ in words))
            out[fact_id] = FactMatch(2, terms)
            continue
        spelled = tuple(
            dict.fromkeys(
                term
                for term, owner in words
                if term.casefold() in folded and (not owners or owner in owners)
            )
        )
        if spelled:
            out[fact_id] = FactMatch(1, spelled)
    return out
