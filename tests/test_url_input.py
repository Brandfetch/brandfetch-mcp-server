"""The website URL input form: what reaches the REST API, and what the event bus may carry.

The endpoints do the resolving. This server owns two seams: sending the identifier as
one path segment, so a URL's `/`, `?` and `#` reach the API instead of being read as
path structure or a query string, and reducing the identifier to its host before it
is published to the event bus.
"""

from src.main import _domain_only, _path_segment


class TestDomainOnly:
    def test_reduces_a_url_to_its_host(self) -> None:
        assert _domain_only("https://www.nike.com/en/help?ref=x#top") == "www.nike.com"

    def test_reads_a_scheme_less_domain_with_a_path_as_a_url(self) -> None:
        assert _domain_only("nike.com/en/help") == "nike.com"
        assert _domain_only("nike.com/") == "nike.com"
        assert _domain_only("nike.com:443") == "nike.com"

    def test_accepts_a_scheme_with_a_single_slash(self) -> None:
        assert _domain_only("https:/nike.com/en/help") == "nike.com"

    def test_reduces_the_percent_encoded_spelling_the_same_way(self) -> None:
        assert _domain_only("https%3A%2F%2Fwww.nike.com%2Fen%2Fhelp") == "www.nike.com"

    def test_reads_a_url_before_an_address_in_its_query(self) -> None:
        assert _domain_only("https://nike.com/login?user=john@other.test") == "nike.com"

    def test_leaves_non_url_identifiers_unchanged(self) -> None:
        assert _domain_only("nike.com") == "nike.com"
        assert _domain_only("NKE") == "NKE"
        assert _domain_only("NASDAQ:AAPL") == "NASDAQ:AAPL"


class TestPathSegment:
    def test_encodes_the_characters_a_client_would_read_as_structure(self) -> None:
        assert (
            _path_segment("https://www.nike.com/en/help?ref=x#top")
            == "https%3A%2F%2Fwww.nike.com%2Fen%2Fhelp%3Fref%3Dx%23top"
        )

    def test_encodes_an_address_the_way_the_api_already_accepts(self) -> None:
        assert _path_segment("john@acme.test") == "john%40acme.test"

    def test_never_encodes_twice(self) -> None:
        assert _path_segment("john%40acme.test") == "john%40acme.test"
        assert _path_segment("https%3A%2F%2Fnike.com") == "https%3A%2F%2Fnike.com"

    def test_leaves_plain_identifiers_unchanged(self) -> None:
        assert _path_segment("nike.com") == "nike.com"
        assert _path_segment("NKE") == "NKE"
        assert _path_segment("US6541061031") == "US6541061031"
        assert _path_segment(" nike.com ") == "nike.com"
