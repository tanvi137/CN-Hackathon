from app.studio_ai import LocalStudioChecklistProvider, StudioEvaluationContext


def test_local_checklist_is_explicit_and_cites_only_supplied_blocks():
    context = StudioEvaluationContext(
        instructions="", academic_expectations="",
        project_context={"problem_statement": "A challenge for students."},
        rubric=[{"key": "problem_clarity", "name": "Problem clarity"},
                {"key": "technical_implementation", "name": "Technical approach"}],
        evidence_blocks=[{"block_id": 7, "text": "The problem is a lack of access."}],
    )
    result = LocalStudioChecklistProvider().evaluate(context)
    assert "No external AI" in result.overall_feedback
    assert result.criteria[0].evidence[0].block_id == 7
    assert result.criteria[1].rating_status == "not_assessable"
    assert result.criteria[1].score is None
