import tempfile
import unittest
from pathlib import Path

from application.publication_service import PublicationService
from domain.errors import PublicationError
from domain.models import Author, Publication
from infrastructure.json_publication_repository import JsonPublicationRepository


class FakeClient:
    def __init__(self):
        self.publications = [
            Publication(
                doi="10.1000/a",
                title="Scientific Models and Methods",
                authors=(Author("Ada", "Lovelace", "https://orcid.org/0000-0000-0000-0001", ("Analytical Society",)),),
                year="2024",
            ),
            Publication(
                doi="10.1000/b",
                title="A Second Study",
                authors=(Author("Ada", "Lovelace", "https://orcid.org/0000-0000-0000-0001", ("University of London",)),),
                year="2023",
            ),
        ]
        self.last_field = None

    def search(self, query, field, rows=8):
        self.last_field = field
        return list(self.publications)

    def get_by_doi(self, doi):
        return self.publications[0]


class PublicationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repository = JsonPublicationRepository(Path(self.temp_dir.name) / "saved.json")
        self.client = FakeClient()
        self.service = PublicationService(self.client, self.repository)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_search_by_title_uses_bibliographic_query(self):
        results = self.service.search_by_title("scientific models")
        self.assertEqual(len(results), 2)
        self.assertEqual(self.client.last_field, "bibliographic")

    def test_search_by_author_uses_author_query(self):
        results = self.service.search_by_author("Ada Lovelace")
        self.assertEqual(len(results), 2)
        self.assertEqual(self.client.last_field, "author")

    def test_empty_title_is_rejected(self):
        with self.assertRaises(PublicationError):
            self.service.search_by_title("  ")

    def test_empty_author_is_rejected(self):
        with self.assertRaises(PublicationError):
            self.service.search_by_author("  ")

    def test_doi_lookup_is_delegated(self):
        self.assertEqual(self.service.get_by_doi("10.1000/a").title, "Scientific Models and Methods")

    def test_save_and_list_publication(self):
        self.service.save(self.client.publications[0])
        self.assertEqual(len(self.service.list_saved()), 1)

    def test_duplicate_doi_is_replaced_not_duplicated(self):
        self.service.save(self.client.publications[0])
        changed = Publication(doi="10.1000/a", title="Updated title")
        self.service.save(changed)
        saved = self.service.list_saved()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].title, "Updated title")

    def test_remove_publication(self):
        self.service.save(self.client.publications[0])
        self.assertTrue(self.service.remove_saved("10.1000/a"))
        self.assertFalse(self.service.remove_saved("10.1000/a"))

    def test_author_profiles_aggregate_publications_by_orcid(self):
        profiles = self.service.author_profiles("Ada Lovelace", self.client.publications)
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0].publications_found, 2)
        self.assertEqual(set(profiles[0].affiliations), {"Analytical Society", "University of London"})


if __name__ == "__main__":
    unittest.main()
