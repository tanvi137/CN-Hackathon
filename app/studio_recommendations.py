"""Deterministic, evaluation-grounded Project Studio recommendations."""

import json
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import (
    StudioEvaluation,
    StudioRecommendation,
    StudioRecommendationEvidence,
    StudioProjectVersion,
)


LEVEL_GUIDANCE = {
    "high_school": "Start with one small, clearly testable step.",
    "undergraduate_year_1": "Start with a clear step and explain how you will check it.",
    "undergraduate_year_2": "Use a short sequence of steps and record the result of each check.",
    "undergraduate_year_3": "Choose a suitable method, justify it, and record measurable results.",
    "undergraduate_year_4": "Compare appropriate methods and document evidence for the result.",
    "masters": "Select and justify a rigorous method, then document its limits and results.",
    "phd": "Critically justify the method, test its limitations, and distinguish evidence from interpretation.",
}

CRITERION_ACTION_TITLES = {
    "problem_clarity": "Clarify the problem statement",
    "objectives_success": "Define measurable success criteria",
    "innovation_originality": "Explain what makes the approach distinctive",
    "technical_implementation": "Provide technical implementation evidence",
    "feasibility_constraints": "Document feasibility and constraints",
    "problem_solving": "Explain and test the problem-solving approach",
    "usability_user_fit": "Add evidence of intended-user fit",
    "documentation_completeness": "Improve project documentation",
}


def _read_list(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in parsed if isinstance(item, str) and item.strip()] if isinstance(parsed, list) else []


def _read_json(value: str | None):
    try:
        return json.loads(value) if value else None
    except (TypeError, ValueError):
        return None


def _recommendation_inputs(evaluation: StudioEvaluation):
    version = evaluation.project_version
    if version is None or version.project_id != evaluation.project_id or version.id != evaluation.project_version_id:
        raise ValueError("Evaluation project version is inconsistent.")
    criteria = sorted(evaluation.criterion_results, key=lambda row: row.rubric_criterion.display_order)
    if not criteria:
        raise ValueError("Evaluation has no criterion results.")
    context = {
        "academic_level": version.academic_level,
        "domain": version.domain,
        "project_type": version.project_type,
        "objectives": _read_json(version.objectives),
        "constraints": _read_json(version.constraints),
        "evaluation_expectations": _read_json(version.evaluation_expectations),
        "additional_context": _read_json(version.additional_context),
    }
    return version, criteria, context


def _candidate_actions(criterion_result) -> list[tuple[str, str]]:
    criterion = criterion_result.rubric_criterion
    weaknesses = _read_list(criterion_result.weaknesses)
    missing = _read_list(criterion_result.missing_evidence)
    model_recommendations = _read_list(criterion_result.recommendations)
    if criterion_result.rating_status == "not_assessable":
        return [
            ("Provide the missing evidence", f"For {criterion.name}, add evidence addressing: {item}")
            for item in missing
        ]
    if criterion_result.score is None or Decimal(criterion_result.score) >= Decimal("4"):
        return []
    if model_recommendations:
        return [("Strengthen the project evidence", item) for item in model_recommendations]
    basis = weaknesses[0] if weaknesses else criterion_result.explanation
    if not basis.strip():
        return []
    return [(
        f"Improve {criterion.name}",
        f"For {criterion.name}, address this observed gap: {basis}. Add a project-specific change and evidence showing its result.",
    )]


def _priority(criterion_result, criterion) -> tuple[str, Decimal]:
    importance = min(Decimal("1"), max(Decimal("0"), Decimal(criterion.weight) * Decimal("8")))
    if criterion_result.rating_status == "not_assessable":
        score = Decimal("0.5") * importance
    else:
        gap = (Decimal("4") - Decimal(criterion_result.score)) / Decimal("3")
        score = gap * importance
    score = max(Decimal("0"), min(Decimal("1"), score)).quantize(Decimal("0.0001"))
    priority = "high" if score >= Decimal("0.67") else "medium" if score >= Decimal("0.34") else "low"
    return priority, score


def generate_recommendations(db: Session, evaluation: StudioEvaluation) -> list[StudioRecommendation]:
    """Create immutable recommendations once for an eligible persisted evaluation."""
    existing = (
        db.query(StudioRecommendation)
        .filter(StudioRecommendation.evaluation_id == evaluation.id)
        .order_by(StudioRecommendation.priority_score.desc(), StudioRecommendation.id)
        .all()
    )
    if existing:
        return existing
    if evaluation.status not in {"succeeded", "partial"}:
        raise ValueError("Only completed evaluations can produce recommendations.")

    version, criterion_results, context = _recommendation_inputs(evaluation)
    level = version.academic_level
    guidance = LEVEL_GUIDANCE.get(level, "Use the supplied project context and make each next step testable.")
    context_basis = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    created = []
    for result in criterion_results:
        criterion = result.rubric_criterion
        candidates = _candidate_actions(result)
        if not candidates:
            continue
        priority, score = _priority(result, criterion)
        source_evidence = sorted(result.evidence_references, key=lambda row: row.id)
        for order, (_, action) in enumerate(candidates, start=1):
            title = CRITERION_ACTION_TITLES.get(criterion.key, f"Improve {criterion.name}")
            if len(candidates) > 1:
                title = f"{title} · {order}"
            recommendation = StudioRecommendation(
                project_id=evaluation.project_id,
                project_version_id=evaluation.project_version_id,
                evaluation_id=evaluation.id,
                criterion_evaluation_id=result.id,
                criterion_key=criterion.key,
                recommendation_order=order,
                title=title[:180],
                action=(
                    f"{guidance} {action} "
                    "Check the change against the project's stated objectives and evaluation expectations."
                ),
                rationale=(
                    f"{criterion.name}: {result.explanation}"
                ),
                expected_outcome=(
                    f"Provide new, version-specific information or evidence that lets the next assessment "
                    f"evaluate {criterion.name} against its rubric description."
                ),
                priority=priority,
                priority_score=score,
                academic_level=level,
                context_basis=context_basis,
            )
            db.add(recommendation)
            db.flush()
            for reference in source_evidence:
                # Defensive service check: never attach evidence outside this evaluation/version.
                if (
                    reference.evaluation_id != evaluation.id
                    or reference.project_id != evaluation.project_id
                    or reference.project_version_id != evaluation.project_version_id
                    or reference.criterion_evaluation_id != result.id
                ):
                    raise ValueError("Evaluation evidence does not match recommendation context.")
                db.add(StudioRecommendationEvidence(
                    recommendation_id=recommendation.id,
                    evaluation_evidence_id=reference.id,
                ))
            created.append(recommendation)
    db.commit()
    for row in created:
        db.refresh(row)
    return created
