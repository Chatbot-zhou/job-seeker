"""Small-batch salary-gate evaluation with a fixed job description."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import Config  # noqa: E402
from core import analyze_job  # noqa: E402

DEFAULT_DETAIL = (
    "负责企业AI应用开发，基于LangChain、RAG、Agent搭建知识库和智能体，"
    "要求本科及以上，1-3年经验，熟悉Python、FastAPI。"
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--floor", type=int, default=None)
    parser.add_argument(
        "--salaries",
        default="4-8K,8-12K,10-14K,15-20K·14薪,面议",
        help="逗号分隔的薪资样本",
    )
    args = parser.parse_args()
    if args.floor is not None:
        Config.salary_min_k = args.floor
    from cache import cache

    cache.load()
    user_detail = cache.user_detail
    if not user_detail.strip():
        raise SystemExit("用户画像为空，请先完成首次配置")

    output = []
    for salary in [item.strip() for item in args.salaries.split(",") if item.strip()]:
        result = analyze_job(
            {
                "title": "AI应用开发工程师",
                "company": "薪资测试",
                "salary": salary,
                "city": "西安",
                "detail": DEFAULT_DETAIL,
            },
            user_detail,
        )
        output.append(
            {
                "salary": salary,
                "total_score": result["total_score"],
                "recommendation": result["recommendation"],
                "salary_score": result.get("salary_score"),
                "salary_low_k": result.get("salary_low_k"),
                "salary_note": result.get("salary_note"),
                "risks": result.get("risks"),
            }
        )
        print(
            salary,
            "total=",
            result["total_score"],
            result["recommendation"],
            "salary=",
            result.get("salary_score"),
            result.get("salary_note"),
        )

    out_dir = ROOT / "data" / "evals" / "salary-batch"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"salary-batch-{stamp}.json"
    path.write_text(
        json.dumps(
            {"floor": Config.salary_min_k, "allow_negotiable": Config.salary_allow_negotiable, "results": output},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("WROTE", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
