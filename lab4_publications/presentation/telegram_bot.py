import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Callable

from aiogram import F, Router
from aiogram.enums import ParseMode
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
        [InlineKeyboardButton(text="По названию", callback_data="search:title"),
         InlineKeyboardButton(text="По автору", callback_data="search:author")],
        [InlineKeyboardButton(text="По DOI", callback_data="search:doi"),
         InlineKeyboardButton(text="Избранное", callback_data="saved:show")],
        [InlineKeyboardButton(text="Настройки", callback_data="settings:show")],
    ])


def _escape(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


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
        parts.append(f"Цитирования по данным Crossref: {pub.citation_count}")
    if pub.url:
        parts.append(f'<a href="{_escape(pub.url)}">Открыть публикацию</a>')
    if pub.abstract:
        parts.append("Аннотация: " + _escape(pub.abstract[:500]))
    return "\n".join(parts)


def result_keyboard(index: int, total: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="☆ Сохранить", callback_data=f"save:{index}")]]
    navigation = []
    if index > 0:
        navigation.append(InlineKeyboardButton(text="←", callback_data=f"result:{index - 1}"))
    navigation.append(InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"))
    if index + 1 < total:
        navigation.append(InlineKeyboardButton(text="→", callback_data=f"result:{index + 1}"))
    rows.append(navigation)
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _user_dir(user_id: int) -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "users" / str(user_id)


def _read_settings(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = int(data.get("rows", 5))
        return {"rows": rows if rows in (5, 10) else 5}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"rows": 5}


def create_router(service_factory: Callable) -> Router:
    router = Router()
    results: dict[int, list[Publication]] = {}

    def service_for(user_id: int):
        return service_factory(user_id)

    async def send_result(message: Message, found: list[Publication], index: int) -> None:
        publication = found[index]
        await message.answer(
            f"Найдено публикаций: {len(found)}\n\n{publication_text(publication)}",
            reply_markup=result_keyboard(index, len(found)),
            disable_web_page_preview=True,
            parse_mode=ParseMode.HTML,
        )

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        await message.answer(
            "Справочник научных публикаций. Я получаю библиографические данные "
            "из Crossref. Выберите способ поиска:",
            reply_markup=menu_keyboard(),
        )

    @router.message(Command("help"))
    async def help_command(message: Message):
        await message.answer(
            "Ищите публикации по названию, автору или DOI. Результаты можно "
            "сохранять в личное избранное. Команда /start открывает меню.",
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
            await message.answer("Отправьте текстовый запрос.")
            return

        data = await state.get_data()
        kind = data.get("search_kind")
        user_id = message.from_user.id
        service = service_for(user_id)
        rows = _read_settings(_user_dir(user_id) / "settings.json")["rows"]

        try:
            if kind == "title":
                found = await asyncio.to_thread(service.search_by_title, query, rows)
            elif kind == "author":
                found = await asyncio.to_thread(service.search_by_author, query, rows)
            elif kind == "doi":
                found = [await asyncio.to_thread(service.get_by_doi, query)]
            else:
                raise PublicationError("Неизвестный тип поиска.")

            results[user_id] = found
            await state.clear()
            if not found:
                await message.answer("Публикации не найдены.", reply_markup=menu_keyboard())
                return
            await send_result(message, found, 0)
        except PublicationError as exc:
            await state.clear()
            await message.answer(f"Ошибка поиска: {_escape(str(exc))}", reply_markup=menu_keyboard())
        except Exception:
            logger.exception("Unexpected search error")
            await state.clear()
            await message.answer("Не удалось выполнить запрос. Попробуйте позже.", reply_markup=menu_keyboard())

    @router.callback_query(F.data.startswith("result:"))
    async def navigate_results(callback: CallbackQuery):
        found = results.get(callback.from_user.id, [])
        index = int(callback.data.split(":", 1)[1])
        if not 0 <= index < len(found):
            await callback.answer("Результаты устарели. Выполните поиск заново.", show_alert=True)
            return
        publication = found[index]
        await callback.message.edit_text(
            f"Найдено публикаций: {len(found)}\n\n{publication_text(publication)}",
            reply_markup=result_keyboard(index, len(found)),
            disable_web_page_preview=True,
            parse_mode=ParseMode.HTML,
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
            await callback.answer("Сохранено в избранное.")
        except PublicationError as exc:
            await callback.answer(str(exc)[:180], show_alert=True)
        except Exception:
            logger.exception("Could not save publication")
            await callback.answer("Не удалось сохранить публикацию.", show_alert=True)

    @router.callback_query(F.data == "saved:show")
    async def show_saved(callback: CallbackQuery):
        try:
            service = service_for(callback.from_user.id)
            saved = await asyncio.to_thread(service.list_saved)
            if not saved:
                await callback.message.answer("Избранное пока пусто.", reply_markup=menu_keyboard())
            else:
                for publication in saved[:10]:
                    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="Удалить", callback_data=f"delete:{_doi_callback_id(publication.doi)}")
                    ]])
                    await callback.message.answer(
                        publication_text(publication),
                        reply_markup=keyboard,
                        disable_web_page_preview=True,
                        parse_mode=ParseMode.HTML,
                    )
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
        key = callback.data.split(":", 1)[1]
        try:
            service = service_for(callback.from_user.id)
            saved = await asyncio.to_thread(service.list_saved)
            publication = next((p for p in saved if _doi_callback_id(p.doi) == key), None)
            if publication and await asyncio.to_thread(service.remove_saved, publication.doi):
                await callback.message.edit_text("Запись удалена из избранного.")
                await callback.answer("Удалено.")
            else:
                await callback.answer("Запись не найдена.", show_alert=True)
        except Exception:
            logger.exception("Could not delete saved publication")
            await callback.answer("Не удалось удалить запись.", show_alert=True)

    @router.callback_query(F.data == "settings:show")
    async def show_settings(callback: CallbackQuery):
        path = _user_dir(callback.from_user.id) / "settings.json"
        prefs = _read_settings(path)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=f"Число результатов: {prefs['rows']} (изменить)",
                callback_data="settings:toggle_rows",
            )],
            [InlineKeyboardButton(text="В меню", callback_data="menu")],
        ])
        await callback.message.answer("Пользовательские настройки:", reply_markup=keyboard)
        await callback.answer()

    @router.callback_query(F.data == "settings:toggle_rows")
    async def toggle_rows(callback: CallbackQuery):
        path = _user_dir(callback.from_user.id) / "settings.json"
        prefs = _read_settings(path)
        prefs["rows"] = 10 if prefs["rows"] == 5 else 5
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
            await callback.message.edit_text(
                f"Настройки сохранены. Количество результатов: {prefs['rows']}.",
                reply_markup=menu_keyboard(),
            )
            await callback.answer("Настройка сохранена.")
        except OSError:
            logger.exception("Could not save user settings")
            await callback.answer("Не удалось сохранить настройку.", show_alert=True)

    @router.callback_query(F.data == "noop")
    async def noop(callback: CallbackQuery):
        await callback.answer()

    return router


def _doi_callback_id(doi: str) -> str:
    return hashlib.sha1(doi.encode("utf-8")).hexdigest()[:16]
