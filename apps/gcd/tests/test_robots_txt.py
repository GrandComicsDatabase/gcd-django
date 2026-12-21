"""robots.txt: Bing and Yandex follow the rules of the group for all
crawlers."""
from pathlib import Path
from urllib.robotparser import RobotFileParser

import pytest

ROBOTS = Path(__file__).resolve().parents[3] / 'templates' / 'robots.txt'
SITE = 'https://www.comics.org'


@pytest.fixture(scope='module')
def robots():
    """The site's robots.txt, parsed by the standard library."""
    parser = RobotFileParser()
    parser.parse(ROBOTS.read_text(encoding='utf-8').splitlines())
    return parser


@pytest.mark.parametrize('agent', [
    'msnbot', 'Yandex', 'YandexBot', 'bingbot', 'Googlebot'])
def test_crawler_follows_the_rules_for_all_crawlers(robots, agent):
    """No crawler has a group of its own that drops the rules of the
    group for all crawlers: a group with only Crawl-delay makes its
    crawler ignore every Disallow line of `User-agent: *` (RFC 9309,
    section 2.2.1). The editing pages and the expensive searches stay
    closed; the catalogue pages stay open."""
    assert not robots.can_fetch(agent, SITE + '/accounts/login/')
    assert not robots.can_fetch(agent, SITE + '/changeset/1/')
    assert not robots.can_fetch(
        agent, SITE + '/search/advanced/process/')
    assert robots.can_fetch(agent, SITE + '/issue/1/')
