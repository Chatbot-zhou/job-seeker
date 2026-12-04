from config import Config
from core import _apply_salary_gate, _analysis_from_weighted_score, analyze_job
from salary import evaluate_salary, parse_salary


def test_parse_common_boss_salary_formats() -> None:
    assert parse_salary("8-10K").monthly_low_k == 8.0
    assert parse_salary("7-10K·13薪").monthly_low_k == 7.58
    assert parse_salary("10-13K").monthly_low_k == 10.0
    assert parse_salary("15-20K·14薪").monthly_low_k == 17.5
    assert parse_salary("20-30万/年").monthly_low_k == 16.67
    assert parse_salary("面议").negotiable is True


def test_salary_floor_uses_annualized_lower_bound() -> None:
    assert evaluate_salary("8-12K", 10)["passed"] is False
    assert evaluate_salary("10-13K", 10)["passed"] is True
    assert evaluate_salary("9-12K·14薪", 10)["passed"] is True
    assert evaluate_salary("8-10K·13薪", 10)["passed"] is False


def test_salary_gate_keeps_technical_score_and_returns_veto() -> None:
    scores = {"学历专业": 85, "技术栈": 95, "项目经验": 95}
    gated, reason, result = _apply_salary_gate(scores, "8-10K")
    assert gated == scores
    assert "低于底线" in reason
    assert result["passed"] is False


def test_salary_gate_keeps_passing_salary_scores() -> None:
    scores = {"学历专业": 85, "技术栈": 92, "项目经验": 90}
    gated, reason, result = _apply_salary_gate(scores, "12-18K")
    assert gated == scores
    assert reason == ""
    assert result["passed"] is True


def test_analysis_records_salary_fields(monkeypatch) -> None:
    monkeypatch.setattr(Config, "salary_min_k", 10)
    monkeypatch.setattr(Config, "salary_allow_negotiable", True)
    monkeypatch.setattr(
        "core.calculate_job_score",
        lambda *args, **kwargs: (
            {"学历专业": 85, "技术栈": 95, "项目经验": 95},
            "ok",
        ),
    )
    profile = (
        "学历专业: 本科 计算机科学与技术 (未提及) 未提及\n"
        "工作经历:\n[某公司] Agent开发工程师 | 2025.12-至今 | RAG开发"
    )
    result = analyze_job(
        {
            "title": "AI应用开发工程师",
            "company": "示例",
            "salary": "8-10K",
            "city": "西安",
            "detail": "负责AI应用开发，要求本科及以上，1-3年经验，熟悉RAG和LangChain。",
        },
        profile,
    )
    assert result["recommendation"] == "skip"
    assert result["total_score"] == 94
    assert result["blocked_reason"]
    assert result["salary_low_k"] == 8.0
    assert result["salary_score"] == 40
    assert "薪资" in result["match_reason"]


def test_analysis_marks_salary_score_independently() -> None:
    result = _analysis_from_weighted_score(
        85,
        92,
        90,
        salary_score=85,
        salary_note="薪资下限 12K 达到底线 10K",
        salary_low_k=12.0,
        salary_months=12,
    )
    assert result["location_salary_score"] == 85
    assert result["salary_low_k"] == 12.0
    assert "薪资下限" in result["match_reason"]
