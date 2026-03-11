from datetime import datetime, timezone

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Attempt, Question, QuestionOption, User, UserAnswer


def attempts_ranking_stmt() -> Select[tuple[Attempt]]:
    return (
        select(Attempt)
        .options(selectinload(Attempt.user))
        .where(Attempt.is_finished.is_(True))
        .order_by(
            Attempt.score.desc(),
            Attempt.duration_seconds.asc().nulls_last(),
            Attempt.completed_at.asc().nulls_last(),
            Attempt.id.asc(),
        )
    )


async def get_or_create_user(
    session: AsyncSession,
    telegram_id: int,
    username: str | None,
    first_name: str | None,
) -> User:
    user = (
        await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
    ).scalar_one_or_none()

    if user is None:
        user = User(
            telegram_id=telegram_id,
            username=username,
            first_name=first_name,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user

    if user.username != username or user.first_name != first_name:
        user.username = username
        user.first_name = first_name
        await session.commit()

    return user


async def get_latest_attempt(session: AsyncSession, user_id: int) -> Attempt | None:
    return (
        await session.execute(
            select(Attempt)
            .where(Attempt.user_id == user_id)
            .order_by(Attempt.started_at.desc(), Attempt.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def count_active_questions(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count(Question.id)).where(Question.is_active.is_(True))
    )
    return result.scalar_one()


async def create_attempt(session: AsyncSession, user_id: int, total_questions: int) -> Attempt:
    attempt = Attempt(
        user_id=user_id,
        started_at=datetime.now(timezone.utc),
        total_questions=total_questions,
        current_question=1,
        score=0,
        is_finished=False,
    )
    session.add(attempt)
    await session.commit()
    await session.refresh(attempt)
    return attempt


async def get_question_by_index(
    session: AsyncSession,
    index: int,
) -> Question | None:
    if index <= 0:
        return None

    return (
        await session.execute(
            select(Question)
            .options(selectinload(Question.options))
            .where(Question.is_active.is_(True))
            .order_by(Question.position.asc())
            .offset(index - 1)
            .limit(1)
        )
    ).scalar_one_or_none()


async def get_attempt_by_id(session: AsyncSession, attempt_id: int) -> Attempt | None:
    return (
        await session.execute(
            select(Attempt)
            .options(selectinload(Attempt.user), selectinload(Attempt.answers))
            .where(Attempt.id == attempt_id)
        )
    ).scalar_one_or_none()


async def get_option_by_id(session: AsyncSession, option_id: int) -> QuestionOption | None:
    return (
        await session.execute(select(QuestionOption).where(QuestionOption.id == option_id))
    ).scalar_one_or_none()


async def is_question_already_answered(
    session: AsyncSession,
    attempt_id: int,
    question_id: int,
) -> bool:
    existing = (
        await session.execute(
            select(UserAnswer.id).where(
                UserAnswer.attempt_id == attempt_id,
                UserAnswer.question_id == question_id,
            )
        )
    ).scalar_one_or_none()
    return existing is not None


async def save_answer(
    session: AsyncSession,
    attempt: Attempt,
    question: Question,
    option: QuestionOption,
) -> Attempt:
    answer = UserAnswer(
        attempt_id=attempt.id,
        question_id=question.id,
        selected_option_id=option.id,
        is_correct=option.is_correct,
    )
    session.add(answer)

    if option.is_correct:
        attempt.score += 1

    attempt.current_question += 1
    if attempt.current_question > attempt.total_questions:
        attempt.is_finished = True
        attempt.completed_at = datetime.now(timezone.utc)
        attempt.duration_seconds = int((attempt.completed_at - attempt.started_at).total_seconds())

    await session.commit()
    await session.refresh(attempt)
    return attempt


async def finalize_attempt(session: AsyncSession, attempt: Attempt) -> Attempt:
    if not attempt.is_finished:
        attempt.is_finished = True
        attempt.completed_at = datetime.now(timezone.utc)
        attempt.duration_seconds = int((attempt.completed_at - attempt.started_at).total_seconds())
        await session.commit()
        await session.refresh(attempt)
    return attempt
