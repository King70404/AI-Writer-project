"""Author-controlled method trials using frozen sources and the metered provider."""

import builtins
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from secrets import randbelow
from typing import Literal, Protocol, cast
from uuid import uuid4

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.ai_writing.errors import AIProviderUnavailable
from aiwebnovel.chapter_planning.service import ChapterPlanningService
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.usage.attribution import usage_attribution
from aiwebnovel.usage.budget import BudgetRefused, SendEstimate, input_tokens_upper, spend_view
from aiwebnovel.usage.budget_service import UsageBudgetService
from aiwebnovel.writing_studio.application.methods import (
    Annotation,
    Arm,
    Baseline,
    MethodTemplate,
    Rating,
    Score,
    Trial,
    annotate,
    claim,
    display,
    finish,
    messages,
    release_unsent,
    score,
    stamp,
    template_rule,
    unblind,
    validate_baseline,
)
from aiwebnovel.writing_studio.application.models import (
    WritingConflict,
    WritingConsentRequired,
    WritingInputInvalid,
    WritingNotFound,
    WritingRule,
    WritingRuleVersion,
)
from aiwebnovel.writing_studio.application.rule_selection import method_text, render_method
from aiwebnovel.writing_studio.application.service import WritingStudioService
from aiwebnovel.writing_studio.application.transfer import (
    LAYER_LABELS,
    as_writing_rule,
    clean_situation,
    match,
    normalize_key,
)
from aiwebnovel.writing_studio.application.validation import (
    GENRE_LIMIT,
    GOAL_LIMIT,
    STATUS_LABELS,
    TransferVariant,
    TrialFact,
    TrialNotApplicable,
    TrialSourceGenreMismatch,
    TrialSourceOverlap,
    TrialVariableInvalid,
    build_blocks,
    check_single_variable,
    clean_evidence,
    clean_text,
    level,
    only_method_differs,
    record_abstain,
    record_verdict,
    source_overlaps,
    status,
    trial_messages,
)


class MethodStore(Protocol):
    def create(self, trial: Trial) -> Trial: ...
    def get(self, project_id: str, trial_id: str) -> tuple[Trial, int]: ...
    def list_trials(self, project_id: str, chapter_id: str) -> tuple[tuple[Trial, int], ...]: ...
    def mutate(
        self,
        project_id: str,
        trial_id: str,
        expected_version: int,
        transition: Callable[[Trial], Trial],
    ) -> tuple[Trial, int]: ...
    def add_annotation(self, annotation_id: str, annotation: Annotation) -> None: ...
    def list_annotations(
        self, project_id: str, chapter_id: str
    ) -> tuple[dict[str, object], ...]: ...
    def add_template(self, template: MethodTemplate) -> None: ...
    def has_validation(self, project_id: str, rule_version_id: str, rule_index: int) -> bool: ...
    def list_templates(self) -> tuple[MethodTemplate, ...]: ...
    def get_template(self, template_id: str) -> MethodTemplate: ...
    def delete_template(self, template_id: str) -> None: ...
    def list_by_method(self, project_id: str, method_id: str) -> tuple[tuple[Trial, int], ...]: ...


class MethodVersions(Protocol):
    """The P3-03 store: confirmed, immutable method versions and the method's status."""

    def get(self, project_id: str, method_id: str) -> dict[str, object]: ...
    def version(self, project_id: str, version_id: str) -> tuple[dict[str, object], str]: ...


Guard = Callable[[tuple[GenerationMessage, ...]], None]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _arm_messages(trial: Trial, arm: Arm) -> tuple[GenerationMessage, ...]:
    if trial.variant is None:
        return messages(trial.baseline, arm)
    validate_baseline(trial.baseline)
    block = trial.variant.block_with if arm == "with" else trial.variant.block_without
    return trial_messages(
        trial.baseline.scene,
        trial.baseline.plan,
        trial.baseline.manuscript,
        block,
        trial.variant.layer,
    )


def _bound(trial: Trial) -> tuple[GenerationMessage, ...]:
    """The longer arm bounds both slots so an estimate never reveals the assignment."""
    if trial.variant is None:
        return messages(trial.baseline, "with")
    return max(
        (_arm_messages(trial, "with"), _arm_messages(trial, "without")),
        key=lambda items: sum(len(item.content) for item in items),
    )


def _scene_id(trial: Trial) -> str:
    try:
        return str(json.loads(trial.baseline.scene).get("id", "")) or "unknown"
    except (ValueError, AttributeError):
        return "unknown"


def _projection(fields: dict[str, object]) -> WritingRule:
    """Display-only projection of a method version onto the legacy rule shape."""
    rule = as_writing_rule(fields)
    return WritingRule(
        rule.name[:80],
        rule.instruction[:1000],
        rule.applies_to[:200] or "-",
        (),
        rule.excludes[:200],
    )


def _slot(trial: Trial, slot: Literal["A", "B"]) -> Arm:
    if slot not in ("A", "B"):
        raise WritingInputInvalid
    mapping = trial.a_is_with if trial.send_a_is_with is None else trial.send_a_is_with
    return "with" if (slot == "A") == mapping else "without"


def _view(trial: Trial, version: int) -> dict[str, object]:
    preview = (
        method_text([render_method(trial.baseline.rule)])
        if trial.variant is None
        else trial.variant.block_with
    )
    return {
        **display(trial),
        "version": version,
        "chapter_id": trial.baseline.chapter_id,
        "manuscript_revision_id": trial.baseline.manuscript_revision_id,
        "plan_revision_id": trial.baseline.plan_revision_id,
        "rule_version_id": trial.baseline.rule_version_id,
        "rule_index": trial.baseline.rule_index,
        "scene": trial.baseline.scene,
        "plan": trial.baseline.plan,
        "manuscript": trial.baseline.manuscript,
        "method": trial.baseline.rule.instruction,
        "method_preview": preview,
        "model": None if trial.model_snapshot is None else trial.model_snapshot.model,
        "base_url": None if trial.model_snapshot is None else trial.model_snapshot.base_url,
        "model_name": None if trial.model_snapshot is None else trial.model_snapshot.name,
        "model_kind": None if trial.model_snapshot is None else trial.model_snapshot.kind,
    }


class MethodService:
    def __init__(
        self,
        store: MethodStore,
        structure: NovelStructureQueryService,
        planning: ChapterPlanningService,
        writing: WritingStudioService,
        provider: WorkflowProvider,
        model_reader: Callable[[str | None], ModelSnapshot],
        budgets: UsageBudgetService,
    ) -> None:
        self._store = store
        self._structure = structure
        self._planning = planning
        self._writing = writing
        self._provider = provider
        self._models = model_reader
        self._budgets = budgets
        self._versions: MethodVersions | None = None
        self._guard: Guard | None = None

    def attach_transfer(self, versions: MethodVersions, guard: Guard | None) -> None:
        """P3-04: validate transferable methods with the same trial machinery."""
        self._versions = versions
        self._guard = guard

    def prepare(
        self,
        project_id: str,
        chapter_id: str,
        *,
        manuscript_revision_id: str,
        plan_revision_id: str,
        rule_version_id: str,
        rule_index: int,
        scene_id: str,
        profile_id: str,
    ) -> dict[str, object]:
        manuscript = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        plan = self._planning.get(chapter_id)
        if manuscript.project_id != project_id or plan is None or plan.project_id != project_id:
            raise WritingNotFound
        if (
            manuscript.current_revision_id != manuscript_revision_id
            or plan.revision_id != plan_revision_id
        ):
            raise WritingConflict
        versions = self._writing.get_rules(project_id, (rule_version_id,))
        if type(rule_index) is not int or not 0 <= rule_index < len(versions[0].rules):
            raise WritingInputInvalid
        scene = next((item for item in plan.scenes if item.id == scene_id), None)
        if scene is None:
            raise WritingInputInvalid
        baseline = validate_baseline(
            Baseline(
                project_id,
                chapter_id,
                manuscript_revision_id,
                plan_revision_id,
                rule_version_id,
                scene.model_dump_json(),
                manuscript.content,
                plan.prompt_document(),
                versions[0].rules[rule_index],
                rule_index,
            )
        )
        # Assign the method to a private pair, then independently permute the
        # request slots and the reading slots. Persist both derived mappings.
        first_uses_rule = bool(randbelow(2))
        send_a_first = bool(randbelow(2))
        show_a_first = bool(randbelow(2))
        trial = Trial(
            str(uuid4()),
            baseline,
            show_a_first == first_uses_rule,
            self._models(profile_id),
            send_a_is_with=send_a_first == first_uses_rule,
            common_reservation=True,
        )
        self._store.create(trial)
        return _view(trial, 1)

    def get(self, project_id: str, trial_id: str) -> dict[str, object]:
        trial, version = self._store.get(project_id, trial_id)
        return self._transfer_view(project_id, trial, version)

    def list(self, project_id: str, chapter_id: str) -> list[dict[str, object]]:
        manuscript = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        if manuscript.project_id != project_id:
            raise WritingNotFound
        return [
            _view(trial, version)
            for trial, version in self._store.list_trials(project_id, chapter_id)
        ]

    def estimate(self, project_id: str, trial_id: str, slot: Literal["A", "B"]) -> SendEstimate:
        trial, _ = self._store.get(project_id, trial_id)
        if trial.model_snapshot is None:
            raise WritingConflict
        _slot(trial, slot)
        # The rule-bearing arm is the longer bound for both slots. Returning the
        # exact two sizes would disclose the blind assignment before scoring.
        return self._budgets.estimate(
            chapter_id=trial.baseline.chapter_id,
            project_id=project_id,
            task_id=trial.id,
            profile_id=trial.model_snapshot.id,
            messages=_bound(trial),
        )

    def send(
        self,
        project_id: str,
        trial_id: str,
        *,
        slot: Literal["A", "B"],
        expected_version: int,
        cloud_consent: bool,
    ) -> dict[str, object]:
        trial, version = self._store.get(project_id, trial_id)
        if version != expected_version or trial.model_snapshot is None:
            raise WritingConflict
        if trial.model_snapshot.kind == "cloud" and not cloud_consent:
            raise WritingConsentRequired
        model_snapshot = trial.model_snapshot
        arm = _slot(trial, slot)
        prior_slot = trial.first_slot
        trial, version = self._store.mutate(
            project_id,
            trial_id,
            version,
            lambda current: stamp(
                replace(claim(current, arm), first_slot=current.first_slot or slot),
                arm,
                started_at=_now(),
            ),
        )
        try:
            with usage_attribution(
                "method_trial",
                trial.id,
                project_id=project_id,
                chapter_id=trial.baseline.chapter_id,
                input_upper=input_tokens_upper(_bound(trial)),
            ):
                generated = self._provider(
                    model_snapshot.id,
                    _arm_messages(trial, arm),
                    12000,
                    model_snapshot,
                )
            trial, version = self._store.mutate(
                project_id,
                trial_id,
                version,
                lambda current: stamp(
                    finish(current, arm, text=generated.text, error=None),
                    arm,
                    finished_at=_now(),
                ),
            )
            return self._transfer_view(project_id, trial, version)
        except BudgetRefused:
            self._store.mutate(
                project_id,
                trial_id,
                version,
                lambda current: stamp(
                    replace(release_unsent(current, arm), first_slot=prior_slot),
                    arm,
                    started_at=None,
                ),
            )
            raise
        except Exception as error:
            code = (
                type(error).__name__ if isinstance(error, DomainError) else "AIProviderUnavailable"
            )
            self._store.mutate(
                project_id,
                trial_id,
                version,
                lambda current: stamp(
                    finish(current, arm, text=None, error=code), arm, finished_at=_now()
                ),
            )
            if isinstance(error, DomainError):
                raise
            raise AIProviderUnavailable from None

    def unblind(
        self, project_id: str, trial_id: str, *, expected_version: int, confirmed: bool
    ) -> dict[str, object]:
        if not confirmed:
            raise WritingInputInvalid
        trial, version = self._store.mutate(
            project_id, trial_id, expected_version, lambda current: unblind(current, _now())
        )
        return self._transfer_view(project_id, trial, version)

    def rate(
        self, project_id: str, trial_id: str, *, expected_version: int, a: Score, b: Score
    ) -> dict[str, object]:
        trial, version = self._store.mutate(
            project_id, trial_id, expected_version, lambda current: score(current, a, b)
        )
        return _view(trial, version)

    def annotate(
        self,
        project_id: str,
        chapter_id: str,
        *,
        manuscript_revision_id: str,
        rule_version_id: str,
        rule_index: int,
        start: int,
        end: int,
        judgment: Rating,
        reason: str,
    ) -> str:
        manuscript = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        if manuscript.project_id != project_id:
            raise WritingNotFound
        if manuscript.current_revision_id != manuscript_revision_id:
            raise WritingConflict
        versions = self._writing.get_rules(project_id, (rule_version_id,))
        if type(rule_index) is not int or not 0 <= rule_index < len(versions[0].rules):
            raise WritingInputInvalid
        baseline = Baseline(
            project_id,
            chapter_id,
            manuscript_revision_id,
            "manual",
            rule_version_id,
            "manual",
            manuscript.content,
            "",
            versions[0].rules[rule_index],
            rule_index,
        )
        record = annotate(baseline, start, end, judgment, reason, rule_index)
        annotation_id = str(uuid4())
        self._store.add_annotation(annotation_id, record)
        return annotation_id

    def annotations(self, project_id: str, chapter_id: str) -> tuple[dict[str, object], ...]:
        manuscript = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        if manuscript.project_id != project_id:
            raise WritingNotFound
        return self._store.list_annotations(project_id, chapter_id)

    def create_template(
        self,
        project_id: str,
        *,
        source_rule_version_id: str,
        source_rule_index: int,
        name: str,
        instruction: str,
        applies_to: str,
        excludes: str,
        scene_tags: tuple[str, ...],
        priority: int,
        confirmed: bool,
    ) -> MethodTemplate:
        versions = self._writing.get_rules(project_id, (source_rule_version_id,))
        if not 0 <= source_rule_index < len(versions[0].rules):
            raise WritingInputInvalid
        if not self._store.has_validation(project_id, source_rule_version_id, source_rule_index):
            raise WritingConflict
        template = MethodTemplate(
            str(uuid4()),
            project_id,
            source_rule_version_id,
            name,
            instruction,
            applies_to,
            excludes,
            scene_tags,
            priority,
            source_rule_index,
        )
        template_rule(template, confirmed=confirmed)
        self._store.add_template(template)
        return template

    def templates(self, project_id: str) -> tuple[MethodTemplate, ...]:
        self._writing.list_rules(project_id)
        return self._store.list_templates()

    def delete_template(self, project_id: str, template_id: str) -> None:
        self._writing.list_rules(project_id)
        self._store.delete_template(template_id)

    def copy_template(
        self, project_id: str, template_id: str, *, confirmed: bool
    ) -> WritingRuleVersion:
        template = self._store.get_template(template_id)
        rule = template_rule(template, confirmed=confirmed)
        return self._writing.save_rules(
            project_id,
            title=template.name,
            reference_id=None,
            rules=(rule,),
            confirmed=True,
            template_source_id=template.id,
            template_source_rule_version_id=template.source_rule_version_id,
            template_source_rule_index=template.source_rule_index,
        )

    # ================================================================== P3-04

    def _require_transfer(self) -> MethodVersions:
        if self._versions is None:
            raise WritingNotFound
        return self._versions

    def _version(self, project_id: str, method_id: str, version_id: str) -> dict[str, object]:
        versions = self._require_transfer()
        from aiwebnovel.writing_studio.application.transfer import MethodNotFound

        try:
            version, state = versions.version(project_id, version_id)
        except MethodNotFound:
            raise WritingNotFound from None
        if version["method_id"] != method_id:
            raise TrialVariableInvalid
        if state != "active":
            # Same rule as formal generation: only an active method can be used.
            raise WritingConflict
        return version

    def prepare_transfer(
        self,
        project_id: str,
        method_id: str,
        *,
        chapter_id: str,
        manuscript_revision_id: str,
        plan_revision_id: str,
        scene_id: str,
        profile_id: str,
        mode: str,
        with_version_id: str,
        without_version_id: str | None,
        purpose: str,
        goal: str,
        genre: str,
        source_genre: str,
        features: builtins.list[str],
        layer: str = "drafting",
    ) -> dict[str, object]:
        """Freeze one baseline and vary only the method (present/absent or two versions)."""
        if purpose not in ("transfer", "counterexample"):
            raise WritingInputInvalid
        goal = clean_text(goal, GOAL_LIMIT, minimum=2)
        genre = clean_text(genre, GENRE_LIMIT)
        source_genre = clean_text(source_genre, GENRE_LIMIT)
        versions = self._require_transfer()
        from aiwebnovel.writing_studio.application.transfer import MethodNotFound

        try:
            method = versions.get(project_id, method_id)
        except MethodNotFound:
            raise WritingNotFound from None
        if method["status"] != "active":
            raise WritingConflict
        with_version = self._version(project_id, method_id, with_version_id)
        without_version = (
            None
            if without_version_id is None
            else self._version(project_id, method_id, without_version_id)
        )
        check_single_variable(method_id, with_version, without_version, mode)
        for trial, _ in self._store.list_by_method(project_id, method_id):
            assert trial.variant is not None
            if normalize_key(trial.variant.source_genre) != normalize_key(source_genre):
                raise TrialSourceGenreMismatch(trial.variant.source_genre)
        situation = clean_situation(layer, features)
        with_fields: dict[str, object] = with_version["fields"]  # type: ignore[assignment]
        without_fields: dict[str, object] | None = (
            None if without_version is None else without_version["fields"]  # type: ignore[assignment]
        )
        fits, reason = match(with_fields, situation)
        without_reason = "" if without_fields is None else match(without_fields, situation)[1]
        layers: builtins.list[str] = with_fields["layers"]  # type: ignore[assignment]
        if layer not in layers or (
            without_fields is not None
            and layer not in cast(builtins.list[str], without_fields["layers"])
        ):
            raise TrialNotApplicable(reason)
        if purpose == "transfer":
            if not fits or (without_fields is not None and not match(without_fields, situation)[0]):
                raise TrialNotApplicable(reason if not fits else without_reason)
        else:
            present = {normalize_key(item) for item in situation.features}
            disable: builtins.list[dict[str, str]] = with_fields["disable_conditions"]  # type: ignore[assignment]
            if not any(normalize_key(item["key"]) in present for item in disable):
                # A counterexample must be a scene where the method should not apply.
                raise TrialNotApplicable("反例场景须触发该方法的至少一个禁用条件")

        manuscript = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        plan = self._planning.get(chapter_id)
        if manuscript.project_id != project_id or plan is None or plan.project_id != project_id:
            raise WritingNotFound
        if (
            manuscript.current_revision_id != manuscript_revision_id
            or plan.revision_id != plan_revision_id
        ):
            raise WritingConflict
        scene = next((item for item in plan.scenes if item.id == scene_id), None)
        if scene is None:
            raise WritingInputInvalid
        scene_text = scene.model_dump_json()
        plan_text = plan.prompt_document()
        overlaps = [
            *source_overlaps(with_fields, (scene_text, plan_text, manuscript.content)),
            *(
                []
                if without_fields is None
                else source_overlaps(without_fields, (scene_text, plan_text, manuscript.content))
            ),
        ]
        if overlaps:
            raise TrialSourceOverlap(overlaps)
        block_with, block_without = build_blocks(
            with_fields, reason, without_fields, without_reason
        )
        baseline = validate_baseline(
            Baseline(
                project_id,
                chapter_id,
                manuscript_revision_id,
                plan_revision_id,
                with_version_id,
                scene_text,
                manuscript.content,
                plan_text,
                _projection(with_fields),
                0,
            )
        )
        if layer == "review" and not manuscript.content.strip():
            raise WritingInputInvalid
        variant = TransferVariant(
            layer=layer,
            method_id=method_id,
            mode=mode,  # type: ignore[arg-type]
            with_version_id=with_version_id,
            with_number=int(with_version["number"]),  # type: ignore[call-overload]
            without_version_id=without_version_id,
            without_number=None if without_version is None else int(without_version["number"]),  # type: ignore[call-overload]
            purpose=purpose,  # type: ignore[arg-type]
            goal=goal,
            genre=genre,
            source_genre=source_genre,
            features=situation.features,
            match_reason=reason,
            without_match_reason=without_reason,
            block_with=block_with,
            block_without=block_without,
            created_at=_now(),
        )
        draft = Trial("probe", baseline, True, variant=variant)
        with_messages = _arm_messages(draft, "with")
        without_messages = _arm_messages(draft, "without")
        if not only_method_differs(with_messages, without_messages):
            raise TrialVariableInvalid
        if self._guard is not None:
            # P3-01 boundary on the exact method part; the gateway checks again on send.
            for block in (block_with, block_without):
                if block:
                    self._guard((GenerationMessage("user", block),))
        first_uses_rule = bool(randbelow(2))
        send_a_first = bool(randbelow(2))
        show_a_first = bool(randbelow(2))
        trial = Trial(
            str(uuid4()),
            baseline,
            show_a_first == first_uses_rule,
            self._models(profile_id),
            send_a_is_with=send_a_first == first_uses_rule,
            common_reservation=True,
            variant=variant,
        )
        self._store.create(trial)
        return self._transfer_view(project_id, trial, 1)

    def _currency(self, project_id: str, trial: Trial) -> str | None:
        try:
            view = self._budgets.budget_view(project_id)
            if view.currency:
                return view.currency
            if trial.model_snapshot is None:
                return None
            state = self._budgets.price_state(trial.model_snapshot.id)
            return None if state.current is None else state.current.currency
        except DomainError:
            return None

    def _cost(self, project_id: str, trial: Trial) -> dict[str, object] | None:
        """Spend of this trial read from the usage ledger (the only authority on cost)."""
        currency = self._currency(project_id, trial)
        try:
            spend, unsettled = self._budgets.task_spend(project_id, [trial.id], currency)
        except DomainError:
            return None
        return {**spend_view(spend, currency).model_dump(), "unsettled": unsettled}

    def _transfer_view(self, project_id: str, trial: Trial, version: int) -> dict[str, object]:
        view = _view(trial, version)
        if trial.variant is not None:
            view["cost"] = self._cost(project_id, trial)
        return view

    def list_for_method(self, project_id: str, method_id: str) -> builtins.list[dict[str, object]]:
        versions = self._require_transfer()
        from aiwebnovel.writing_studio.application.transfer import MethodNotFound

        try:
            versions.get(project_id, method_id)
        except MethodNotFound:
            raise WritingNotFound from None
        return [
            self._transfer_view(project_id, trial, version)
            for trial, version in self._store.list_by_method(project_id, method_id)
        ]

    def verdict(
        self,
        project_id: str,
        trial_id: str,
        *,
        expected_version: int,
        choice: str,
        reason: str,
        evidence: builtins.list[dict[str, object]],
    ) -> dict[str, object]:
        def transition(current: Trial) -> Trial:
            variant = current.variant
            if (
                variant is None
                or current.unblinded
                or current.without.status != "completed"
                or current.with_rule.status != "completed"
            ):
                raise WritingConflict
            a, b = (
                (current.with_rule, current.without)
                if current.a_is_with
                else (current.without, current.with_rule)
            )
            quotes = clean_evidence(evidence, {"A": a.text, "B": b.text})
            return replace(
                current,
                variant=record_verdict(
                    variant,
                    a_is_with=current.a_is_with,
                    choice=choice,
                    reason=reason,
                    evidence=quotes,
                    at=_now(),
                ),
            )

        trial, version = self._store.mutate(project_id, trial_id, expected_version, transition)
        return self._transfer_view(project_id, trial, version)

    def abstain(
        self, project_id: str, trial_id: str, *, expected_version: int, reason: str
    ) -> dict[str, object]:
        def transition(current: Trial) -> Trial:
            if current.variant is None or "running" in (
                current.without.status,
                current.with_rule.status,
            ):
                raise WritingConflict
            return replace(
                current, variant=record_abstain(current.variant, reason=reason, at=_now())
            )

        trial, version = self._store.mutate(project_id, trial_id, expected_version, transition)
        return self._transfer_view(project_id, trial, version)

    def report(self, project_id: str, method_id: str) -> dict[str, object]:
        """Evidence levels per confirmed version, from every retained trial of the method.

        Read-only: a report never changes the method's status or version, so a single win
        cannot upgrade anything.
        """
        versions = self._require_transfer()
        from aiwebnovel.writing_studio.application.transfer import MethodNotFound

        try:
            method = versions.get(project_id, method_id)
        except MethodNotFound:
            raise WritingNotFound from None
        trials = self._store.list_by_method(project_id, method_id)
        facts_by_version: dict[str, builtins.list[TrialFact]] = {}
        rows = []
        for trial, _ in trials:
            variant = trial.variant
            assert variant is not None
            state = status(variant, trial.without.status, trial.with_rule.status, trial.unblinded)
            verdict = variant.verdict
            fact = TrialFact(
                id=trial.id,
                chapter_id=trial.baseline.chapter_id,
                scene_key=f"{trial.baseline.chapter_id}:{_scene_id(trial)}",
                purpose=variant.purpose,
                mode=variant.mode,
                genre=variant.genre,
                genre_changed=variant.genre_changed,
                status=state,
                outcome=None if verdict is None else str(verdict["outcome"]),
                created_at=variant.created_at,
                with_number=variant.with_number,
                without_number=variant.without_number,
            )
            facts_by_version.setdefault(variant.layer + ":" + variant.with_version_id, []).append(
                fact
            )
            rows.append(
                {
                    "id": trial.id,
                    "created_at": variant.created_at,
                    "chapter_id": fact.chapter_id,
                    "scene_key": fact.scene_key,
                    "layer": variant.layer,
                    "purpose": fact.purpose,
                    "mode": fact.mode,
                    "with_number": fact.with_number,
                    "without_number": fact.without_number,
                    "goal": variant.goal,
                    "genre": fact.genre,
                    "genre_changed": fact.genre_changed,
                    "status": state,
                    "status_label": STATUS_LABELS[state],
                    "outcome": fact.outcome,
                    "counted": fact.outcome is not None,
                    "verdict_at": None if verdict is None else verdict["at"],
                    "cost": self._cost(project_id, trial),
                }
            )
        method_versions: builtins.list[dict[str, object]] = method["versions"]  # type: ignore[assignment]
        per_version = [
            {
                "version_id": item["id"],
                "number": item["number"],
                "name": item["fields"]["name"],  # type: ignore[index]
                "layer": trial_layer,
                **level(facts_by_version.get(trial_layer + ":" + str(item["id"]), [])),
            }
            for item in method_versions
            for trial_layer in LAYER_LABELS
            if trial_layer in cast(dict[str, builtins.list[str]], item["fields"])["layers"]
            and (
                trial_layer == "drafting" or trial_layer + ":" + str(item["id"]) in facts_by_version
            )
        ]
        currency = None if not trials else self._currency(project_id, trials[0][0])
        try:
            spend, unsettled = self._budgets.task_spend(
                project_id, [trial.id for trial, _ in trials], currency
            )
            total: dict[str, object] | None = {
                **spend_view(spend, currency).model_dump(),
                "unsettled": unsettled,
            }
        except DomainError:
            total = None
        return {
            "method_id": method_id,
            "status": method["status"],
            "current_number": method["current_number"],
            "layer": "、".join(
                dict.fromkeys(LAYER_LABELS[str(row["layer"])] for row in per_version)
            ),
            "versions": per_version,
            "trials": rows,
            "total_cost": total,
            "auto_upgrade": False,
            "note": "报告只汇总已保留的试验(含失败、弃权与已揭晓)，不改变方法状态或版本,"
            "只有盲评判定计入证据。",
        }
