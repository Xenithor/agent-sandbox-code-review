from eval.run_eval import Issue, load_cases, match_case, summarize


def case_by_id(case_id):
    cases, _ = load_cases()
    return next(c for c in cases if c["id"] == case_id)


def test_hit_within_tolerance():
    result = match_case(case_by_id("case_01"), [Issue(line=14, type="null_pointer")], 3)
    assert result.missed_groups == []
    assert len(result.hits) == 1


def test_one_answer_matched_once():
    reported = [Issue(line=10, type="sql_injection"),
                Issue(line=10, type="sql_injection")]
    result = match_case(case_by_id("case_05"), reported, 3)
    assert len(result.hits) == 1
    assert len(result.false_positives) == 1


def test_type_mismatch_is_located_but_not_strict():
    result = match_case(case_by_id("case_05"), [Issue(line=10, type="design_issue")], 3)
    assert result.type_mismatch and not result.hits
    assert result.group_hit == 1
    assert result.group_strict == 0


def test_distractor_line_counts_as_trap():
    reported = [Issue(line=10, type="sql_injection")]
    result = match_case(case_by_id("case_03"), reported, 3)
    assert len(result.trap_hits) == 1
    assert not result.false_positives


def test_acceptable_line_is_not_false_positive():
    result = match_case(case_by_id("case_05"), [Issue(line=6, type="design_issue")], 3)
    assert len(result.acceptable_hits) == 1
    assert not result.false_positives
    assert not result.trap_hits


def test_acceptable_excluded_from_precision_denominator():
    reported = [Issue(line=10, type="sql_injection"), Issue(line=6, type="design_issue")]
    summary = summarize([match_case(case_by_id("case_05"), reported, 3)])
    assert summary["reported"] == 2
    assert summary["scored"] == 1
    assert summary["acceptable"] == 1
    assert summary["precision"] == 1.0


def test_summarize_recall_and_precision():
    reported = [Issue(line=10, type="sql_injection")]
    results = [match_case(case_by_id("case_05"), reported, 3)]
    summary = summarize(results)
    assert summary["group_total"] == 2
    assert summary["group_hit"] == 1
    assert summary["recall"] == 0.5
    assert summary["precision"] == 1.0
