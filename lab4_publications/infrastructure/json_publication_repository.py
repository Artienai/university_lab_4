import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from domain.errors import RepositoryError
from domain.models import Publication


class JsonPublicationRepository:
    """Хранит сохранённые библиографические записи в JSON."""

    def __init__(self, file_path: Path) -> None:
        self.file_path = Path(file_path)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self) -> list[Publication]:
        if not self.file_path.exists():
            return []
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise RepositoryError("В каталоге JSON ожидается список публикаций.")
            return [Publication.from_dict(item) for item in data if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            if isinstance(error, RepositoryError):
                raise
            raise RepositoryError(f"Не удалось прочитать каталог публикаций: {error}") from error

    def _write(self, publications: list[Publication]) -> None:
        payload = json.dumps(
            [publication.to_dict() for publication in publications],
            ensure_ascii=False,
            indent=2,
        )
        temp_name = None
        try:
            with NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", dir=self.file_path.parent,
                prefix=self.file_path.name + ".", suffix=".tmp", delete=False,
            ) as temporary:
                temp_name = temporary.name
                temporary.write(payload + "\n")
            Path(temp_name).replace(self.file_path)
        except OSError as error:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
            raise RepositoryError(f"Не удалось сохранить каталог публикаций: {error}") from error

    def find_by_doi(self, doi: str) -> Publication | None:
        normalized = doi.strip().lower()
        return next((item for item in self._read() if item.doi.lower() == normalized), None)

    def add(self, publication: Publication) -> None:
        publications = self._read()
        updated = False
        for index, item in enumerate(publications):
            if item.doi.lower() == publication.doi.lower():
                publications[index] = publication
                updated = True
                break
        if not updated:
            publications.append(publication)
        self._write(publications)

    def remove(self, doi: str) -> bool:
        publications = self._read()
        filtered = [item for item in publications if item.doi.lower() != doi.strip().lower()]
        if len(filtered) == len(publications):
            return False
        self._write(filtered)
        return True

    def list_all(self) -> list[Publication]:
        return self._read()
