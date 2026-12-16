"""Telegram bot for searching scholarly publications and authors via OpenAlex."""

from __future__ import annotations

import html
import logging
import os
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


class Database:
    """Small SQLite storage for per-user bot preferences."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        import sqlite3

        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id INTEGER PRIMARY KEY,
                    default_mode TEXT NOT NULL DEFAULT 'work',
                    results_limit INTEGER NOT NULL DEFAULT 5,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def ensure_user(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO user_settings(user_id) VALUES (?)",
                (user_id,),
            )

    def get_settings(self, user_id: int) -> dict[str, Any]:
        self.ensure_user(user_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT default_mode, results_limit FROM user_settings WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return dict(row)

    def update_setting(self, user_id: int, field: str, value: Any) -> None:
        # The column name is selected internally, never taken from user input.
        allowed = {"default_mode", "results_limit"}
        if field not in allowed:
            raise ValueError("Unsupported settings field")
        self.ensure_user(user_id)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE user_settings SET {field} = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
                (value, user_id),
            )


class OpenAlexClient:
    """Async client for the OpenAlex REST API."""

    BASE_URL = "https://api.openalex.org"

    def __init__(self, api_key: str | None = None, mailto: str | None = None) -> None:
        self.api_key = api_key
        self.mailto = mailto
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": "ScientificPublicationsTelegramBot/1.0"},
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def _get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_params = dict(params or {})
        if self.api_key:
            request_params["api_key"] = self.api_key
        if self.mailto:
            request_params["mailto"] = self.mailto

        try:
            response = await self.client.get(f"{self.BASE_URL}/{endpoint.lstrip('/')}", params=request_params)
            if response.status_code == 429:
                raise RuntimeError("OpenAlex временно ограничил частоту запросов. Попробуй чуть позже.")
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise RuntimeError("API вернул данные в неожиданном формате.")
            return payload
        except httpx.TimeoutException as exc:
            raise RuntimeError("Сервис OpenAlex не ответил вовремя. Повтори запрос позже.") from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("OpenAlex HTTP error: %s", exc.response.status_code)
            raise RuntimeError("Не удалось получить данные из OpenAlex. Попробуй позже.") from exc
        except httpx.RequestError as exc:
            logger.warning("OpenAlex connection error: %s", exc)
            raise RuntimeError("Нет соединения с OpenAlex. Проверь интернет и повтори запрос.") from exc
        except ValueError as exc:
            raise RuntimeError("OpenAlex вернул некорректный JSON.") from exc

    async def search_works(self, text: str, limit: int) -> list[dict[str, Any]]:
        data = await self._get("works", {"search": text, "per_page": limit})
        return data.get("results", [])

    async def search_authors(self, text: str, limit: int) -> list[dict[str, Any]]:
        data = await self._get("authors", {"search": text, "per_page": limit})
        return data.get("results", [])

    async def get_work(self, openalex_id: str) -> dict[str, Any]:
        return await self._get(f"works/{openalex_id}")

    async def get_author(self, openalex_id: str) -> dict[str, Any]:
        return await self._get(f"authors/{openalex_id}")


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Искать публикацию", callback_data="search:work")],
            [InlineKeyboardButton("Искать автора", callback_data="search:author")],
            [InlineKeyboardButton("Настройки", callback_data="settings")],
        ]
    )


def settings_keyboard(settings: dict[str, Any]) -> InlineKeyboardMarkup:
    mode_label = "публикации" if settings["default_mode"] == "work" else "авторы"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"Режим по умолчанию: {mode_label}", callback_data="settings:mode")],
            [InlineKeyboardButton(f"Количество результатов: {settings['results_limit']}", callback_data="settings:limit")],
            [InlineKeyboardButton("В меню", callback_data="menu")],
        ]
    )


def openalex_short_id(url_or_id: str) -> str:
    return str(url_or_id).rstrip("/").split("/")[-1]


def truncate(value: str, length: int = 58) -> str:
    value = " ".join((value or "Без названия").split())
    return value if len(value) <= length else value[: length - 1] + "…"


def work_summary(work: dict[str, Any], index: int) -> str:
    title = html.escape(truncate(work.get("display_name") or work.get("title") or "Без названия", 180))
    year = work.get("publication_year") or "год не указан"
    citations = work.get("cited_by_count", 0)
    authors = [
        item.get("author", {}).get("display_name")
        for item in (work.get("authorships") or [])[:3]
        if item.get("author", {}).get("display_name")
    ]
    authors_text = html.escape(truncate(", ".join(authors) if authors else "авторы не указаны", 140))
    source = (work.get("primary_location") or {}).get("source") or {}
    journal = html.escape(source.get("display_name") or "источник не указан")
    return (
        f"<b>{index}. {title}</b>\n"
        f"Год: {year} · Цитирования: {citations}\n"
        f"Авторы: {authors_text}\n"
        f"Издание: {journal}"
    )


def author_summary(author: dict[str, Any], index: int) -> str:
    name = html.escape(author.get("display_name") or "Имя не указано")
    works = author.get("works_count", 0)
    citations = author.get("cited_by_count", 0)
    institution = "не указана"
    institutions = author.get("last_known_institutions") or []
    if institutions:
        institution = institutions[0].get("display_name") or institution
    return (
        f"<b>{index}. {name}</b>\n"
        f"Публикаций: {works} · Цитирований: {citations}\n"
        f"Организация: {html.escape(institution)}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user:
        context.application.bot_data["db"].ensure_user(user.id)
    context.user_data.pop("search_mode", None)
    await update.effective_message.reply_text(
        "Привет! Я бот для поиска научных публикаций и исследователей.\n\n"
        "Выбери тип поиска или используй команды /paper и /author.\n"
        "Данные получаю из OpenAlex.",
        reply_markup=main_keyboard(),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Команды:\n"
        "/start — главное меню\n"
        "/paper запрос — поиск публикации\n"
        "/author запрос — поиск автора\n"
        "/settings — настройки\n"
        "/help — помощь\n\n"
        "Можно также нажать кнопку поиска и отправить название, DOI, фамилию или ключевые слова."
    )


async def show_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings = context.application.bot_data["db"].get_settings(update.effective_user.id)
    await update.effective_message.reply_text(
        "Настройки сохраняются отдельно для каждого пользователя.",
        reply_markup=settings_keyboard(settings),
    )


async def prompt_for_search(update: Update, context: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    context.user_data["search_mode"] = mode
    kind = "публикации: название, DOI или ключевые слова" if mode == "work" else "автора: имя или фамилия"
    await update.effective_message.reply_text(f"Отправь запрос для поиска {kind}.")


async def paper_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.args:
        await perform_search(update, context, "work", " ".join(context.args))
    else:
        await prompt_for_search(update, context, "work")


async def author_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.args:
        await perform_search(update, context, "author", " ".join(context.args))
    else:
        await prompt_for_search(update, context, "author")


async def perform_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    mode: str,
    search_text: str,
) -> None:
    if len(search_text) > 250:
        await update.effective_message.reply_text("Запрос слишком длинный. Сократи его до 250 символов.")
        return
    settings = context.application.bot_data["db"].get_settings(update.effective_user.id)
    api: OpenAlexClient = context.application.bot_data["openalex"]
    wait_message = await update.effective_message.reply_text("Ищу в OpenAlex…")
    try:
        if mode == "work":
            results = await api.search_works(search_text, settings["results_limit"])
            if not results:
                await wait_message.edit_text("Публикации не найдены. Попробуй изменить запрос.")
                return
            lines = [work_summary(item, i) for i, item in enumerate(results, start=1)]
            buttons = [
                [InlineKeyboardButton(truncate(item.get("display_name") or item.get("title") or f"Публикация {i}"), callback_data=f"work:{openalex_short_id(item['id'])}")]
                for i, item in enumerate(results, start=1)
                if item.get("id")
            ]
            await wait_message.edit_text(
                "<b>Результаты поиска публикаций</b>\n\n" + "\n\n".join(lines),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
            )
        else:
            results = await api.search_authors(search_text, settings["results_limit"])
            if not results:
                await wait_message.edit_text("Авторы не найдены. Попробуй изменить запрос.")
                return
            lines = [author_summary(item, i) for i, item in enumerate(results, start=1)]
            buttons = [
                [InlineKeyboardButton(truncate(item.get("display_name") or f"Автор {i}"), callback_data=f"author:{openalex_short_id(item['id'])}")]
                for i, item in enumerate(results, start=1)
                if item.get("id")
            ]
            await wait_message.edit_text(
                "<b>Результаты поиска авторов</b>\n\n" + "\n\n".join(lines),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
            )
    except RuntimeError as exc:
        await wait_message.edit_text(str(exc))
    except Exception:
        logger.exception("Unexpected search error")
        await wait_message.edit_text("Произошла непредвиденная ошибка при поиске. Попробуй ещё раз.")


async def text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.effective_message.text or "").strip()
    if not text:
        return
    mode = context.user_data.get("search_mode")
    if mode not in {"work", "author"}:
        settings = context.application.bot_data["db"].get_settings(update.effective_user.id)
        mode = settings["default_mode"]
    await perform_search(update, context, mode, text)


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    db: Database = context.application.bot_data["db"]

    if data == "menu":
        context.user_data.pop("search_mode", None)
        await query.message.reply_text("Главное меню:", reply_markup=main_keyboard())
        return
    if data == "settings":
        settings = db.get_settings(query.from_user.id)
        await query.message.reply_text(
            "Настройки сохраняются отдельно для каждого пользователя.",
            reply_markup=settings_keyboard(settings),
        )
        return
    if data.startswith("search:"):
        mode = data.split(":", 1)[1]
        if mode in {"work", "author"}:
            await prompt_for_search(update, context, mode)
        return
    if data == "settings:mode":
        settings = db.get_settings(query.from_user.id)
        new_mode = "author" if settings["default_mode"] == "work" else "work"
        db.update_setting(query.from_user.id, "default_mode", new_mode)
        settings = db.get_settings(query.from_user.id)
        await query.message.reply_text("Режим поиска по умолчанию обновлён.", reply_markup=settings_keyboard(settings))
        return
    if data == "settings:limit":
        settings = db.get_settings(query.from_user.id)
        new_limit = 10 if settings["results_limit"] == 5 else 5
        db.update_setting(query.from_user.id, "results_limit", new_limit)
        settings = db.get_settings(query.from_user.id)
        await query.message.reply_text("Количество результатов обновлено.", reply_markup=settings_keyboard(settings))
        return

    api: OpenAlexClient = context.application.bot_data["openalex"]
    try:
        if data.startswith("work:"):
            work = await api.get_work(data.split(":", 1)[1])
            authors = [
                item.get("author", {}).get("display_name")
                for item in (work.get("authorships") or [])
                if item.get("author", {}).get("display_name")
            ]
            source = (work.get("primary_location") or {}).get("source") or {}
            doi = work.get("doi")
            doi_line = f"\nDOI: {html.escape(doi)}" if doi else ""
            oa = (work.get("open_access") or {}).get("is_oa")
            details = (
                f"<b>{html.escape(work.get('display_name') or work.get('title') or 'Без названия')}</b>\n\n"
                f"Год: {work.get('publication_year') or 'не указан'}\n"
                f"Тип: {html.escape(str(work.get('type') or 'не указан'))}\n"
                f"Авторы: {html.escape(', '.join(authors) if authors else 'не указаны')}\n"
                f"Издание: {html.escape(source.get('display_name') or 'не указано')}\n"
                f"Цитирования: {work.get('cited_by_count', 0)}\n"
                f"Открытый доступ: {'да' if oa else 'нет/неизвестно'}"
                f"{doi_line}\n"
                f"<a href=\"{html.escape(work.get('id') or 'https://openalex.org')}\">Страница в OpenAlex</a>"
            )
        elif data.startswith("author:"):
            author = await api.get_author(data.split(":", 1)[1])
            institutions = author.get("last_known_institutions") or []
            institution = institutions[0].get("display_name") if institutions else "не указана"
            orcid = author.get("orcid")
            orcid_line = f"\nORCID: {html.escape(orcid)}" if orcid else ""
            details = (
                f"<b>{html.escape(author.get('display_name') or 'Имя не указано')}</b>\n\n"
                f"Публикаций: {author.get('works_count', 0)}\n"
                f"Цитирований: {author.get('cited_by_count', 0)}\n"
                f"Индекс Хирша (h-index): {author.get('summary_stats', {}).get('h_index', 'нет данных')}\n"
                f"Организация: {html.escape(institution or 'не указана')}"
                f"{orcid_line}\n"
                f"<a href=\"{html.escape(author.get('id') or 'https://openalex.org')}\">Страница в OpenAlex</a>"
            )
        else:
            return
        await query.message.reply_text(details, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except RuntimeError as exc:
        await query.message.reply_text(str(exc))
    except Exception:
        logger.exception("Unexpected details error")
        await query.message.reply_text("Не удалось открыть карточку. Попробуй позже.")


async def post_init(application: Application) -> None:
    database_path = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "users.sqlite3"))
    application.bot_data["db"] = Database(database_path)
    application.bot_data["openalex"] = OpenAlexClient(
        api_key=os.getenv("OPENALEX_API_KEY") or None,
        mailto=os.getenv("OPENALEX_MAILTO") or None,
    )
    logger.info("Bot initialized")


async def post_shutdown(application: Application) -> None:
    api: OpenAlexClient | None = application.bot_data.get("openalex")
    if api:
        await api.close()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Unhandled Telegram bot error", exc_info=context.error)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit(
            "Не задан TELEGRAM_BOT_TOKEN. Создай файл .env по образцу .env.example."
        )

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("paper", paper_command))
    application.add_handler(CommandHandler("author", author_command))
    application.add_handler(CommandHandler("settings", show_settings))
    application.add_handler(CallbackQueryHandler(callback_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_message))
    application.add_error_handler(error_handler)
    logger.info("Starting Telegram bot")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
