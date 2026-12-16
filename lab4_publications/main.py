from pathlib import Path

from application.publication_service import PublicationService
from infrastructure.crossref_client import CrossrefClient
from infrastructure.json_publication_repository import JsonPublicationRepository
from presentation.console import Console


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    repository = JsonPublicationRepository(project_dir / "data" / "saved_publications.json")
    client = CrossrefClient(timeout=12.0)
    service = PublicationService(client, repository)
    Console(service).run()


if __name__ == "__main__":
    main()
