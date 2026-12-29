"""Provider-independent interfaces and the versioned default Studio rubric."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any, Callable, Protocol
from urllib.request import Request, urlopen

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import StudioRubricCriterion, StudioRubricVersion


DEFAULT_RUBRIC_NAME = "Project Studio Project Mentorship"
DEFAULT_RUBRIC_VERSION = 1
ADAPTIVE_RUBRIC_RULESET = "context-v1"

DEFAULT_CRITERIA = (
    ("problem_clarity", "Problem identification and clarity", "Defines the problem, intended users, scope and relevance with evidence appropriate to the student's academic level.", Decimal("0.1250")),
    ("objectives_success", "Objectives and success criteria", "States measurable objectives and explains how success can be evaluated within the project's constraints.", Decimal("0.1250")),
    ("innovation_originality", "Innovation and originality", "Explains what is distinctive in the proposed approach without overstating novelty when comparison evidence is absent.", Decimal("0.1250")),
    ("technical_implementation", "Technical approach and implementation evidence", "Describes a coherent technical approach and supports implementation claims with supplied project evidence.", Decimal("0.1250")),
    ("feasibility_constraints", "Feasibility and constraints", "Considers resources, risks, limitations, timeline and context relevant to the project type and academic level.", Decimal("0.1250")),
    ("problem_solving", "Problem-solving approach", "Shows a reasoned process for investigating the problem, choosing a solution and responding to trade-offs.", Decimal("0.1250")),
    ("usability_user_fit", "Usability and intended-user fit", "Connects design and evaluation choices to the intended users and available usability evidence.", Decimal("0.1250")),
    ("documentation_completeness", "Documentation and project completeness", "Provides clear, sufficiently complete documentation for the project's stated scope and academic level.", Decimal("0.1250")),
)

ACADEMIC_EXPECTATIONS = {
    "high_school": "Use accessible language and focus on a clearly explained problem, achievable objectives, a safe and understandable approach, and basic evidence. Do not require university-level research or professional-grade implementation.",
    "undergraduate_year_1": "Emphasize foundational understanding, a bounded scope, clear objectives, basic technical reasoning, and evidence of learning. Do not assume advanced research methods.",
    "undergraduate_year_2": "Expect growing technical independence, a justified approach, attention to constraints, and simple evaluation evidence proportionate to the project.",
    "undergraduate_year_3": "Expect integrated technical reasoning, justified trade-offs, stronger implementation evidence, and a more deliberate evaluation plan.",
    "undergraduate_year_4": "Expect capstone-level synthesis, independent decision-making, robust implementation evidence, and evaluation appropriate to the claimed outcomes.",
    "masters": "Expect advanced domain engagement, critical justification of methods, carefully bounded claims, and rigorous evaluation proportionate to the project type. Do not assume a research thesis unless the context says so.",
    "phd": "Expect research-level framing, methodological rigor and a defensible contribution only where the project type and supplied evidence support those expectations. Never infer novelty or scholarly validation from missing evidence.",
}

ACADEMIC_RUBRIC_WEIGHTS = {
    "high_school": {
        "problem_clarity": Decimal("0.1800"), "objectives_success": Decimal("0.1600"),
        "innovation_originality": Decimal("0.0800"), "technical_implementation": Decimal("0.0800"),
        "feasibility_constraints": Decimal("0.1600"), "problem_solving": Decimal("0.1400"),
        "usability_user_fit": Decimal("0.0800"), "documentation_completeness": Decimal("0.1200"),
    },
    "undergraduate_year_1": {
        "problem_clarity": Decimal("0.1600"), "objectives_success": Decimal("0.1500"),
        "innovation_originality": Decimal("0.0900"), "technical_implementation": Decimal("0.1000"),
        "feasibility_constraints": Decimal("0.1400"), "problem_solving": Decimal("0.1400"),
        "usability_user_fit": Decimal("0.1000"), "documentation_completeness": Decimal("0.1200"),
    },
    "undergraduate_year_2": {
        "problem_clarity": Decimal("0.1400"), "objectives_success": Decimal("0.1400"),
        "innovation_originality": Decimal("0.1000"), "technical_implementation": Decimal("0.1200"),
        "feasibility_constraints": Decimal("0.1300"), "problem_solving": Decimal("0.1400"),
        "usability_user_fit": Decimal("0.1100"), "documentation_completeness": Decimal("0.1200"),
    },
    "undergraduate_year_3": {
        "problem_clarity": Decimal("0.1200"), "objectives_success": Decimal("0.1200"),
        "innovation_originality": Decimal("0.1000"), "technical_implementation": Decimal("0.1600"),
        "feasibility_constraints": Decimal("0.1100"), "problem_solving": Decimal("0.1500"),
        "usability_user_fit": Decimal("0.1200"), "documentation_completeness": Decimal("0.1200"),
    },
    "undergraduate_year_4": {
        "problem_clarity": Decimal("0.1100"), "objectives_success": Decimal("0.1100"),
        "innovation_originality": Decimal("0.1100"), "technical_implementation": Decimal("0.1800"),
        "feasibility_constraints": Decimal("0.1000"), "problem_solving": Decimal("0.1500"),
        "usability_user_fit": Decimal("0.1200"), "documentation_completeness": Decimal("0.1100"),
    },
    "masters": {
        "problem_clarity": Decimal("0.1000"), "objectives_success": Decimal("0.1000"),
        "innovation_originality": Decimal("0.1200"), "technical_implementation": Decimal("0.1800"),
        "feasibility_constraints": Decimal("0.0900"), "problem_solving": Decimal("0.1500"),
        "usability_user_fit": Decimal("0.1200"), "documentation_completeness": Decimal("0.1400"),
    },
    "phd": {
        "problem_clarity": Decimal("0.0800"), "objectives_success": Decimal("0.0800"),
        "innovation_originality": Decimal("0.1600"), "technical_implementation": Decimal("0.1700"),
        "feasibility_constraints": Decimal("0.0800"), "problem_solving": Decimal("0.1700"),
        "usability_user_fit": Decimal("0.1000"), "documentation_completeness": Decimal("0.1600"),
    },
}

CORE_CONTEXT_CRITERIA = (
    "problem_clarity", "objectives_success", "feasibility_constraints",
    "problem_solving", "documentation_completeness",
)
NON_IMPLEMENTATION_TYPES = (
    "literature review", "reflective essay", "reflection", "annotated bibliography",
    "policy brief", "narrative analysis", "case report",
)
TECHNICAL_SIGNALS = (
    "software", "app", "application", "prototype", "implementation", "technical",
    "engineering", "hardware", "algorithm", "model", "device", "system", "product",
    "data pipeline", "data science", "computer science", "informatics", "simulation", "tool",
)
USER_FACING_SIGNALS = (
    "user", "learner", "student", "patient", "participant", "community", "client",
    "customer", "audience", "accessibility", "usability", "interface", "service",
    "field team", "stakeholder", "operator", "teacher", "farmer",
)
DOMAIN_CONSTRAINT_SIGNALS = (
    "health", "medical", "clinical", "environment", "agriculture", "energy",
    "public policy", "transportation", "finance", "education",
)


def _normalized_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.casefold()
    return json.dumps(value, ensure_ascii=False, sort_keys=True).casefold()


def adapt_contextual_criteria(project_context: dict[str, Any], source_criteria: list[StudioRubricCriterion]):
    """Select relevant approved criteria and derive normalized, context-aware weights."""
    by_key = {criterion.key: criterion for criterion in source_criteria}
    project_type = _normalized_text(project_context.get("project_type"))
    academic_level = project_context.get("academic_level")
    missing_project_type = not project_type.strip()
    non_implementation = any(term in project_type for term in NON_IMPLEMENTATION_TYPES)
    full_context = " ".join(_normalized_text(project_context.get(key)) for key in (
        "title", "category", "domain", "project_type", "problem_statement", "objectives",
        "proposed_solution", "constraints", "evaluation_expectations", "additional_context",
        "technical_approach",
    ))
    technical_relevant = (
        missing_project_type
        or (not non_implementation and (
            bool(_normalized_text(project_context.get("technical_approach")).strip())
            or any(term in full_context for term in TECHNICAL_SIGNALS)
        ))
    )
    domain_text = _normalized_text(project_context.get("domain"))
    domain_has_external_constraints = any(term in domain_text for term in DOMAIN_CONSTRAINT_SIGNALS)
    user_relevant = any(term in full_context for term in USER_FACING_SIGNALS)
    explicit_originality = any(term in full_context for term in ("original", "novel", "innovation", "new approach"))
    include_innovation = missing_project_type or not non_implementation or explicit_originality

    selected_keys = [key for key in CORE_CONTEXT_CRITERIA if key in by_key]
    if include_innovation and "innovation_originality" in by_key:
        selected_keys.append("innovation_originality")
    if technical_relevant and "technical_implementation" in by_key:
        selected_keys.append("technical_implementation")
    if user_relevant and "usability_user_fit" in by_key:
        selected_keys.append("usability_user_fit")
    # Preserve additional criteria in configurable rubrics; the approved default's
    # context-sensitive criteria are handled explicitly above.
    known = set(CORE_CONTEXT_CRITERIA) | {
        "innovation_originality", "technical_implementation", "usability_user_fit"
    }
    selected_keys.extend(key for key in by_key if key not in known)
    if not selected_keys:
        raise ValueError("The selected rubric contains no criteria applicable to this project context.")

    base_weights = ACADEMIC_RUBRIC_WEIGHTS.get(academic_level, {})
    weights = {}
    for key in selected_keys:
        criterion = by_key[key]
        base = base_weights.get(key, Decimal(criterion.weight))
        multiplier = Decimal("1")
        if key == "objectives_success" and project_context.get("objectives"):
            multiplier *= Decimal("1.05")
        if key == "objectives_success" and project_context.get("evaluation_expectations"):
            multiplier *= Decimal("1.10")
        if key == "feasibility_constraints" and project_context.get("constraints"):
            multiplier *= Decimal("1.12")
        if key == "feasibility_constraints" and domain_has_external_constraints:
            multiplier *= Decimal("1.08")
        if key == "problem_solving" and project_context.get("evaluation_expectations"):
            multiplier *= Decimal("1.05")
        if key == "technical_implementation" and project_context.get("technical_approach"):
            multiplier *= Decimal("1.15")
        if key == "usability_user_fit" and user_relevant:
            multiplier *= Decimal("1.15")
        if key == "innovation_originality" and any(term in full_context for term in ("research", "design", "innovation")):
            multiplier *= Decimal("1.10")
        weights[key] = base * multiplier

    denominator = sum(weights.values(), Decimal("0"))
    normalized = {
        key: (weight / denominator).quantize(Decimal("0.0001"))
        for key, weight in weights.items()
    }
    largest = max(weights, key=weights.get)
    normalized[largest] += Decimal("1.0000") - sum(normalized.values(), Decimal("0"))
    if any(weight <= 0 or weight > 1 for weight in normalized.values()) or sum(
        normalized.values(), Decimal("0")
    ) != Decimal("1.0000"):
        raise ValueError("Contextual rubric weights could not be normalized safely.")

    notes = [
        f"Criteria and weights use academic calibration '{academic_level or 'unspecified'}'.",
        "Only criteria relevant to the captured domain, project type and stated context are included.",
    ]
    if not project_context.get("constraints"):
        notes.append("No constraints were supplied; do not infer constraints or penalize unstated limitations.")
    if not project_context.get("evaluation_expectations"):
        notes.append("No evaluation expectations were supplied; do not assume a required test method.")
    if project_context.get("domain"):
        notes.append(f"Interpret feasibility and evidence in the supplied domain: {project_context['domain']}.")
    if "technical_implementation" not in selected_keys:
        notes.append("The project type does not establish an implementation requirement; do not require build evidence.")
    if "usability_user_fit" not in selected_keys:
        notes.append("No user-facing goal is established by the supplied context; do not infer one.")
    return [by_key[key] for key in selected_keys], normalized, " ".join(notes)


def ensure_contextual_studio_rubric(
    db: Session,
    source_rubric: StudioRubricVersion,
    project_context: dict[str, Any],
):
    source_criteria = (
        db.query(StudioRubricCriterion)
        .filter(StudioRubricCriterion.rubric_version_id == source_rubric.id)
        .order_by(StudioRubricCriterion.display_order)
        .all()
    )
    selected, weights, notes = adapt_contextual_criteria(project_context, source_criteria)
    identity = {
        "ruleset": ADAPTIVE_RUBRIC_RULESET,
        "source_rubric_id": source_rubric.id,
        "title": project_context.get("title"),
        "category": project_context.get("category"),
        "academic_level": project_context.get("academic_level"),
        "academic_period": project_context.get("academic_period"),
        "domain": project_context.get("domain"),
        "project_type": project_context.get("project_type"),
        "problem_statement": project_context.get("problem_statement"),
        "objectives": project_context.get("objectives"),
        "proposed_solution": project_context.get("proposed_solution"),
        "constraints": project_context.get("constraints"),
        "evaluation_expectations": project_context.get("evaluation_expectations"),
        "additional_context": project_context.get("additional_context"),
        "technical_approach": project_context.get("technical_approach"),
        "selected": [(criterion.key, str(weights[criterion.key])) for criterion in selected],
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:20]
    name = f"Studio Adaptive {fingerprint}"
    rubric = db.query(StudioRubricVersion).filter_by(name=name, version_number=1).first()
    created_here = False
    if rubric is None:
        rubric = StudioRubricVersion(
            name=name,
            version_number=1,
            status="active",
            effective_at=datetime.now(timezone.utc),
        )
        db.add(rubric)
        try:
            db.flush()
            created_here = True
        except IntegrityError:
            db.rollback()
            rubric = db.query(StudioRubricVersion).filter_by(name=name, version_number=1).first()
            if rubric is None:
                raise RuntimeError("Contextual Studio rubric could not be provisioned safely.") from None

    existing = (
        db.query(StudioRubricCriterion)
        .filter(StudioRubricCriterion.rubric_version_id == rubric.id)
        .order_by(StudioRubricCriterion.display_order)
        .all()
    )
    if not existing and created_here:
        # Rubric and criteria are committed together, so concurrent readers can
        # only observe either a complete rubric or no row at all.
        descriptions = {
            "technical_implementation": " Assess implementation only to the extent appropriate to this project's stated type and supplied evidence.",
            "usability_user_fit": " Use only the intended users and user-facing outcomes stated in this project version.",
            "innovation_originality": " Calibrate originality to the stated domain, project type and academic level; do not assume publishable novelty.",
        }
        for order, source in enumerate(selected, start=1):
            description = source.description + descriptions.get(source.key, "")
            db.add(StudioRubricCriterion(
                rubric_version_id=rubric.id,
                key=source.key,
                name=source.name,
                description=description,
                rating_min=source.rating_min,
                rating_max=source.rating_max,
                weight=weights[source.key],
                display_order=order,
                is_required=source.is_required,
            ))
        db.commit()
        db.refresh(rubric)
        existing = (
            db.query(StudioRubricCriterion)
            .filter(StudioRubricCriterion.rubric_version_id == rubric.id)
            .order_by(StudioRubricCriterion.display_order)
            .all()
        )

    if (
        len(existing) != len(selected)
        or any(
            row.key != criterion.key or Decimal(row.weight) != weights[criterion.key]
            for row, criterion in zip(existing, selected)
        )
    ):
        raise RuntimeError("Stored contextual rubric conflicts with its immutable definition.")
    return rubric, notes


def ensure_default_studio_rubric(db: Session) -> StudioRubricVersion:
    """Provision rubric v1 idempotently without reading or writing legacy rubric tables."""
    rubric = (
        db.query(StudioRubricVersion)
        .filter(
            StudioRubricVersion.name == DEFAULT_RUBRIC_NAME,
            StudioRubricVersion.version_number == DEFAULT_RUBRIC_VERSION,
        )
        .first()
    )
    if rubric is None:
        rubric = StudioRubricVersion(
            name=DEFAULT_RUBRIC_NAME,
            version_number=DEFAULT_RUBRIC_VERSION,
            status="active",
            effective_at=datetime.now(timezone.utc),
        )
        db.add(rubric)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            rubric = (
                db.query(StudioRubricVersion)
                .filter(
                    StudioRubricVersion.name == DEFAULT_RUBRIC_NAME,
                    StudioRubricVersion.version_number == DEFAULT_RUBRIC_VERSION,
                )
                .first()
            )
            if rubric is None:
                raise RuntimeError("Default Studio rubric could not be provisioned.") from None
    if rubric.status == "retired":
        raise RuntimeError("The default Studio rubric v1 is retired and cannot be provisioned again.")

    existing = {
        criterion.key: criterion
        for criterion in db.query(StudioRubricCriterion)
        .filter(StudioRubricCriterion.rubric_version_id == rubric.id)
        .all()
    }
    for display_order, (key, name, description, weight) in enumerate(DEFAULT_CRITERIA, start=1):
        criterion = existing.get(key)
        if criterion is None:
            criterion = StudioRubricCriterion(
                rubric_version_id=rubric.id,
                key=key,
                name=name,
                description=description,
                rating_min=Decimal("1.00"),
                rating_max=Decimal("4.00"),
                weight=weight,
                display_order=display_order,
                is_required=True,
            )
            db.add(criterion)
        elif (
            criterion.name != name
            or criterion.description != description
            or Decimal(criterion.weight) != weight
            or Decimal(criterion.rating_min) != Decimal("1.00")
            or Decimal(criterion.rating_max) != Decimal("4.00")
        ):
            raise RuntimeError(f"Default Studio rubric criterion '{key}' conflicts with its approved definition.")
    db.flush()
    rubric.status = "active"
    if rubric.effective_at is None:
        rubric.effective_at = datetime.now(timezone.utc)
    criteria = (
        db.query(StudioRubricCriterion)
        .filter(StudioRubricCriterion.rubric_version_id == rubric.id)
        .all()
    )
    if sum((Decimal(row.weight) for row in criteria), Decimal("0")) != Decimal("1.0000"):
        raise RuntimeError("Default Studio rubric criterion weights must total exactly 1.0.")
    db.commit()
    db.refresh(rubric)
    return rubric


@dataclass(frozen=True)
class StudioEvaluationContext:
    instructions: str
    academic_expectations: str
    project_context: dict[str, Any]
    rubric: list[dict[str, Any]]
    evidence_blocks: list[dict[str, Any]]
    rubric_adaptation_notes: str = ""


class StudioAIProvider(Protocol):
    provider_name: str
    model_name: str

    def evaluate(self, context: StudioEvaluationContext) -> Any:
        """Return structured provider output; callers validate it before storage."""


@dataclass(frozen=True)
class OpenAICompatibleStudioProvider:
    """Opt-in adapter for servers implementing the OpenAI Chat Completions wire format."""

    model_name: str
    api_key: str = field(repr=False)
    base_url: str
    timeout_seconds: float
    provider_name: str = "openai_compatible"

    def evaluate(self, context: StudioEvaluationContext):
        from app.schemas import StudioProviderEvaluation

        user_payload = {
            "academic_expectations": context.academic_expectations,
            "rubric_adaptation_notes": context.rubric_adaptation_notes,
            "project_context": context.project_context,
            "rubric": context.rubric,
            "evidence_blocks": context.evidence_blocks,
        }
        user_content = json.dumps(user_payload, ensure_ascii=False, separators=(",", ":"))
        if len(user_content) > 200_000:
            raise ValueError("Project evidence exceeds the configured AI context size limit.")
        request_body = json.dumps(
            {
                "model": self.model_name,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": (
                        context.instructions
                        + "\nReturn a JSON object matching this schema exactly. "
                        + json.dumps(StudioProviderEvaluation.model_json_schema(), separators=(",", ":"))
                    )},
                    {"role": "user", "content": user_content},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = Request(
            f"{self.base_url}/chat/completions",
            data=request_body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urlopen(request, timeout=self.timeout_seconds) as response:
            raw = response.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("AI provider response exceeds the allowed size.")
        envelope = json.loads(raw.decode("utf-8"))
        content = envelope["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return StudioProviderEvaluation.model_validate(parsed)


# A local, transparent checklist for installations without an AI service.
# Ratings describe documented indicators only and require human review.
LOCAL_INDICATORS = {
    "problem_clarity": ("problem_statement", ("problem", "challenge", "need", "lack", "difficult")),
    "objectives_success": ("objectives", ("measure", "accuracy", "target", "test", "success", "%")),
    "innovation_originality": ("proposed_solution", ("novel", "unique", "compared", "existing", "different")),
    "technical_implementation": ("technical_approach", ("architecture", "algorithm", "database", "prototype", "implement", "test")),
    "feasibility_constraints": ("constraints", ("budget", "time", "resource", "risk", "limit", "cost")),
    "problem_solving": ("proposed_solution", ("because", "therefore", "trade-off", "alternative", "approach")),
    "usability_user_fit": ("proposed_solution", ("user", "accessib", "usability", "feedback", "interface")),
    "documentation_completeness": ("additional_context", ("document", "method", "reference", "result", "scope")),
}


@dataclass(frozen=True)
class LocalStudioChecklistProvider:
    provider_name: str = "local_checklist"
    model_name: str = "documented-indicators-v1"

    def evaluate(self, context: StudioEvaluationContext):
        from app.schemas import StudioProviderEvaluation

        results = []
        for criterion in context.rubric:
            key = criterion["key"]
            rule = LOCAL_INDICATORS.get(key)
            if rule is None:
                results.append({
                    "criterion_key": key, "rating_status": "not_assessable",
                    "explanation": "This criterion has no local checklist rule.",
                    "missing_evidence": ["A human assessment is needed."],
                })
                continue
            field_name, terms = rule
            value = context.project_context.get(field_name)
            field_text = json.dumps(value, ensure_ascii=False) if value else ""
            matching_blocks = [
                block for block in context.evidence_blocks
                if any(term in (block.get("text") or "").casefold() for term in terms)
            ]
            combined = (field_text + " " + " ".join(
                block.get("text") or "" for block in matching_blocks
            )).casefold()
            hits = [term for term in terms if term in combined]
            if not field_text.strip() and not matching_blocks:
                results.append({
                    "criterion_key": key, "rating_status": "not_assessable",
                    "explanation": f"No relevant {criterion['name']} information was found in the supplied context.",
                    "recommendations": [f"Add evidence explaining {criterion['name'].lower()}."],
                    "missing_evidence": [f"Provide {criterion['name'].lower()} documentation."],
                })
                continue
            # This measures the presence of indicators, not correctness or quality.
            score = min(4, 1 + int(bool(field_text.strip())) + min(2, len(hits)))
            refs = [{"block_id": block["block_id"], "relationship_type": "context"}
                    for block in matching_blocks[:3]]
            results.append({
                "criterion_key": key, "rating_status": "scored", "score": score,
                "explanation": (
                    f"Local checklist found {len(hits)} configured indicators and "
                    f"{'a supplied project field' if field_text.strip() else 'no supplied project field'}. "
                    "This does not establish correctness, originality or implementation quality."
                ),
                "strengths": ["Relevant information was supplied."] if field_text.strip() else [],
                "recommendations": [f"Have a reviewer verify the evidence for {criterion['name'].lower()}."],
                "missing_evidence": ["Independent review of the claims is required."],
                "evidence": refs,
            })
        return StudioProviderEvaluation.model_validate({
            "overall_feedback": (
                "Preliminary local checklist assessment. Scores reflect documented indicators only. "
                "No external AI model was used. A human reviewer must assess quality and verify claims."
            ),
            "criteria": results,
        })


def resolve_studio_ai_provider() -> StudioAIProvider:
    provider_name = (settings.STUDIO_AI_PROVIDER or "").strip()
    model_name = (settings.STUDIO_AI_MODEL or "").strip()
    api_key = settings.STUDIO_AI_API_KEY.get_secret_value().strip() if settings.STUDIO_AI_API_KEY else ""
    if not provider_name and not model_name and not api_key:
        return LocalStudioChecklistProvider()
    if not provider_name or not model_name or not api_key:
        raise HTTPException(status_code=503, detail="The configured Studio AI provider is incomplete.")
    if provider_name != "openai_compatible":
        raise HTTPException(
            status_code=503,
            detail=f"No Studio AI adapter is registered for provider '{provider_name}'.",
        )
    if not settings.STUDIO_AI_BASE_URL:
        raise HTTPException(status_code=503, detail="STUDIO_AI_BASE_URL is required for the configured AI adapter.")
    return OpenAICompatibleStudioProvider(
        model_name=model_name,
        api_key=api_key,
        base_url=settings.STUDIO_AI_BASE_URL,
        timeout_seconds=settings.STUDIO_AI_TIMEOUT_SECONDS,
    )


def get_studio_ai_provider() -> Callable[[], StudioAIProvider]:
    """Resolve provider configuration only after the route authorizes project access."""
    return resolve_studio_ai_provider
