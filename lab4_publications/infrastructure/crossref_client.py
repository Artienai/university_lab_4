import html
import re
from urllib.parse import quote

import requests

from domain.errors import CrossrefError
from domain.models import Author, Publication


class CrossrefClient:
    """HTTP-клиент публичного Crossref REST API."""

    BASE_URL = "https://api.crossref.org/v1"
    USER_AGENT = "UniversityPublicationReference/1.0 (educational project)"
    SELECT_FIELDS = (
        "DOI,title,author,publisher,type,published-print,published-online,published,issued,"
        "container-title,volume,issue,page,article-number,URL,is-referenced-by-count,"
        "references-count,abstract,subject"
    )

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.USER_AGENT, "Accept": "application/json"})

    def search(self, query: str, field: str, rows: int = 8) -> list[Publication]:
        cleaned = query.strip()
        if not cleaned:
            raise CrossrefError("Поисковый запрос не должен быть пустым.")
        if field not in {"bibliographic", "author"}:
            raise CrossrefError("Неизвестный тип поиска.")
        if not 1 <= rows <= 20:
            raise CrossrefError("Количество результатов должно быть от 1 до 20.")
        payload = self._get_json(
            f"{self.BASE_URL}/works",
            params={f"query.{field}": cleaned, "rows": rows, "select": self.SELECT_FIELDS},
        )
        message = payload.get("message")
        items = message.get("items") if isinstance(message, dict) else None
        if not isinstance(items, list):
            raise CrossrefError("Crossref вернул ответ неожиданной структуры.")
        publications: list[Publication] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                publications.append(self._to_publication(item))
            except (TypeError, ValueError):
                # Отдельная неполная запись не должна отменять весь результат поиска.
                continue
        return publications

    def get_by_doi(self, doi: str) -> Publication:
        normalized = self.normalize_doi(doi)
        encoded_doi = quote(normalized, safe="")
        payload = self._get_json(f"{self.BASE_URL}/works/{encoded_doi}")
        message = payload.get("message")
        if not isinstance(message, dict):
            raise CrossrefError("Crossref не вернул данные публикации.")
        try:
            return self._to_publication(message)
        except (TypeError, ValueError, KeyError) as error:
            raise CrossrefError("Метаданные публикации неполные или повреждены.") from error

    @staticmethod
    def normalize_doi(value: str) -> str:
        doi = value.strip()
        for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
            if doi.lower().startswith(prefix):
                doi = doi[len(prefix):].strip()
                break
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi, flags=re.IGNORECASE):
            raise CrossrefError("DOI должен иметь формат 10.xxxx/идентификатор.")
        return doi

    def _get_json(self, url: str, params: dict[str, object] | None = None) -> dict:
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.Timeout as error:
            raise CrossrefError("Истекло время ожидания ответа Crossref.") from error
        except requests.HTTPError as error:
            status = getattr(error.response, "status_code", "неизвестен")
            if status == 404:
                raise CrossrefError("Публикация с таким DOI не найдена в Crossref.") from error
            if status == 429:
                raise CrossrefError("Crossref ограничил частоту запросов. Повторите попытку позже.") from error
            raise CrossrefError(f"Ошибка HTTP при обращении к Crossref: {status}.") from error
        except ValueError as error:
            raise CrossrefError("Crossref вернул ответ, который не удалось прочитать как JSON.") from error
        except requests.RequestException as error:
            raise CrossrefError(f"Не удалось подключиться к Crossref: {error}") from error
        if not isinstance(payload, dict) or payload.get("status") not in ("ok", None):
            raise CrossrefError("Crossref вернул некорректный ответ.")
        return payload

    @staticmethod
    def _first_text(value: object) -> str:
        if isinstance(value, list) and value:
            first = value[0]
            return str(first).strip() if first is not None else ""
        if isinstance(value, str):
            return value.strip()
        return ""

    @staticmethod
    def _year(record: dict) -> str:
        for field in ("published-online", "published-print", "published", "issued"):
            date_info = record.get(field)
            if not isinstance(date_info, dict):
                continue
            date_parts = date_info.get("date-parts")
            if isinstance(date_parts, list) and date_parts and isinstance(date_parts[0], list) and date_parts[0]:
                return str(date_parts[0][0])
        return ""

    @staticmethod
    def _optional_int(value: object) -> int | None:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    @classmethod
    def _to_publication(cls, record: dict) -> Publication:
        doi = str(record.get("DOI", "")).strip()
        title = cls._first_text(record.get("title"))
        if not doi or not title:
            raise ValueError("Missing DOI or title")

        authors: list[Author] = []
        for item in record.get("author", []) if isinstance(record.get("author", []), list) else []:
            if not isinstance(item, dict):
                continue
            affiliations = item.get("affiliation", [])
            affiliation_names = tuple(
                str(affiliation.get("name", "")).strip()
                for affiliation in affiliations
                if isinstance(affiliation, dict) and affiliation.get("name")
            ) if isinstance(affiliations, list) else ()
            authors.append(
                Author(
                    given=str(item.get("given", "")).strip(),
                    family=str(item.get("family", "")).strip(),
                    orcid=str(item.get("ORCID", "")).strip(),
                    affiliations=affiliation_names,
                )
            )

        abstract = str(record.get("abstract", "") or "")
        abstract = re.sub(r"<[^>]+>", " ", abstract)
        abstract = re.sub(r"\s+", " ", html.unescape(abstract)).strip()
        subjects = record.get("subject", [])
        if not isinstance(subjects, list):
            subjects = []
        pages = str(record.get("page", "") or record.get("article-number", "")).strip()
        return Publication(
            doi=doi,
            title=title,
            authors=tuple(authors),
            publisher=str(record.get("publisher", "")).strip(),
            publication_type=str(record.get("type", "")).strip(),
            year=cls._year(record),
            journal=cls._first_text(record.get("container-title")),
            volume=str(record.get("volume", "")).strip(),
            issue=str(record.get("issue", "")).strip(),
            pages=pages,
            url=str(record.get("URL", "") or f"https://doi.org/{doi}").strip(),
            citation_count=cls._optional_int(record.get("is-referenced-by-count")),
            references_count=cls._optional_int(record.get("references-count")),
            abstract=abstract,
            subjects=tuple(str(value) for value in subjects if value),
        )
