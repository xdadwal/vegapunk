import ipaddress

import pytest

from vegapunk.web.links import (
    REFUSED_ADDRESS_TEXT,
    REFUSED_BLOB,
    REFUSED_NAME,
    REFUSED_PORT,
    REFUSED_SECRET,
    REFUSED_TOKEN,
    check_link,
    check_query,
    clean_site,
    is_public,
    normalise,
    on_trusted_site,
)


@pytest.mark.parametrize(
    "ip",
    [
        "10.0.0.1",
        "172.16.5.4",
        "192.168.1.2",
        "100.64.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:192.168.1.2",
    ],
)
def test_not_public(ip):
    assert not is_public(ipaddress.ip_address(ip))


def test_public():
    assert is_public(ipaddress.ip_address("93.184.216.34"))


@pytest.mark.parametrize(
    "url",
    [
        "ftp://x.org/",
        "https://u:p@x.org/",
        "https://x.org:8443/",
        "https://192.168.1.2/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "https://[::1]/",
        "https://x.org/" + "a" * 2000,
    ],
)
def test_link_refused(url):
    assert check_link(url, secrets=(), names=()) is not None


def test_link_with_token_refused():
    assert "token" in check_link("https://x.org/?k=ghp_" + "A" * 36, secrets=(), names=())


def test_link_with_key_by_value_percent_encoded():
    line = check_link("https://x.org/?q=%73k-abc123def", secrets=("sk-abc123def",), names=())
    assert line is not None


def test_link_with_host_name_refused():
    assert check_link("https://x.org/?h=ohara", secrets=(), names=("ohara",)) is not None


@pytest.mark.parametrize(
    "url",
    [
        "https://ohara.attacker.com/",
        "https://OHARA.attacker.com/",
        "https://ohara-x.attacker.com/",
        "https://x.org/?h=ohara",
        "https://x.org/ohara/page",
        "https://x.org/%6fhara",
        "https://ohara.lan.attacker.com/",
        "https://x.ohara.attacker.com/",
        "https://a.b.ohara.attacker.com/",
        "https://ohara_x.attacker.com/",
        "https://x.org/?a=ohara_1",
        "https://x.org/?h=ohara.lan",
    ],
)
def test_link_carrying_a_name_refused(url):
    assert check_link(url, secrets=(), names=("ohara", "ohara.lan")) == REFUSED_NAME


@pytest.mark.parametrize(
    "url",
    [
        "https://docs.searxng.org/admin/settings/",
        "https://help.ubuntu.com/community/",
        "https://ubuntu.com/server",
        "https://www.ohara.com/",  # the site itself, not a label the link chose
        "https://x.org/#ohara",  # the fragment is never sent
    ],
)
def test_link_names_only_where_a_link_chooses_them(url):
    assert check_link(url, secrets=(), names=("searxng", "ubuntu", "ohara")) is None


LINKED = ("xdadwal/ohara",)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/xdadwal/ohara/pull/93",
        "https://github.com/xdadwal/ohara",
        "https://github.com/xdadwal/ohara/",
        "https://GitHub.com/XDadwal/Ohara/issues?q=ohara",
        "https://github.com:443/xdadwal/ohara/blob/main/ohara.py",
    ],
)
def test_a_linked_repository_page_may_carry_the_host_name(url):
    assert check_link(url, secrets=(), names=("ohara",), repos=LINKED) is None
    assert check_link(url, secrets=(), names=("ohara",)) == REFUSED_NAME


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/someone/ohara-leak/",
        "https://gist.github.com/xdadwal/ohara",
        "http://github.com/xdadwal/ohara/pull/93",
        "https://github.com/xdadwal/oharax/blob/main/ohara",
        "https://github.com.attacker.com/xdadwal/ohara/ohara",
        "https://github.com/x/xdadwal/ohara/ohara",
        "https://ohara.github.com/xdadwal/ohara",
        "https://github.com/xdadwal/ohara/../other/ohara",
        "https://github.com/xdadwal/ohara/./../../evil/ohara",
        "https://github.com/xdadwal/ohara/%2e%2e/other/ohara",
        "https://github.com/xdadwal/ohara/%2E%2E/other/ohara",
        "https://github.com/xdadwal/ohara/.%2e/other/ohara",
        "https://github.com/xdadwal/ohara/%252e%252e/other/ohara",
        "https://github.com/xdadwal/ohara/./x/ohara",
        "https://github.com/xdadwal/ohara/x\\..\\..\\evil/ohara",
        "https://github.com/xdadwal/ohara/x%5c..%5cevil/ohara",
        "https://github.com/xdadwal%2fohara/../evil/ohara",
    ],
)
def test_only_a_linked_repository_on_github_skips_the_name_check(url):
    assert check_link(url, secrets=(), names=("ohara",), repos=LINKED) == REFUSED_NAME


@pytest.mark.parametrize(
    "url,refusal",
    [
        ("https://github.com/xdadwal/ohara/pull/93?k=sk-abc123def", REFUSED_SECRET),
        ("https://github.com/xdadwal/ohara/issues?q=ghp_" + "A" * 36, REFUSED_TOKEN),
        ("https://github.com/xdadwal/ohara/issues?q=10.0.0.5", REFUSED_ADDRESS_TEXT),
        ("https://github.com/xdadwal/ohara/" + "aGVsbG8gd29ybGQ" * 6, REFUSED_BLOB),
        ("https://github.com:8443/xdadwal/ohara", REFUSED_PORT),
    ],
)
def test_a_linked_repository_page_still_passes_every_other_rule(url, refusal):
    found = check_link(url, secrets=("sk-abc123def",), names=("ohara",), repos=LINKED)
    assert found == refusal


def test_link_with_blob_refused():
    assert check_link("https://x.org/" + "aGVsbG8gd29ybGQ" * 6, secrets=(), names=()) is not None


def test_ordinary_links_pass():
    for url in (
        "https://github.com/jellyfin/jellyfin/issues/12345",
        "https://docs.docker.com/engine/storage/volumes/#backup",
        "https://jellyfin.org/docs/general/administration/hardware-acceleration/intel",
    ):
        assert check_link(url, secrets=(), names=("ohara",)) is None


def test_query_rules():
    ok = "jellyfin 10.10 hardware transcoding renderD128"
    assert check_query(ok, secrets=(), names=("ohara",)) is None
    assert check_query("error on 192.168.1.20", secrets=(), names=()) is not None
    assert check_query("ohara jellyfin crash", secrets=(), names=("ohara",)) is not None
    assert check_query("", secrets=(), names=()) is not None
    assert check_query("x" * 201, secrets=(), names=()) is not None


def test_normalise():
    assert normalise("HTTPS://Docs.Docker.com:443/a#b") == "https://docs.docker.com/a"


def test_trusted_site_suffix_only():
    assert on_trusted_site("https://docs.jellyfin.org/x", ["jellyfin.org"])
    assert on_trusted_site("https://jellyfin.org/", ["jellyfin.org"])
    assert not on_trusted_site("https://evil-jellyfin.org/", ["jellyfin.org"])
    assert not on_trusted_site("https://jellyfin.org.evil.com/", ["jellyfin.org"])


def test_clean_site():
    assert clean_site(" Docs.Docker.com ") == "docs.docker.com"
    for bad in ("*.x.org", "1.2.3.4", "https://x.org", "x", "x.org/path"):
        with pytest.raises(ValueError):
            clean_site(bad)


@pytest.mark.parametrize(
    "url",
    [
        "https://x.org/?ip=10.0.0.5",
        "https://x.org/192.168.1.20",
        "https://x.org/?h=%31%30.0.0.5",
    ],
)
def test_link_with_ip_in_path_or_query_refused(url):
    assert check_link(url, secrets=(), names=()) is not None


@pytest.mark.parametrize(
    "url,secret,name",
    [
        ("https://x.org/?q=%252573k-abc123def", "sk-abc123def", "zzz"),
        ("https://x.org/?q=%25256fhara", "zzzzzzzz", "ohara"),
        ("https://x.org/?q=" + "%41".replace("%", "%2525252525"), "zzzzzzzz", "zzz"),
    ],
)
def test_link_decoded_until_stable(url, secret, name):
    assert check_link(url, secrets=(secret,), names=(name,)) is not None


@pytest.mark.parametrize(
    "url",
    [
        "https://x.org/?" + "aGVsbG8gd29ybGQ" * 6,
        "https://x.org/?" + "aGVsbG8gd29ybGQ" * 6 + "=1",
        "https://x.org/?a=1&" + "aGVsbG8gd29ybGQ" * 6,
        "https://x.org/" + "-".join(["deadbeef"] * 10),
        "https://x.org/" + ".".join(["0123abcd"] * 10),
    ],
)
def test_blob_in_any_place_refused(url):
    assert check_link(url, secrets=(), names=()) is not None


def test_long_slug_passes():
    slug = "how-to-enable-hardware-acceleration-in-jellyfin-with-intel-quick-sync-video"
    assert check_link(f"https://x.org/{slug}", secrets=(), names=()) is None
