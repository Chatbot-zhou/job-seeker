"""
LLM-facing business logic.

The functions intentionally keep the original public names so the legacy
Tampermonkey script can keep working while the CLI uses richer APIs.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from config import Config
from model_stream import DEFAULT_MODEL_OPTIONS, stream_ollama_chat
from prompts import JOB_SCORE_BREAKDOWN, TAGS, USER_DETAIL
from salary import evaluate_salary
from runtime_state import runtime_state
from schema import JobAnalysis
from tools import extract_llm_reply, redact_privacy


DEFAULT_OPTIONS = DEFAULT_MODEL_OPTIONS
SCORING_VERSION = "single_call_weighted_score"


def _stream_messages(
    label: str,
    messages: list[dict[str, str]],
    options: dict[str, Any] | None = None,
    model: str | None = None,
    format_schema: dict[str, Any] | None = None,
    early_stop: str | None = None,
    event_detail: dict[str, Any] | None = None,
) -> str:
    return stream_ollama_chat(
        label,
        messages,
        options=options,
        model=model or Config.think_model,
        format_schema=format_schema,
        early_stop=early_stop,
        event_detail=event_detail,
    )


def _stream_chat(sys_prompt: str, prompt: str, options: dict[str, Any] | None = None, model: str | None = None, label: str = "模型调用") -> str:
    content = _stream_messages(
        label,
        [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ],
        options=options,
        model=model,
    )
    return extract_llm_reply(content)


def generate_tags(resume: str) -> list[str]:
    """获取匹配标签，最多 5 个并保持稳定顺序。"""
    raw = _stream_chat(
        TAGS, redact_privacy(resume),
        options={"num_predict": -1, "temperature": 0.0, "top_p": 0.3},
        label="生成职位标签",
    )
    tags: list[str] = []
    for item in raw.replace("\n", " ").split():
        tag = item.strip(" \t，,、;；")
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:5]


def getTags(resume: str) -> list[str]:
    """Backward-compatible wrapper."""
    return generate_tags(resume)


def generate_user_detail(resume: str) -> str:
    """提取用于岗位匹配的用户详情；低温度，要求严格依据简历原文。"""
    return _stream_chat(
        USER_DETAIL, redact_privacy(resume),
        options={"num_predict": -1, "temperature": 0.0, "top_p": 0.3},
        label="生成用户详情",
    )


def getUserDetail(resume: str) -> str:
    """Backward-compatible wrapper."""
    return generate_user_detail(resume)


def _clip_text(text: str, max_chars: int) -> str:
    text = (text or "").strip()
    return text[:max_chars]


def _analysis_from_weighted_score(
    education_score: int,
    skill_score: int,
    experience_score: int,
    *,
    greeting: str = "",
    match_reason: str = "",
    risks: list[str] | None = None,
    model_error_kind: str = "",
    salary_score: int | None = None,
    salary_note: str = "",
    salary_low_k: float | None = None,
    salary_high_k: float | None = None,
    salary_months: int = 0,
    force_skip_reason: str = "",
) -> dict[str, Any]:
    education_score = _clamp_score(education_score)
    skill_score = _clamp_score(skill_score)
    experience_score = _clamp_score(experience_score)
    weighted_score = skill_score * 0.5 + experience_score * 0.35 + education_score * 0.15
    total_score = int(weighted_score + 0.5)
    recommendation = "greet" if total_score >= int(Config.score_threshold) else "skip"
    if force_skip_reason:
        recommendation = "skip"
    reason = match_reason or (
        f"学历专业: {education_score} / 技术栈: {skill_score} / "
        f"项目经验: {experience_score} / 加权匹配度: {total_score}"
    )
    if salary_note:
        reason = f"{reason}；薪资: {salary_note}"
    blocked_reason = force_skip_reason or (reason if recommendation == "skip" else "")
    return JobAnalysis(
        total_score=total_score,
        skill_score=skill_score,
        experience_score=experience_score,
        industry_score=total_score,
        location_salary_score=salary_score if salary_score is not None else total_score,
        education_score=education_score,
        other_score=total_score,
        risks=risks or [],
        recommendation=recommendation,
        greeting=greeting,
        decision_source="single_call_weighted_score",
        match_reason=reason,
        blocked_reason=blocked_reason,
        scoring_version=SCORING_VERSION,
        score_breakdown={
            "education": education_score,
            "skill": skill_score,
            "experience": experience_score,
        },
        model_error_kind=model_error_kind,
        salary_score=salary_score if salary_score is not None else total_score,
        salary_note=salary_note,
        salary_low_k=salary_low_k,
        salary_high_k=salary_high_k,
        salary_months=salary_months,
    ).model_dump()


def _clamp_score(value: int) -> int:
    return max(0, min(100, int(value)))


def _parse_score_breakdown(reply: str) -> dict[str, int] | None:
    expected = {
        "学历专业": None,
        "技术栈": None,
        "项目经验": None,
    }
    text = extract_llm_reply(reply)
    json_text = text.strip()
    if json_text.startswith("```"):
        json_text = json_text.strip("`").strip()
        if json_text.lower().startswith("json"):
            json_text = json_text[4:].strip()
    start = json_text.find("{")
    end = json_text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(json_text[start : end + 1])
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            scores: dict[str, int] = {}
            for key in expected:
                value = parsed.get(key)
                if isinstance(value, str):
                    value = value.strip()
                    if not value.isdigit():
                        return None
                    value = int(value)
                if not isinstance(value, int) or not 0 <= value <= 100:
                    return None
                scores[key] = value
            return scores

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 3:
        return None
    for line in lines:
        if ":" in line:
            name, value = line.split(":", 1)
        elif "：" in line:
            name, value = line.split("：", 1)
        else:
            return None
        name = name.strip()
        value = value.strip()
        if name not in expected or not value.isdigit():
            return None
        score = int(value)
        if not 0 <= score <= 100:
            return None
        expected[name] = score
    if any(value is None for value in expected.values()):
        return None
    return {key: int(value) for key, value in expected.items()}


def _score_token_budget(disable_thinking: bool) -> int:
    if disable_thinking:
        return int(getattr(Config, "job_score_num_predict_think_off", -1))
    return int(getattr(Config, "job_score_num_predict_think_on", -1))


def _score_options(*, think: bool, temperature: float = 0.2) -> dict[str, Any]:
    num_predict = _score_token_budget(disable_thinking=not think)
    return {
        "temperature": temperature,
        "num_ctx": 4096,
        "num_predict": num_predict,
        "max_tokens": num_predict,
        "think": think,
    }


def _is_nonretryable_model_config_error(error_text: str) -> bool:
    text = (error_text or "").lower()
    markers = (
        "模型或 endpoint 不存在/无权限",
        "invalidendpointormodel",
        "model or endpoint",
        "does not exist",
        "do not have access",
        "not have access",
        "no access",
        "unauthorized",
        "forbidden",
        "permission",
        "api key",
        "401",
        "403",
        "404",
    )
    return any(marker.lower() in text for marker in markers)


def _is_model_connectivity_error(error_text: str) -> bool:
    text = (error_text or "").lower()
    markers = (
        "连接失败",
        "connection refused",
        "actively refused",
        "目标计算机积极拒绝",
        "winerror 10061",
        "failed to establish a new connection",
        "connection aborted",
        "connection reset",
        "network is unreachable",
        "no route to host",
    )
    return any(marker.lower() in text for marker in markers)


def _should_stop_score_strategy_retries(error_text: str) -> bool:
    return _is_nonretryable_model_config_error(error_text) or _is_model_connectivity_error(error_text)


def build_job_score_messages(job_text: str, user_detail: str) -> list[dict[str, str]]:
    """Build the one platform-neutral prompt used by every job channel."""
    return [
        {"role": "system", "content": JOB_SCORE_BREAKDOWN},
        {
            "role": "user",
            "content": f"# 岗位详情\n{job_text}\n\n# 用户画像\n{redact_privacy(user_detail)}",
        },
    ]


def _model_failure_result(error_text: str) -> str:
    text = str(error_text or "").strip()
    return text if text.startswith("模型调用失败") else f"模型调用失败: {text}"


def calculate_job_score(
    job_text: str,
    user_detail: str,
    *,
    event_detail: dict[str, Any] | None = None,
) -> tuple[dict[str, int] | None, str]:
    """单次岗位评分：模型输出三项分数，系统负责加权。

    三级策略重试：
    1. 用户配置的思考设置
    2. 强制关闭思考
    3. 关闭思考 + 调低温度

    令牌数无限制（-1），由 early_stop 在检测到完整输出后主动截断，
    120s 超时作为兜底。
    """
    messages = build_job_score_messages(job_text, user_detail)
    # 令牌无限制：early_stop 会在检测到完整三行/JSON 后主动截断，无需令牌限长
    first_think = not bool(getattr(Config, "disable_model_thinking", True))

    last_call_error = ""

    # ── 第 1 次：使用用户配置的思考设置 ──
    try:
        content = _stream_messages(
            "计算职位匹配度", messages,
            model=Config.think_model,
            options=_score_options(think=first_think),
            early_stop="job_score",
            event_detail=event_detail,
        )
    except Exception as exc:
        last_call_error = str(exc)
        if _should_stop_score_strategy_retries(last_call_error):
            runtime_state.log(f"评分模型当前不可用: {exc}，本岗位停止评分重试", source="model")
            return None, _model_failure_result(last_call_error)
        runtime_state.log(f"评分第1次调用异常: {exc}，进入第2次重试（关闭思考）…", source="model")
        content = ""
    reply = extract_llm_reply(content)
    if reply:
        scores = _parse_score_breakdown(reply)
        if scores is not None:
            return scores, reply
        runtime_state.log("评分第1次输出无法解析，第2次重试（关闭思考）…", source="model")
    else:
        runtime_state.log("评分第1次无输出，第2次重试（关闭思考）…", source="model")

    # ── 第 2 次：强制关闭思考 ──
    options_2 = _score_options(think=False)
    try:
        content = _stream_messages(
            "计算职位匹配度", messages,
            model=Config.think_model, options=options_2, early_stop="job_score",
            event_detail=event_detail,
        )
    except Exception as exc:
        last_call_error = str(exc)
        if _should_stop_score_strategy_retries(last_call_error):
            runtime_state.log(f"评分模型当前不可用: {exc}，本岗位停止评分重试", source="model")
            return None, _model_failure_result(last_call_error)
        runtime_state.log(f"评分第2次调用异常: {exc}，进入第3次重试（关闭思考+调整温度）…", source="model")
        content = ""
    reply = extract_llm_reply(content)
    if reply:
        scores = _parse_score_breakdown(reply)
        if scores is not None:
            return scores, reply
        runtime_state.log("评分第2次输出无法解析，第3次重试（关闭思考+调整温度）…", source="model")
    else:
        runtime_state.log("评分第2次仍无输出，第3次重试（关闭思考+调整温度）…", source="model")

    # ── 第 3 次：强制关闭思考 + 微调温度 ──
    options_3 = _score_options(think=False, temperature=0.1)
    try:
        content = _stream_messages(
            "计算职位匹配度", messages,
            model=Config.think_model, options=options_3, early_stop="job_score",
            event_detail=event_detail,
        )
    except Exception as exc:
        last_call_error = str(exc)
        runtime_state.log(f"评分第3次调用异常: {exc}，已无更多重试", source="model")
        return None, _model_failure_result(last_call_error)
    reply = extract_llm_reply(content)
    if not reply and last_call_error:
        return None, _model_failure_result(last_call_error)
    return _parse_score_breakdown(reply), reply


def _work_section(user_detail: str) -> str:
    text = str(user_detail or "")
    if "工作经历:" not in text:
        return ""
    return text.split("工作经历:", 1)[1].split("项目经验:", 1)[0]


def _candidate_experience_years(user_detail: str) -> float:
    """Estimate full-time months from the profile's work-experience section."""
    section = _work_section(user_detail)
    if not section.strip() or "未提及" in section:
        return 0.0
    now = datetime.now()
    total_months = 0
    pattern = re.compile(r"(\d{4})\.(\d{1,2})\s*[-–—~至]\s*(?:(至今)|(\d{4})\.(\d{1,2}))")
    for match in pattern.finditer(section):
        start = int(match.group(1)) * 12 + int(match.group(2))
        if match.group(3):
            end = now.year * 12 + now.month
        else:
            end = int(match.group(4)) * 12 + int(match.group(5))
        if end >= start:
            total_months += end - start + 1
    return round(total_months / 12, 2)


def _required_experience_years(job_text: str) -> int:
    text = str(job_text or "")
    candidates = [int(value) for value in re.findall(r"(\d+)\s*年(?:以上|及以上)", text)]
    candidates += [int(value) for value in re.findall(r"(\d+)\s*[-–—~至]\s*\d+\s*年", text)]
    return max(candidates) if candidates else 0


def _apply_hard_gates(
    job_text: str,
    title: str,
    user_detail: str,
    scores: dict[str, int],
) -> tuple[dict[str, int], str]:
    """Deterministically enforce degree/campus/internship gates.

    The model is instructed to respect these rules, but real evaluations showed
    it occasionally ignores them for otherwise strong candidates.  A hard cap
    here prevents a high skill score from overriding a minimum requirement.
    """
    education_line = next(
        (line for line in str(user_detail or "").splitlines() if line.strip().startswith("学历专业")),
        "",
    )
    candidate_has_master = any(term in education_line for term in ("硕士", "研究生", "博士"))
    work_section = _work_section(user_detail)
    candidate_experienced = bool(work_section.strip() and "未提及" not in work_section)
    candidate_years = _candidate_experience_years(user_detail)
    combined = f"{title}\n{job_text}"
    required_years = _required_experience_years(combined)
    title_has_fresh_grad = bool(re.search(r"应届", title)) and not bool(re.search(r"优先|可投|欢迎", title))
    master_required = bool(re.search(r"(硕士|研究生|博士)\s*(及以上|以上|学历|学位)", combined))
    campus_limited = title_has_fresh_grad or bool(
        re.search(r"(20(?:2[5-9]|3\d)届|校招|应届毕业生|仅限应届|只招应届)", combined)
    )
    internship = bool(re.search(r"实习|intern|兼职", combined, flags=re.IGNORECASE))

    capped = dict(scores)
    reasons: list[str] = []
    if master_required and not candidate_has_master:
        capped["学历专业"] = min(capped["学历专业"], 30)
        capped["技术栈"] = min(capped["技术栈"], 55)
        capped["项目经验"] = min(capped["项目经验"], 55)
        reasons.append("硬门槛：岗位要求硕士/研究生/博士，画像仅本科")
    if (campus_limited or internship) and candidate_experienced:
        capped["学历专业"] = min(capped["学历专业"], 50)
        capped["技术栈"] = min(capped["技术栈"], 55)
        capped["项目经验"] = min(capped["项目经验"], 55)
        reasons.append(
            "硬门槛：岗位为实习/校招/应届岗，画像已有全职工作经历"
            if internship
            else "硬门槛：岗位限定校招/应届，画像已有全职工作经历"
        )
    if required_years >= 3 and candidate_experienced and candidate_years < required_years:
        capped["技术栈"] = min(capped["技术栈"], 55)
        capped["项目经验"] = min(capped["项目经验"], 50 if required_years < 5 else 35)
        capped["学历专业"] = min(capped["学历专业"], 80)
        reasons.append(
            f"硬门槛：岗位要求{required_years}年以上经验，画像工作经历约{candidate_years:g}年"
        )
    return capped, "；".join(reasons)


def _apply_salary_gate(
    scores: dict[str, int],
    salary_text: str,
) -> tuple[dict[str, int], str, dict[str, Any]]:
    result = evaluate_salary(
        salary_text,
        Config.salary_min_k,
        bool(Config.salary_allow_negotiable),
    )
    if result["passed"]:
        return scores, "", result
    # Salary is a preference veto, not a competence signal. Keep the technical
    # score visible and force the recommendation to skip separately.
    return dict(scores), result["note"], result


def analyze_job(
    job: dict[str, str],
    user_detail: str,
    greeting: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """使用单分匹配度评分，保证打招呼主链路可用。"""
    job_text = (
        f"# 职位名称\n{job.get('title', '')}\n\n"
        f"# 公司\n{job.get('company', '')}\n\n"
        f"# 薪资范围\n{job.get('salary', '')}\n\n"
        f"# 城市\n{job.get('city', '')}\n\n"
        f"# 职位描述\n{_clip_text(job.get('detail', ''), int(Config.job_detail_max_chars))}"
    )
    model_event_detail = {
        "platform": str(job.get("platform") or "boss"),
        "model_request_id": str(job.get("model_request_id") or ""),
        "external_job_id": str(job.get("external_job_id") or ""),
        "job_title": str(job.get("title") or ""),
        "job_company": str(job.get("company") or ""),
        "scoring_version": SCORING_VERSION,
    }
    try:
        scores, raw_reply = calculate_job_score(
            job_text,
            user_detail,
            event_detail=model_event_detail,
        )
        if scores is None:
            reply_text = raw_reply.replace("\n", " ").strip()
            if reply_text:
                summary = reply_text[:180]
            else:
                summary = "模型没有返回内容（已重试3次，建议增大评分令牌数或关闭模型思考）"
            model_risk = "模型调用失败" if summary.startswith("模型调用失败") else "模型评分格式错误"
            model_error_kind = (
                "connectivity"
                if _is_model_connectivity_error(summary)
                else ("format" if model_risk == "模型评分格式错误" else "call")
            )
            return _analysis_from_weighted_score(
                0,
                0,
                0,
                greeting=greeting,
                match_reason=f"{model_risk}，已跳过。模型原始输出: {summary}",
                risks=[model_risk],
                model_error_kind=model_error_kind,
            )
        gated_scores, hard_gate_reason = _apply_hard_gates(
            job_text,
            str(job.get("title") or ""),
            user_detail,
            scores,
        )
        gated_scores, salary_reason, salary_result = _apply_salary_gate(
            gated_scores,
            str(job.get("salary") or ""),
        )
        risks = [reason for reason in (hard_gate_reason, salary_reason) if reason]
        salary_info = salary_result.get("info") or {}
        return _analysis_from_weighted_score(
            gated_scores["学历专业"],
            gated_scores["技术栈"],
            gated_scores["项目经验"],
            greeting=greeting,
            risks=risks or None,
            salary_score=int(salary_result.get("score") or 0),
            salary_note=str(salary_result.get("note") or ""),
            salary_low_k=salary_info.get("monthly_low_k"),
            salary_high_k=salary_info.get("monthly_high_k"),
            salary_months=int(salary_info.get("months") or 0),
            force_skip_reason=salary_reason,
        )
    except Exception as exc:
        return _analysis_from_weighted_score(
            0,
            0,
            0,
            greeting=greeting,
            match_reason=f"岗位判断失败，已跳过: {exc}",
            risks=[str(exc)],
        )


def analyzeJob(
    job: dict[str, str],
    user_detail: str,
    greeting: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Backward-compatible wrapper."""
    return analyze_job(job, user_detail, greeting, profile)
