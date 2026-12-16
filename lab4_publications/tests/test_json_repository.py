import json
import tempfile
import unittest
from pathlib import Path

from domain.errors import RepositoryError
from domain.models import Author, Publication
from infrastructure.json_publication_repository import JsonPublicationRepository


class JsonRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "nested" / "saved.json"
        self.repository = JsonPublicationRepository(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_missing_file_is_empty_catalogue(self):
        self.assertEqual(self.repository.list_all(), [])

    def test_publication_round_trip(self):
        publication = Publication(
            doi="10.1000/x",
            title="A publication",
            authors=(Author("Ada", "Lovelace", "orcid", ("Institute",)),),
            year="2025",
        )
        self.repository.add(publication)
        loaded = self.repository.find_by_doi("10.1000/x")
        self.assertEqual(loaded, publication)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))[0]["title"], "A publication")

    def test_corrupt_json_is_reported(self):
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(RepositoryError):
            self.repository.list_all()

    def test_root_must_be_a_list(self):
        self.path.write_text("{}", encoding="utf-8")
        with self.assertRaises(RepositoryError):
            self.repository.list_all()


if __name__ == "__main__":
    unittest.main()
