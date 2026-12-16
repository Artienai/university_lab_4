from domain.errors import PublicationError
from domain.models import Publication
from application.publication_service import PublicationService


class Console:
    def __init__(self, service: PublicationService) -> None:
        self.service = service
        self.last_results: list[Publication] = []

    @staticmethod
    def _authors_text(publication: Publication) -> str:
        names = [author.full_name for author in publication.authors if author.full_name]
        return "; ".join(names) if names else "не указаны в Crossref"

    @classmethod
    def _print_publication(cls, publication: Publication, index: int | None = None) -> None:
        prefix = f"{index}. " if index is not None else ""
        print(f"\n{prefix}{publication.title}")
        print(f"  Авторы: {cls._authors_text(publication)}")
        print(f"  Год: {publication.year or 'не указан'}")
        print(f"  Издание: {publication.journal or 'не указано'}")
        print(f"  Издатель: {publication.publisher or 'не указан'}")
        print(f"  DOI: {publication.doi}")
        if publication.volume or publication.issue or publication.pages:
            print(
                "  Том / выпуск / страницы: "
                f"{publication.volume or '—'} / {publication.issue or '—'} / {publication.pages or '—'}"
            )
        if publication.citation_count is not None:
            print(f"  Цитирования по данным Crossref: {publication.citation_count}")
        if publication.references_count is not None:
            print(f"  Число ссылок в списке литературы: {publication.references_count}")
        if publication.url:
            print(f"  Ссылка: {publication.url}")
        if publication.subjects:
            print(f"  Темы: {', '.join(publication.subjects[:5])}")
        if publication.abstract:
            abstract = publication.abstract
            print(f"  Аннотация: {abstract[:650]}{'…' if len(abstract) > 650 else ''}")

    def _search_title(self) -> None:
        query = input("Название или часть названия: ").strip()
        try:
            self.last_results = self.service.search_by_title(query)
            self._show_results()
        except PublicationError as error:
            print(f"Ошибка: {error}")

    def _search_author(self) -> None:
        query = input("Имя или фамилия автора: ").strip()
        try:
            self.last_results = self.service.search_by_author(query)
            self._show_results()
            profiles = self.service.author_profiles(query, self.last_results)
            if profiles:
                print("\nСправка об авторах, найденных в результатах Crossref:")
                for profile in profiles[:5]:
                    print(f"\n{profile.name}")
                    print(f"  ORCID: {profile.orcid or 'не указан'}")
                    print(f"  Аффилиации: {', '.join(profile.affiliations) or 'не указаны'}")
                    print(f"  Публикаций в текущей выборке: {profile.publications_found}")
                    for title in profile.publication_titles[:3]:
                        print(f"    - {title}")
            else:
                print("В найденных записях не удалось выделить автора с таким написанием имени.")
            print("Примечание: это сводка по найденной выборке, а не полный профиль автора.")
        except PublicationError as error:
            print(f"Ошибка: {error}")

    def _lookup_doi(self) -> None:
        doi = input("DOI или ссылка doi.org: ").strip()
        try:
            publication = self.service.get_by_doi(doi)
            self.last_results = [publication]
            self._print_publication(publication)
        except PublicationError as error:
            print(f"Ошибка: {error}")

    def _show_results(self) -> None:
        if not self.last_results:
            print("Публикации не найдены.")
            return
        print(f"\nНайдено записей: {len(self.last_results)}")
        for index, publication in enumerate(self.last_results, start=1):
            self._print_publication(publication, index)

    def _show_details(self) -> None:
        if not self.last_results:
            print("Сначала выполните поиск публикаций.")
            return
        try:
            index = int(input("Номер публикации: "))
            if not 1 <= index <= len(self.last_results):
                print("Нет публикации с таким номером.")
                return
            self._print_publication(self.last_results[index - 1])
        except ValueError:
            print("Номер должен быть целым числом.")

    def _save_result(self) -> None:
        if not self.last_results:
            print("Сначала найдите публикацию или выполните поиск по DOI.")
            return
        try:
            index = int(input("Номер публикации для сохранения: "))
            if not 1 <= index <= len(self.last_results):
                print("Нет публикации с таким номером.")
                return
            publication = self.last_results[index - 1]
            self.service.save(publication)
            print(f"Публикация сохранена: {publication.doi}")
        except ValueError:
            print("Номер должен быть целым числом.")
        except PublicationError as error:
            print(f"Ошибка сохранения: {error}")

    def _show_saved(self) -> None:
        try:
            publications = self.service.list_saved()
            if not publications:
                print("Локальный каталог пуст.")
                return
            print(f"\nСохранённые публикации: {len(publications)}")
            for index, publication in enumerate(publications, start=1):
                self._print_publication(publication, index)
        except PublicationError as error:
            print(f"Ошибка чтения каталога: {error}")

    def _remove_saved(self) -> None:
        doi = input("DOI публикации для удаления: ").strip()
        try:
            print("Запись удалена." if self.service.remove_saved(doi) else "Запись не найдена.")
        except PublicationError as error:
            print(f"Ошибка удаления: {error}")

    def run(self) -> None:
        print("=== Справочник научных публикаций ===")
        while True:
            print("\n1. Поиск публикации по названию")
            print("2. Получить публикацию по DOI")
            print("3. Поиск публикаций и справки по автору")
            print("4. Подробно показать результат поиска")
            print("5. Сохранить публикацию в локальный каталог")
            print("6. Показать сохранённые публикации")
            print("7. Удалить публикацию из каталога")
            print("0. Выход")
            choice = input("Выберите действие: ").strip()
            if choice == "1":
                self._search_title()
            elif choice == "2":
                self._lookup_doi()
            elif choice == "3":
                self._search_author()
            elif choice == "4":
                self._show_details()
            elif choice == "5":
                self._save_result()
            elif choice == "6":
                self._show_saved()
            elif choice == "7":
                self._remove_saved()
            elif choice == "0":
                print("Работа программы завершена.")
                break
            else:
                print("Неизвестная команда. Выберите пункт меню от 0 до 7.")
