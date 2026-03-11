from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.models import Question, QuestionOption
from app.quiz_data import get_default_questions


async def seed_default_questions(session: AsyncSession) -> None:
    default_questions = get_default_questions()

    existing_positions = set(
        (
            await session.execute(
                select(Question.position).where(Question.position.in_([q["position"] for q in default_questions]))
            )
        ).scalars()
    )

    created = False
    for payload in default_questions:
        if payload["position"] in existing_positions:
            continue

        question = Question(
            position=payload["position"],
            text=payload["text"],
            is_active=True,
        )
        question.options = [
            QuestionOption(
                position=opt["position"],
                text=opt["text"],
                is_correct=opt["is_correct"],
            )
            for opt in payload["options"]
        ]
        session.add(question)
        created = True

    if created:
        await session.commit()


async def ensure_default_questions() -> None:
    async with SessionLocal() as session:
        await seed_default_questions(session)
