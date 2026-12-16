import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher
from dotenv import load_dotenv

from application.publication_service import PublicationService
from infrastructure.crossref_client import CrossrefClient
from infrastructure.json_publication_repository import JsonPublicationRepository
from presentation.telegram_bot import create_router


def build_service(user_id: int, project_dir: Path) -> PublicationService:
    # Each Telegram user gets an isolated catalogue.
    storage = project_dir / "data" / "users" / str(user_id) / "saved_publications.json"
    return PublicationService(CrossrefClient(timeout=15.0), JsonPublicationRepository(storage))


async def main() -> None:
    load_dotenv()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Не задан BOT_TOKEN. Скопируйте .env.example в .env и добавьте токен BotFather.")

    logging.basicConfig(level=logging.INFO)
    project_dir = Path(__file__).resolve().parent
    bot = Bot(token=token)
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router(lambda user_id: build_service(user_id, project_dir)))
    try:
        await dispatcher.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
