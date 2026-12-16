import re

from domain.errors import PublicationError
from domain.models import AuthorProfile, Publication
from domain.repository import PublicationRepository


class PublicationService:
    def __init__(self, client, repository: PublicationRepository) -> None:
        self.client = client
        self.repository = repository

    def search_by_title(self, query: str, rows: int = 8) -> list[Publication]:
        if not query.strip():
            raise PublicationError("Введите название или часть названия публикации.")
        return self.client.search(query, "bibliographic", rows)

    def search_by_author(self, query: str, rows: int = 8) -> list[Publication]:
        if not query.strip():
            raise PublicationError("Введите имя или фамилию автора.")
        return self.client.search(query, "author", rows)

    def get_by_doi(self, doi: str) -> Publication:
        return self.client.get_by_doi(doi)

    def save(self, publication: Publication) -> None:
        self.repository.add(publication)

    def list_saved(self) -> list[Publication]:
        return self.repository.list_all()

    def remove_saved(self, doi: str) -> bool:
        if not doi.strip():
            raise PublicationError("Введите DOI для удаления.")
        return self.repository.remove(doi)

    @staticmethod
    def author_profiles(query: str, publications: list[Publication]) -> list[AuthorProfile]:
        """Собирает справку об авторах из найденных Crossref-записей.

        Поиск Crossref возвращает публикации, а не самостоятельные профили людей.
        Поэтому сведения агрегируются только по авторам, чьи имена совпали с запросом.
        """
        tokens = [token.casefold() for token in re.findall(r"[^\W_]+", query, flags=re.UNICODE)]
        grouped: dict[str, dict] = {}
        for publication in publications:
            for author in publication.authors:
                name = author.full_name.strip()
                if not name:
                    continue
                normalized_name = name.casefold()
                if tokens and not all(token in normalized_name for token in tokens):
                    continue
                key = author.orcid.casefold() or normalized_name
                entry = grouped.setdefault(
                    key,
                    {"name": name, "orcid": author.orcid, "affiliations": set(), "titles": [], "dois": []},
                )
                entry["affiliations"].update(author.affiliations)
                if publication.title not in entry["titles"]:
                    entry["titles"].append(publication.title)
                if publication.doi not in entry["dois"]:
                    entry["dois"].append(publication.doi)
        profiles = [
            AuthorProfile(
                name=value["name"],
                orcid=value["orcid"],
                affiliations=tuple(sorted(value["affiliations"])),
                publication_titles=tuple(value["titles"]),
                dois=tuple(value["dois"]),
            )
            for value in grouped.values()
        ]
        return sorted(profiles, key=lambda profile: (-profile.publications_found, profile.name.casefold()))
