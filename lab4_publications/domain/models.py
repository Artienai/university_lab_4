from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Author:
    given: str = ""
    family: str = ""
    orcid: str = ""
    affiliations: tuple[str, ...] = ()

    @property
    def full_name(self) -> str:
        return " ".join(part for part in (self.given.strip(), self.family.strip()) if part)


@dataclass(frozen=True)
class Publication:
    doi: str
    title: str
    authors: tuple[Author, ...] = ()
    publisher: str = ""
    publication_type: str = ""
    year: str = ""
    journal: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    url: str = ""
    citation_count: int | None = None
    references_count: int | None = None
    abstract: str = ""
    subjects: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.doi.strip():
            raise ValueError("У публикации должен быть DOI.")
        if not self.title.strip():
            raise ValueError("У публикации должно быть название.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "doi": self.doi,
            "title": self.title,
            "authors": [
                {
                    "given": author.given,
                    "family": author.family,
                    "orcid": author.orcid,
                    "affiliations": list(author.affiliations),
                }
                for author in self.authors
            ],
            "publisher": self.publisher,
            "publication_type": self.publication_type,
            "year": self.year,
            "journal": self.journal,
            "volume": self.volume,
            "issue": self.issue,
            "pages": self.pages,
            "url": self.url,
            "citation_count": self.citation_count,
            "references_count": self.references_count,
            "abstract": self.abstract,
            "subjects": list(self.subjects),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Publication":
        authors_data = data.get("authors", [])
        authors = tuple(
            Author(
                given=str(item.get("given", "")),
                family=str(item.get("family", "")),
                orcid=str(item.get("orcid", "")),
                affiliations=tuple(str(value) for value in item.get("affiliations", [])),
            )
            for item in authors_data
            if isinstance(item, dict)
        )
        citation_count = data.get("citation_count")
        references_count = data.get("references_count")
        return cls(
            doi=str(data.get("doi", "")),
            title=str(data.get("title", "")),
            authors=authors,
            publisher=str(data.get("publisher", "")),
            publication_type=str(data.get("publication_type", "")),
            year=str(data.get("year", "")),
            journal=str(data.get("journal", "")),
            volume=str(data.get("volume", "")),
            issue=str(data.get("issue", "")),
            pages=str(data.get("pages", "")),
            url=str(data.get("url", "")),
            citation_count=int(citation_count) if citation_count is not None else None,
            references_count=int(references_count) if references_count is not None else None,
            abstract=str(data.get("abstract", "")),
            subjects=tuple(str(value) for value in data.get("subjects", [])),
        )


@dataclass(frozen=True)
class AuthorProfile:
    name: str
    orcid: str = ""
    affiliations: tuple[str, ...] = ()
    publication_titles: tuple[str, ...] = ()
    dois: tuple[str, ...] = ()

    @property
    def publications_found(self) -> int:
        return len(self.dois)
