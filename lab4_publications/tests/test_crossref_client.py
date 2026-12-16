import unittest
from unittest.mock import Mock, patch

import requests

from domain.errors import CrossrefError
from infrastructure.crossref_client import CrossrefClient


SAMPLE_WORK = {
    "DOI": "10.1000/example-doi",
    "title": ["A Study of Scientific Metadata"],
    "author": [
        {
            "given": "Ada",
            "family": "Lovelace",
            "ORCID": "https://orcid.org/0000-0000-0000-0001",
            "affiliation": [{"name": "Analytical Society"}],
        }
    ],
    "publisher": "Example Publisher",
    "type": "journal-article",
    "published-online": {"date-parts": [[2024, 5, 12]]},
    "container-title": ["Journal of Example Research"],
    "volume": "12",
    "issue": "3",
    "page": "100-110",
    "URL": "https://doi.org/10.1000/example-doi",
    "is-referenced-by-count": 17,
    "references-count": 32,
    "abstract": "<jats:p>Metadata &amp; science.</jats:p>",
    "subject": ["Computer science", "Information systems"],
}


class CrossrefClientTests(unittest.TestCase):
    @patch("infrastructure.crossref_client.requests.Session")
    def test_title_search_maps_publication(self, session_class):
        session = session_class.return_value
        response = Mock()
        response.json.return_value = {"status": "ok", "message": {"items": [SAMPLE_WORK]}}
        session.get.return_value = response

        result = CrossrefClient().search("scientific metadata", "bibliographic", rows=5)

        self.assertEqual(len(result), 1)
        publication = result[0]
        self.assertEqual(publication.title, "A Study of Scientific Metadata")
        self.assertEqual(publication.year, "2024")
        self.assertEqual(publication.authors[0].full_name, "Ada Lovelace")
        self.assertEqual(publication.authors[0].affiliations, ("Analytical Society",))
        self.assertEqual(publication.citation_count, 17)
        self.assertEqual(publication.abstract, "Metadata & science.")
        self.assertEqual(session.get.call_args.kwargs["params"]["query.bibliographic"], "scientific metadata")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_author_search_uses_author_field(self, session_class):
        session = session_class.return_value
        response = Mock()
        response.json.return_value = {"status": "ok", "message": {"items": [SAMPLE_WORK]}}
        session.get.return_value = response
        CrossrefClient().search("Ada Lovelace", "author")
        self.assertEqual(session.get.call_args.kwargs["params"]["query.author"], "Ada Lovelace")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_doi_lookup_normalizes_url_and_encodes_slash(self, session_class):
        session = session_class.return_value
        response = Mock()
        response.json.return_value = {"status": "ok", "message": SAMPLE_WORK}
        session.get.return_value = response
        result = CrossrefClient().get_by_doi("https://doi.org/10.1000/example-doi")
        self.assertEqual(result.doi, "10.1000/example-doi")
        self.assertIn("10.1000%2Fexample-doi", session.get.call_args.args[0])

    @patch("infrastructure.crossref_client.requests.Session")
    def test_404_is_reported_as_missing_doi(self, session_class):
        session = session_class.return_value
        response = Mock(status_code=404)
        error = requests.HTTPError(response=response)
        session.get.return_value.raise_for_status.side_effect = error
        with self.assertRaisesRegex(CrossrefError, "не найдена"):
            CrossrefClient().get_by_doi("10.1000/missing")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_connection_error_is_converted(self, session_class):
        session_class.return_value.get.side_effect = requests.ConnectionError("offline")
        with self.assertRaisesRegex(CrossrefError, "подключиться"):
            CrossrefClient().search("test", "bibliographic")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_timeout_is_converted(self, session_class):
        session_class.return_value.get.side_effect = requests.Timeout("slow")
        with self.assertRaisesRegex(CrossrefError, "время ожидания"):
            CrossrefClient().search("test", "author")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_invalid_json_is_converted(self, session_class):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.side_effect = ValueError("bad json")
        session_class.return_value.get.return_value = response
        with self.assertRaisesRegex(CrossrefError, "JSON"):
            CrossrefClient().search("test", "bibliographic")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_unexpected_api_structure_is_converted(self, session_class):
        response = Mock()
        response.json.return_value = {"status": "ok", "message": {"items": "not a list"}}
        session_class.return_value.get.return_value = response
        with self.assertRaisesRegex(CrossrefError, "структуры"):
            CrossrefClient().search("test", "bibliographic")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_invalid_query_is_rejected_without_request(self, session_class):
        client = CrossrefClient()
        with self.assertRaises(CrossrefError):
            client.search("   ", "bibliographic")
        session_class.return_value.get.assert_not_called()

    @patch("infrastructure.crossref_client.requests.Session")
    def test_invalid_doi_is_rejected_without_request(self, session_class):
        with self.assertRaises(CrossrefError):
            CrossrefClient().get_by_doi("not-a-doi")
        session_class.return_value.get.assert_not_called()

    @patch("infrastructure.crossref_client.requests.Session")
    def test_429_is_reported_as_rate_limit(self, session_class):
        session = session_class.return_value
        response = Mock(status_code=429)
        session.get.return_value.raise_for_status.side_effect = requests.HTTPError(response=response)
        with self.assertRaisesRegex(CrossrefError, "ограничил частоту"):
            CrossrefClient().search("test", "bibliographic")

    @patch("infrastructure.crossref_client.requests.Session")
    def test_unknown_search_field_is_rejected_without_request(self, session_class):
        with self.assertRaises(CrossrefError):
            CrossrefClient().search("test", "title")
        session_class.return_value.get.assert_not_called()

    @patch("infrastructure.crossref_client.requests.Session")
    def test_rows_out_of_range_are_rejected_without_request(self, session_class):
        with self.assertRaises(CrossrefError):
            CrossrefClient().search("test", "author", rows=21)
        session_class.return_value.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
