import asyncio
import json
import logging
from pathlib import Path
from typing import Callable

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from domain.errors import PublicationError
from domain.models import Publication

logger = logging.getLogger(__name__)


class SearchState(StatesGroup):
    waiting_for_query = State()


def menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Поиск по названию", callback_data="search:title"),
         InlineKeyboardButton(text="Поиск по автору", callback_data="search:author")],
        [InlineKeyboardButton(text="Поиск по DOI", callback_data="search:doi"),
         InlineKeyboardButton(text="Избранное", callback_data="saved:show")],
        [InlineKeyboardButton(text="Настройки", callback_data="settings:show")],
    ])


def publication_text(pub: Publication) -> str:
    authors = ", ".join(a.full_name for a in pub.authors if a.full_name) or "не указаны"
    parts = [
        f"<b>{_escape(pub.title)}</b>",
        f"Авторы: {_escape(authors)}",
        f"Год: {_escape(pub.year or 'не указан')}",
        f"Журнал: {_escape(pub.journal or 'не указан')}",
        f"Издатель: {_escape(pub.publisher or 'не указан')}",
        f"DOI: <code>{_escape(pub.doi)}</code>",
    ]
    if pub.citation_count is not None:
        parts.append(f"Цитирования Crossref: {pub.citation_count}")
    if pub.url:
        parts.append(f'<a href="{_escape(pub.url)}">Открыть публикацию</a>')
    if pub.abstract:
        parts.append("Аннотация: " + _escape(pub.abstract[:500]))
    return "\n".join(parts)


def _escape(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def result_keyboard(index: int, total: int, doi: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="☆ Сохранить", callback_data=f"save:{index}")]]
    nav = []
    if index > 0:
        nav.append(InlineKeyboardButton(text="←", callback_data=f"result:{index - 1}"))
    nav.append(InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"))
    if index + 1 < total:
        nav.append(InlineKeyboardButton(text="→", callback_data=f"result:{index + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def create_router(service_factory: Callable) -> Router:
    router = Router()
    # Search results are scoped by Telegram user ID, not shared between users.
    results: dict[int, list[Publication]] = {}

    def service_for(user_id: int):
        return service_factory(user_id)

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        await message.answer(
            "Привет! Я справочник научных публикаций. Ищу записи в Crossref, "
            "показываю библиографические данные и сохраняю избранное.",
            reply_markup=menu_keyboard(),
        )

    @router.message(Command("help"))
    async def help_command(message: Message):
        await message.answer(
            "Выберите поиск по названию, автору или DOI. Результаты можно сохранять "
            "в личное избранное. Команда /start открывает главное меню.",
            reply_markup=menu_keyboard(),
        )

    @router.callback_query(F.data == "menu")
    async def show_menu(callback: CallbackQuery, state: FSMContext):
        await state.clear()
        await callback.message.answer("Главное меню:", reply_markup=menu_keyboard())
        await callback.answer()

    @router.callback_query(F.data.startswith("search:"))
    async def begin_search(callback: CallbackQuery, state: FSMContext):
        kind = callback.data.split(":", 1)[1]
        await state.update_data(search_kind=kind)
        await state.set_state(SearchState.waiting_for_query)
        prompts = {
            "title": "Введите название или часть названия публикации:",
            "author": "Введите имя или фамилию автора:",
            "doi": "Отправьте DOI или ссылку doi.org:",
        }
        await callback.message.answer(prompts[kind] + "\nДля отмены отправьте /start.")
        await callback.answer()

    @router.message(SearchState.waiting_for_query)
    async def perform_search(message: Message, state: FSMContext):
        query = (message.text or "").strip()
        if not query:
            await message.answer("Нужен текстовый запрос. Попробуйте ещё раз.")
            return
        data = await state.get_data()
        kind = data.get("search_kind")
        service = service_for(message.from_user.id)
        try:
            if kind == "title":
                found = await asyncio.to_thread(service.search_by_title, query, 8)
            elif kind == "author":
                found = await asyncio.to_thread(service.search_by_author, query, 8)
            else:
                publication = await asyncio.to_thread(service.get_by_doi, query)
                found = [publication]
            results[message.from_user.id] = found
            await state.clear()
            if not found:
                await message.answer("Ничего не найдено. Попробуйте изменить запрос.", reply_markup=menu_keyboard())
                return
            await send_result(message, found, 0)
        except PublicationError as exc:
            await state.clear()
            await message.answer(f"Не удалось выполнить поиск: {_escape(str(exc))}", reply_markup=menu_keyboard())
        except Exception:
            logger.exception("Unexpected search error")
            await state.clear()
            await message.answer("Произошла непредвиденная ошибка. Попробуйте позже.", reply_markup=menu_keyboard())

    async def send_result(message: Message, found: list[Publication], index: int):
        publication = found[index]
        await message.answer(
            f"Найдено публикаций: {len(found)}\n\n{publication_text(publication)}",
            reply_markup=result_keyboard(index, len(found), publication.doi),
            disable_web_page_preview=True,
        )

    @router.callback_query(F.data.startswith("result:"))
    async def navigate_results(callback: CallbackQuery):
        user_id = callback.from_user.id
        found = results.get(user_id, [])
        index = int(callback.data.split(":", 1)[1])
        if not 0 <= index < len(found):
            await callback.answer("Результаты поиска устарели. Выполните поиск заново.", show_alert=True)
            return
        pub = found[index]
        await callback.message.edit_text(
            f"Найдено публикаций: {len(found)}\n\n{publication_text(pub)}",
            reply_markup=result_keyboard(index, len(found), pub.doi),
            disable_web_page_preview=True,
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("save:"))
    async def save_result(callback: CallbackQuery):
        found = results.get(callback.from_user.id, [])
        index = int(callback.data.split(":", 1)[1])
        if not 0 <= index < len(found):
            await callback.answer("Результат устарел. Выполните поиск заново.", show_alert=True)
            return
        try:
            await asyncio.to_thread(service_for(callback.from_user.id).save, found[index])
            await callback.answer("Публикация сохранена в избранное.")
        except PublicationError as exc:
            await callback.answer(str(exc)[:180], show_alert=True)
        except Exception:
            logger.exception("Could not save publication")
            await callback.answer("Не удалось сохранить публикацию.", show_alert=True)

    @router.callback_query(F.data == "saved:show")
    async def show_saved(callback: CallbackQuery):
        try:
            saved = await asyncio.to_thread(service_for(callback.from_user.id).list_saved)
            if not saved:
                await callback.message.answer("Избранное пока пусто.", reply_markup=menu_keyboard())
            else:
                for pub in saved[:10]:
                    keyboard = InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text="Удалить", callback_data=f"delete:{_callback_doi(pub.doi)}")]
                    ])
                    await callback.message.answer(publication_text(pub), reply_markup=keyboard, disable_web_page_preview=True)
                if len(saved) > 10:
                    await callback.message.answer(f"Показаны первые 10 из {len(saved)} записей.")
        except PublicationError as exc:
            await callback.message.answer(f"Ошибка каталога: {_escape(str(exc))}")
        except Exception:
            logger.exception("Could not load saved publications")
            await callback.message.answer("Не удалось прочитать избранное.")
        await callback.answer()

    @router.callback_query(F.data.startswith("delete:"))
    async def delete_saved(callback: CallbackQuery):
        doi = callback.data.split(":", 1)[1]
        # Callback payload is deliberately short; resolve the DOI from this user's catalogue.
        try:
            saved = await asyncio.to_thread(service_for(callback.from_user.id).list_saved)
            publication = next((p for p in saved if _callback_doi(p.doi) == doi), None)
            if publication and await asyncio.to_thread(service_for(callback.from_user.id).remove_saved, publication.doi):
                await callback.message.edit_text("Запись удалена из избранного.")
                await callback.answer("Удалено.")
            else:
                await callback.answer("Запись не найдена.", show_alert=True)
        except Exception:
            logger.exception("Could not delete saved publication")
            await callback.answer("Не удалось удалить запись.", show_alert=True)

    @router.callback_query(F.data == "settings:show")
    async def settings(callback: CallbackQuery):
        settings_path = _user_dir(callback.from_user.id) / "settings.json"
        prefs = _read_settings(settings_path)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"Количество результатов: {prefs['rows']}", callback_data="settings:rows")],
            [InlineKeyboardButton(text="В меню", callback_data="menu")],
        ])
        await callback.message.answer("Пользовательские настройки:", reply_markup=keyboard)
        await callback.answer()

    @router.callback_query(F.data == "settings:rows")
    async def change_rows(callback: CallbackQuery):
        path = _user_dir(callback.from_user.id) / "settings.json"
        prefs = _read_settings(path)
        prefs["rows"] = 10 if prefs["rows"] == 5 else 5
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
        await callback.message.answer(f"Теперь в поиске будет отображаться до {prefs['rows']} результатов.", reply_markup=menu_keyboard())
        await callback.answer("Настройка сохранена.")

    @router.callback_query(F.data == "noop")
    async def noop(callback: CallbackQuery):
        await callback.answer()

    return router


def _callback_doi(doi: str) -> str:
    # Crossref DOIs are usually longer than Telegram's callback data budget.
    import hashlib
    return hashlib.sha1(doi.encode("utf-8")).hexdigest()[:16]


def _user_dir(user_id: int) -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "users" / str(user_id)


def _read_settings(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = int(data.get("rows", 5))
        return {"rows": rows if rows in (5, 10) else 5}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"rows": 5}
