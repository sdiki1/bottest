import logging

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message
from sqlalchemy.exc import IntegrityError

from app.bot.keyboards import question_keyboard, start_test_keyboard
from app.bot.texts import INTRO_TEXT
from app.config import get_settings
from app.db import SessionLocal
from app.services.quiz import (
    count_active_questions,
    create_attempt,
    finalize_attempt,
    get_attempt_by_id,
    get_latest_attempt,
    get_option_by_id,
    get_or_create_user,
    get_question_by_index,
    is_question_already_answered,
    save_answer,
)

logger = logging.getLogger(__name__)
router = Router()
settings = get_settings()


def result_text(score: int, total: int) -> str:
    percent = round((score / total) * 100) if total else 0
    return (
        "Тест завершён\n"
        f"Ваш результат: {score} из {total}\n"
        f"Это {percent}% правильных ответов"
    )


async def send_current_question(chat_id: int, attempt_id: int, question_index: int, bot) -> None:
    async with SessionLocal() as session:
        attempt = await get_attempt_by_id(session, attempt_id)
        if attempt is None:
            await bot.send_message(chat_id, "Попытка не найдена. Нажмите /start.")
            return

        question = await get_question_by_index(session, question_index)
        if question is None:
            attempt = await finalize_attempt(session, attempt)
            await bot.send_message(chat_id, result_text(attempt.score, attempt.total_questions))
            return

        await bot.send_message(
            chat_id,
            f"Вопрос {question_index}/{attempt.total_questions}\n\n{question.text}",
            reply_markup=question_keyboard(attempt.id, question),
        )


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    async with SessionLocal() as session:
        user = await get_or_create_user(
            session,
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        latest_attempt = await get_latest_attempt(session, user.id)

    if latest_attempt and latest_attempt.is_finished and not settings.allow_multiple_attempts:
        await message.answer(
            "Вы уже прошли тест. Спасибо за участие!\n\n"
            + result_text(latest_attempt.score, latest_attempt.total_questions)
        )
        return

    await message.answer(INTRO_TEXT, reply_markup=start_test_keyboard())


@router.callback_query(F.data == "start_test")
async def start_test(callback: CallbackQuery) -> None:
    await callback.answer()

    async with SessionLocal() as session:
        user = await get_or_create_user(
            session,
            telegram_id=callback.from_user.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
        )
        latest_attempt = await get_latest_attempt(session, user.id)

        if latest_attempt and latest_attempt.is_finished and not settings.allow_multiple_attempts:
            await callback.message.answer(
                "Вы уже прошли тест. Повторная попытка отключена.\n\n"
                + result_text(latest_attempt.score, latest_attempt.total_questions)
            )
            return

        if latest_attempt and not latest_attempt.is_finished:
            attempt = latest_attempt
        else:
            total_questions = await count_active_questions(session)
            if total_questions == 0:
                await callback.message.answer("Тест пока не настроен: нет активных вопросов.")
                return
            attempt = await create_attempt(session, user.id, total_questions)

    await callback.message.answer("Поехали! ✅")
    await send_current_question(
        chat_id=callback.message.chat.id,
        attempt_id=attempt.id,
        question_index=attempt.current_question,
        bot=callback.bot,
    )


@router.callback_query(F.data.startswith("answer:"))
async def process_answer(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer("Некорректные данные ответа.", show_alert=True)
        return

    _, attempt_id_str, question_id_str, option_id_str = parts
    try:
        attempt_id = int(attempt_id_str)
        question_id = int(question_id_str)
        option_id = int(option_id_str)
    except ValueError:
        await callback.answer("Некорректный идентификатор ответа.", show_alert=True)
        return

    async with SessionLocal() as session:
        attempt = await get_attempt_by_id(session, attempt_id)
        if attempt is None:
            await callback.answer("Попытка не найдена.", show_alert=True)
            return

        if attempt.user.telegram_id != callback.from_user.id:
            await callback.answer("Это не ваша попытка.", show_alert=True)
            return

        if attempt.is_finished:
            await callback.answer("Тест уже завершён.", show_alert=True)
            return

        current_question = await get_question_by_index(session, attempt.current_question)
        if current_question is None:
            attempt = await finalize_attempt(session, attempt)
            await callback.answer("Тест завершён.")
            await callback.message.answer(result_text(attempt.score, attempt.total_questions))
            return

        if current_question.id != question_id:
            await callback.answer("Ответ уже зафиксирован, двигайтесь дальше.")
            return

        if await is_question_already_answered(session, attempt.id, question_id):
            await callback.answer("Ответ уже зафиксирован.")
            return

        option = await get_option_by_id(session, option_id)
        if option is None or option.question_id != current_question.id:
            await callback.answer("Выбран неверный вариант.", show_alert=True)
            return

        try:
            attempt = await save_answer(session, attempt, current_question, option)
        except IntegrityError:
            logger.warning("Duplicate answer caught for attempt=%s question=%s", attempt.id, question_id)
            await session.rollback()
            await callback.answer("Ответ уже зафиксирован.")
            return

    await callback.answer("Ответ принят")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass

    if attempt.is_finished:
        await callback.message.answer(result_text(attempt.score, attempt.total_questions))
    else:
        await send_current_question(
            chat_id=callback.message.chat.id,
            attempt_id=attempt.id,
            question_index=attempt.current_question,
            bot=callback.bot,
        )
