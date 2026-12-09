"""Standalone smoke script exercising all 4 real Gemini API methods once.

Usage:
    GEMINI_API_KEY=... python scripts/smoke_gemini.py
"""

import os
import sys

from app.config import get_settings
from app.services.gemini import RealGeminiClient


def main() -> int:
    settings = get_settings()
    if not settings.gemini_api_key:
        print("ERROR: GEMINI_API_KEY environment variable is required.", file=sys.stderr)
        return 1

    client = RealGeminiClient(
        api_key=settings.gemini_api_key,
        models=settings.gemini_fallback_models,
        timeout_seconds=settings.gemini_timeout_seconds,
    )

    print("1. Calling extract_attributes...")
    attrs = client.extract_attributes(
        description="Black Sony WH-1000XM5 headphones in a gray zip case",
        location_label="Central Library",
    )
    print("   Extracted:", attrs.model_dump())

    print("2. Calling score_candidates...")
    scores = client.score_candidates(
        target={
            "id": 1,
            "kind": "lost",
            "category": "electronics",
            "color": attrs.color,
            "brand": attrs.brand,
            "distinguishing_marks": attrs.distinguishing_marks,
            "description": "Lost black Sony WH-1000XM5 headphones in a gray case",
            "location_label": "Central Library",
            "occurred_at": "2026-12-09T10:00:00+00:00",
        },
        candidates=[
            {
                "id": 2,
                "category": "electronics",
                "color": "black",
                "brand": "Sony",
                "distinguishing_marks": "gray zip case",
                "description": "Found black Sony noise-canceling headphones in gray case",
                "location_label": "Central Library Bench",
                "occurred_at": "2026-12-09T11:30:00+00:00",
            }
        ],
    )
    print("   Scores:", [s.model_dump() for s in scores])

    found_item = {
        "category": "electronics",
        "color": "black",
        "brand": "Sony",
        "location_label": "Central Library Bench",
        "distinguishing_marks": "gray zip case",
        "description": "Found black Sony noise-canceling headphones in gray case",
        "private_detail": (
            "Small yellow star sticker inside the left earcup; "
            "braided red USB-C cable in the mesh pocket; "
            "initials B.K. written on the inner headband."
        ),
    }

    print("3. Calling generate_questions...")
    questions = client.generate_questions(found_item)
    for idx, q in enumerate(questions, start=1):
        print(f"   Q{idx}: {q.question}")
        print(f"       Expected answer: {q.expected_answer}")

    print("4. Calling grade_answers...")
    grade = client.grade_answers(
        questions=questions,
        answers=[q.expected_answer for q in questions],
        found_item=found_item,
    )
    print("   Grade:", grade.model_dump())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
