class PublicationError(Exception):
    """Base error that can be displayed to the user."""


class CrossrefError(PublicationError):
    """Error returned by the Crossref API or HTTP layer."""


class RepositoryError(PublicationError):
    """Error while reading or writing the local catalogue."""
