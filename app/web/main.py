import csv
import io
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db import get_db_session, init_db
from app.models import Attempt, Question, UserAnswer
from app.services.quiz import attempts_ranking_stmt
from app.services.seed import ensure_default_questions

BASE_DIR = Path(__file__).resolve().parent
settings = get_settings()
security = HTTPBasic()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    await ensure_default_questions()
    yield


app = FastAPI(title="HR Brand Quiz Admin", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def verify_admin(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    valid_user = secrets.compare_digest(credentials.username, settings.admin_username)
    valid_password = secrets.compare_digest(credentials.password, settings.admin_password)

    if not (valid_user and valid_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


@app.get("/", response_class=HTMLResponse)
async def index(_: str = Depends(verify_admin)) -> RedirectResponse:
    return RedirectResponse(url="/results", status_code=status.HTTP_302_FOUND)


@app.get("/results", response_class=HTMLResponse)
async def results_page(
    request: Request,
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    all_attempts = (await session.execute(attempts_ranking_stmt())).scalars().all()
    attempts = []
    seen_users = set()
    for attempt in all_attempts:
        if attempt.user_id in seen_users:
            continue
        seen_users.add(attempt.user_id)
        attempts.append(attempt)

    rows = []
    for rank, attempt in enumerate(attempts, start=1):
        username = attempt.user.username or attempt.user.first_name or str(attempt.user.telegram_id)
        rows.append(
            {
                "rank": rank,
                "attempt": attempt,
                "username": username,
                "telegram_id": attempt.user.telegram_id,
                "percent": attempt.percent,
            }
        )

    winner = rows[0] if rows else None
    return templates.TemplateResponse(
        "results.html",
        {
            "request": request,
            "rows": rows,
            "winner": winner,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    )


@app.get("/results.csv")
async def results_csv(
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    all_attempts = (await session.execute(attempts_ranking_stmt())).scalars().all()
    attempts = []
    seen_users = set()
    for attempt in all_attempts:
        if attempt.user_id in seen_users:
            continue
        seen_users.add(attempt.user_id)
        attempts.append(attempt)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "rank",
            "telegram_id",
            "username",
            "score",
            "total_questions",
            "percent",
            "duration_seconds",
            "started_at",
            "completed_at",
        ]
    )

    for rank, attempt in enumerate(attempts, start=1):
        writer.writerow(
            [
                rank,
                attempt.user.telegram_id,
                attempt.user.username or attempt.user.first_name or "",
                attempt.score,
                attempt.total_questions,
                attempt.percent,
                attempt.duration_seconds,
                attempt.started_at.isoformat() if attempt.started_at else "",
                attempt.completed_at.isoformat() if attempt.completed_at else "",
            ]
        )

    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="results.csv"'},
    )


@app.get("/attempts/{attempt_id}", response_class=HTMLResponse)
async def attempt_detail(
    attempt_id: int,
    request: Request,
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    attempt = (
        await session.execute(
            select(Attempt)
            .options(
                selectinload(Attempt.user),
                selectinload(Attempt.answers).selectinload(UserAnswer.question),
                selectinload(Attempt.answers).selectinload(UserAnswer.selected_option),
            )
            .where(Attempt.id == attempt_id)
        )
    ).scalar_one_or_none()

    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found")

    sorted_answers = sorted(
        attempt.answers,
        key=lambda answer: answer.question.position if answer.question else 0,
    )

    return templates.TemplateResponse(
        "attempt_detail.html",
        {
            "request": request,
            "attempt": attempt,
            "answers": sorted_answers,
        },
    )


@app.get("/questions", response_class=HTMLResponse)
async def questions_page(
    request: Request,
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    questions = (
        await session.execute(
            select(Question)
            .options(selectinload(Question.options))
            .order_by(Question.position.asc())
        )
    ).scalars().all()

    return templates.TemplateResponse(
        "questions.html",
        {
            "request": request,
            "questions": questions,
        },
    )


@app.get("/questions/{question_id}/edit", response_class=HTMLResponse)
async def edit_question_page(
    question_id: int,
    request: Request,
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    question = (
        await session.execute(
            select(Question)
            .options(selectinload(Question.options))
            .where(Question.id == question_id)
        )
    ).scalar_one_or_none()

    if question is None:
        raise HTTPException(status_code=404, detail="Question not found")

    options = sorted(question.options, key=lambda opt: opt.position)
    return templates.TemplateResponse(
        "question_edit.html",
        {
            "request": request,
            "question": question,
            "options": options,
            "error": None,
        },
    )


@app.post("/questions/{question_id}/edit", response_class=HTMLResponse)
async def edit_question_submit(
    question_id: int,
    request: Request,
    _: str = Depends(verify_admin),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    question = (
        await session.execute(
            select(Question)
            .options(selectinload(Question.options))
            .where(Question.id == question_id)
        )
    ).scalar_one_or_none()

    if question is None:
        raise HTTPException(status_code=404, detail="Question not found")

    form = await request.form()
    text = str(form.get("text", "")).strip()
    is_active = form.get("is_active") == "on"

    options = sorted(question.options, key=lambda opt: opt.position)
    option_texts = []
    selected_correct_positions = set()

    for idx, option in enumerate(options, start=1):
        value = str(form.get(f"option_{idx}", "")).strip()
        option_texts.append(value)
        if form.get(f"correct_{idx}") == "on":
            selected_correct_positions.add(option.position)

    error = None
    if not text:
        error = "Текст вопроса не может быть пустым."
    elif any(not value for value in option_texts):
        error = "Текст вариантов ответа не может быть пустым."
    elif not selected_correct_positions:
        error = "Выберите хотя бы один правильный вариант."

    if error:
        return templates.TemplateResponse(
            "question_edit.html",
            {
                "request": request,
                "question": question,
                "options": options,
                "error": error,
            },
            status_code=400,
        )

    question.text = text
    question.is_active = is_active

    for option, option_text in zip(options, option_texts, strict=False):
        option.text = option_text
        option.is_correct = option.position in selected_correct_positions

    await session.commit()

    return RedirectResponse(
        url="/questions",
        status_code=status.HTTP_303_SEE_OTHER,
    )
