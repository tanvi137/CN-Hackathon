from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.auth import require_roles
from app.database import get_db
from app.models import (
    CriterionScore,
    Evaluation,
    JudgeAssignment,
    LeaderboardEntry,
    LeaderboardPublication,
    RubricCriterion,
    Submission,
    SubmissionStatus,
    Team,
    User,
    UserRole,
)
from app.pagination import set_pagination_headers
from app.schemas import LeaderboardActionOut, LeaderboardEntryOut, PublicLeaderboardOut

admin_router = APIRouter(prefix="/api/admin/leaderboard", tags=["Admin Leaderboard"])
public_router = APIRouter(prefix="/api/leaderboard", tags=["Public Leaderboard"])

CRITERION_NAMES = (
    "Innovation & Originality",
    "Technical Execution",
    "Impact & Utility",
    "Craft & Presentation",
)
SCORE_QUANTUM = Decimal("0.01")


def _normalize_track(track: str | None) -> str | None:
    if track is None:
        return None
    normalized = track.strip()
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Track cannot be blank.",
        )
    return normalized


def _validate_track(db: Session, track: str | None) -> str | None:
    normalized = _normalize_track(track)
    if normalized is not None:
        exists = db.query(Team.id).filter(Team.track == normalized).first()
        if not exists:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown track '{normalized}'.",
            )
    return normalized


def _calculate_leaderboard(db: Session, track: str | None = None) -> list[dict]:
    criteria = {
        criterion.name: criterion.id
        for criterion in db.query(RubricCriterion).filter(RubricCriterion.name.in_(CRITERION_NAMES)).all()
    }
    if set(criteria) != set(CRITERION_NAMES):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The standard leaderboard criteria are not configured.",
        )

    eligible_submissions = (
        select(JudgeAssignment.submission_id)
        .outerjoin(Evaluation, Evaluation.assignment_id == JudgeAssignment.id)
        .group_by(JudgeAssignment.submission_id)
        .having(func.count(JudgeAssignment.id) == 3)
        .having(func.count(func.distinct(JudgeAssignment.judge_id)) == 3)
        .having(func.count(Evaluation.id) == 3)
        .having(
            func.count(
                case(
                    (Evaluation.is_finalized.is_(True), Evaluation.id),
                    else_=None,
                )
            ) == 3
        )
    )

    query = (
        db.query(Evaluation, Submission.id, Team.name, Team.track)
        .join(JudgeAssignment, Evaluation.assignment_id == JudgeAssignment.id)
        .join(Submission, JudgeAssignment.submission_id == Submission.id)
        .join(Team, Submission.team_id == Team.id)
        .filter(
            Evaluation.is_finalized.is_(True),
            Submission.status == SubmissionStatus.SEALED,
            Submission.id.in_(eligible_submissions),
        )
    )
    if track is not None:
        query = query.filter(Team.track == track)
    evaluation_rows = query.all()
    evaluation_ids = [evaluation.id for evaluation, _, _, _ in evaluation_rows]
    if not evaluation_ids:
        return []

    scores_by_evaluation: dict[int, dict[str, Decimal]] = defaultdict(dict)
    score_rows = (
        db.query(CriterionScore.evaluation_id, RubricCriterion.name, CriterionScore.score)
        .join(RubricCriterion, CriterionScore.criterion_id == RubricCriterion.id)
        .filter(CriterionScore.evaluation_id.in_(evaluation_ids))
        .all()
    )
    for evaluation_id, criterion_name, score in score_rows:
        scores_by_evaluation[evaluation_id][criterion_name] = Decimal(str(score))

    aggregates: dict[int, dict] = {}
    counted_evaluations: set[int] = set()
    for evaluation, submission_id, team_name, team_track in evaluation_rows:
        if evaluation.id in counted_evaluations:
            continue
        counted_evaluations.add(evaluation.id)
        criterion_scores = scores_by_evaluation[evaluation.id]
        if set(criterion_scores) != set(CRITERION_NAMES):
            continue

        aggregate = aggregates.setdefault(
            submission_id,
            {
                "submission_id": submission_id,
                "team_name": team_name,
                "track": team_track,
                "evaluation_count": 0,
                "weighted_total": Decimal("0"),
                "criterion_totals": {name: Decimal("0") for name in CRITERION_NAMES},
            },
        )
        aggregate["evaluation_count"] += 1
        aggregate["weighted_total"] += Decimal(str(evaluation.total_weighted_score))
        for name in CRITERION_NAMES:
            aggregate["criterion_totals"][name] += criterion_scores[name]

    by_track: dict[str, list[dict]] = defaultdict(list)
    for aggregate in aggregates.values():
        evaluation_count = aggregate["evaluation_count"]
        if not evaluation_count:
            continue
        weighted_score = (aggregate["weighted_total"] / evaluation_count).quantize(
            SCORE_QUANTUM, rounding=ROUND_HALF_UP
        )
        criterion_averages = {
            name: aggregate["criterion_totals"][name] / evaluation_count
            for name in CRITERION_NAMES
        }
        by_track[aggregate["track"]].append(
            {
                "submission_id": aggregate["submission_id"],
                "team_name": aggregate["team_name"],
                "track": aggregate["track"],
                "weighted_score": weighted_score,
                "criterion_averages": criterion_averages,
            }
        )

    results: list[dict] = []
    for team_track in sorted(by_track):
        entries = by_track[team_track]
        entries.sort(
            key=lambda row: (
                -row["weighted_score"],
                -row["criterion_averages"]["Technical Execution"],
                -row["criterion_averages"]["Innovation & Originality"],
                -row["criterion_averages"]["Impact & Utility"],
                -row["criterion_averages"]["Craft & Presentation"],
                row["team_name"].casefold(),
                row["submission_id"],
            )
        )

        previous_score_key = None
        current_rank = 0
        for position, row in enumerate(entries, start=1):
            score_key = (
                row["weighted_score"],
                row["criterion_averages"]["Technical Execution"],
                row["criterion_averages"]["Innovation & Originality"],
                row["criterion_averages"]["Impact & Utility"],
                row["criterion_averages"]["Craft & Presentation"],
            )
            if score_key != previous_score_key:
                current_rank = position
                previous_score_key = score_key
            results.append(
                {
                    "submission_id": row["submission_id"],
                    "team_name": row["team_name"],
                    "track": row["track"],
                    "weighted_score": float(row["weighted_score"]),
                    "rank": current_rank,
                }
            )
    return results


def _preview_entries(db: Session, track: str | None) -> list[dict]:
    validated_track = _validate_track(db, track)
    return _calculate_leaderboard(db, validated_track)


def _lock_track_rows(db: Session, tracks: list[str]) -> None:
    if tracks:
        (
            db.query(Team.id)
            .filter(Team.track.in_(tracks))
            .order_by(Team.id)
            .with_for_update()
            .all()
        )


def _snapshot_entries(
    db: Session,
    publication: LeaderboardPublication,
    results: list[dict],
) -> None:
    db.add_all(
        [
            LeaderboardEntry(
                publication_id=publication.id,
                submission_id=row["submission_id"],
                team_name=row["team_name"],
                weighted_score=Decimal(str(row["weighted_score"])),
                rank=row["rank"],
                display_order=display_order,
            )
            for display_order, row in enumerate(results, start=1)
        ]
    )


@admin_router.get("/preview", response_model=list[LeaderboardEntryOut])
def preview_leaderboard(
    response: Response,
    track: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    entries = _preview_entries(db, track)
    set_pagination_headers(response, total=len(entries), limit=limit, offset=offset)
    return entries[offset : offset + limit]


@admin_router.post("/publish", response_model=LeaderboardActionOut)
def publish_leaderboard(
    track: str | None = Query(default=None, max_length=80),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    selected_track = _validate_track(db, track)
    if selected_track is None:
        tracks = [row[0] for row in db.query(Team.track).distinct().order_by(Team.track).all()]
    else:
        tracks = [selected_track]

    _lock_track_rows(db, tracks)
    if selected_track is None:
        all_results = _calculate_leaderboard(db)
        results_by_track = {
            team_track: [row for row in all_results if row["track"] == team_track]
            for team_track in tracks
        }
    else:
        results_by_track = {selected_track: _calculate_leaderboard(db, selected_track)}
    now = datetime.now(timezone.utc)
    active_query = (
        db.query(LeaderboardPublication)
        .filter(LeaderboardPublication.is_published.is_(True))
        .with_for_update()
    )
    if selected_track is not None:
        active_query = active_query.filter(LeaderboardPublication.track == selected_track)
    for old_publication in active_query.all():
        old_publication.is_published = False
        old_publication.unpublished_at = now

    publications = []
    for team_track in tracks:
        publication = LeaderboardPublication(
            track=team_track,
            is_published=True,
            published_at=now,
        )
        db.add(publication)
        db.flush()
        _snapshot_entries(db, publication, results_by_track[team_track])
        publications.append(publication)

    db.commit()
    return LeaderboardActionOut(
        published=bool(publications),
        tracks=tracks,
        publication_ids=[publication.id for publication in publications],
        entry_count=sum(len(results_by_track[team_track]) for team_track in tracks),
        action_at=now,
    )


@admin_router.post("/unpublish", response_model=LeaderboardActionOut)
def unpublish_leaderboard(
    track: str | None = Query(default=None, max_length=80),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
):
    selected_track = _validate_track(db, track)
    if selected_track is None:
        track_names = [row[0] for row in db.query(Team.track).distinct().order_by(Team.track).all()]
    else:
        track_names = [selected_track]
    _lock_track_rows(db, track_names)
    entry_count_query = (
        db.query(func.count(LeaderboardEntry.id))
        .join(LeaderboardPublication, LeaderboardEntry.publication_id == LeaderboardPublication.id)
        .filter(LeaderboardPublication.is_published.is_(True))
    )
    if selected_track is not None:
        entry_count_query = entry_count_query.filter(LeaderboardPublication.track == selected_track)
    entry_count = entry_count_query.scalar() or 0
    active_query = (
        db.query(LeaderboardPublication)
        .filter(LeaderboardPublication.is_published.is_(True))
        .with_for_update()
    )
    if selected_track is not None:
        active_query = active_query.filter(LeaderboardPublication.track == selected_track)
    publications = active_query.all()
    now = datetime.now(timezone.utc)
    for publication in publications:
        publication.is_published = False
        publication.unpublished_at = now
    db.commit()
    return LeaderboardActionOut(
        published=False,
        tracks=sorted({publication.track for publication in publications}),
        publication_ids=[publication.id for publication in publications],
        entry_count=entry_count,
        action_at=now,
    )


@public_router.get("", response_model=PublicLeaderboardOut)
def get_published_leaderboard(
    response: Response,
    track: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    selected_track = _validate_track(db, track)
    total = (
        db.query(LeaderboardEntry.id)
        .join(LeaderboardPublication, LeaderboardEntry.publication_id == LeaderboardPublication.id)
        .filter(LeaderboardPublication.is_published.is_(True))
    )
    if selected_track is not None:
        total = total.filter(LeaderboardPublication.track == selected_track)
    total_count = total.count()
    active_publication_query = db.query(func.count(LeaderboardPublication.id)).filter(
        LeaderboardPublication.is_published.is_(True)
    )
    if selected_track is not None:
        active_publication_query = active_publication_query.filter(
            LeaderboardPublication.track == selected_track
        )
    active_publication_count = active_publication_query.scalar() or 0
    entries = (
        db.query(LeaderboardEntry, LeaderboardPublication.track)
        .join(LeaderboardPublication, LeaderboardEntry.publication_id == LeaderboardPublication.id)
        .filter(LeaderboardPublication.is_published.is_(True))
    )
    if selected_track is not None:
        entries = entries.filter(LeaderboardPublication.track == selected_track)
    entries = (
        entries.order_by(func.lower(LeaderboardPublication.track), LeaderboardEntry.display_order)
        .offset(offset)
        .limit(limit)
        .all()
    )
    set_pagination_headers(response, total=total_count, limit=limit, offset=offset)
    return PublicLeaderboardOut(
        published=active_publication_count > 0,
        results=[
            LeaderboardEntryOut(
                submission_id=entry.submission_id,
                team_name=entry.team_name,
                track=track_name,
                weighted_score=entry.weighted_score,
                rank=entry.rank,
            )
            for entry, track_name in entries
        ],
    )
