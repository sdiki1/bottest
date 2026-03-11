from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.models import Question


def start_test_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Начать тест", callback_data="start_test")],
        ]
    )


def question_keyboard(attempt_id: int, question: Question) -> InlineKeyboardMarkup:
    rows = []
    for option in sorted(question.options, key=lambda opt: opt.position):
        rows.append(
            [
                InlineKeyboardButton(
                    text=option.text,
                    callback_data=f"answer:{attempt_id}:{question.id}:{option.id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)
