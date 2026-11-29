"""robots.txt closes searches and page variants to every crawler."""
import re
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import pytest
from django.urls import resolve

ROBOTS = Path(__file__).resolve().parents[3] / 'templates' / 'robots.txt'
SITE = 'https://www.comics.org'

# Catalogue pages, which crawlers may read.
OPEN = [
    '/',
    '/issue/1/',
    '/issue/1/cover/4/',
    '/series/1/',
    '/creator/1/',
    '/publisher/1/',
    '/daily_covers/',
    '/daily_changes/',
    '/on_sale_weekly/',
]

# Searches and the API.
SEARCHES = [
    '/searchNew/?q=example',
    '/search/?type=series&query=example',
    '/series/search/?q=example',
    '/series/name/example/',
    '/publisher/name/example/sort/alpha/',
    '/writer/name/somebody/',
    '/keyword/name/war/',
    '/isbn/9780000000000/',
    '/job_number/123/',
    '/story_by_feature/example/',
    '/api/series/1/',
]

# The same pages for another day, order, layout, language or page.
VARIANTS = [
    '/daily_covers/2026-01-01/',
    '/daily_changes/2026-01-01/',
    '/daily_creators/offset/-1/',
    '/on_sale_weekly/2026/week/3/',
    '/on_sale_monthly/2026/month/3/',
    '/series/1/?sort=year',
    '/publisher/1/?page=2&sort=name',
    '/series/1/?display=covers',
    '/issue/1/?lang=de',
    '/publisher/1/?page=2',
]


@pytest.fixture(scope='module')
def robots():
    """The site's robots.txt, parsed by the standard library."""
    parser = RobotFileParser()
    parser.parse(ROBOTS.read_text(encoding='utf-8').splitlines())
    return parser


def _general_rules():
    """The Allow and Disallow lines of the group for all crawlers, as
    (path, allowed) pairs. Read from the file itself: the parser of the
    standard library does not keep this group in the same place in every
    Python release."""
    rules, agents, in_rules = [], [], False
    for line in ROBOTS.read_text(encoding='utf-8').splitlines():
        field, _, value = line.split('#', 1)[0].partition(':')
        field, value = field.strip().lower(), value.strip()
        if field == 'user-agent':
            if in_rules:
                agents, in_rules = [], False
            agents.append(value)
        elif field:
            in_rules = True
            if '*' in agents and field in ('allow', 'disallow') and value:
                rules.append((value, field == 'allow'))
    return rules


def _pattern(path):
    """The regular expression of an RFC 9309 path pattern."""
    end = '$' if path.endswith('$') else ''
    return re.compile('.*'.join(
        re.escape(part) for part in path.rstrip('$').split('*')) + end)


def _general_rules_allow(url):
    """Whether the group for all crawlers allows the url, read as RFC 9309
    does: the longest matching rule decides, Allow wins a tie."""
    best, allowed = -1, True
    for path, allowance in _general_rules():
        if _pattern(path).match(url) and (
                len(path) > best or (len(path) == best and allowance)):
            best, allowed = len(path), allowance
    return allowed


@pytest.mark.parametrize('path', OPEN + SEARCHES + VARIANTS)
def test_sample_addresses_are_routes_of_the_site(path):
    """Each sample address is a route of the site today."""
    assert resolve(urlsplit(path).path)


@pytest.mark.parametrize('agent', [
    'Googlebot', 'bingbot', 'msnbot', 'Yandex', 'SomeOtherCrawler'])
def test_every_crawler_follows_the_general_rules(robots, agent):
    """No crawler has a group of its own that drops the general rules."""
    assert not robots.can_fetch(agent, SITE + '/accounts/login/')
    assert not robots.can_fetch(agent, SITE + '/searchNew/?q=example')
    assert robots.can_fetch(agent, SITE + '/issue/1/')


@pytest.mark.parametrize('path', SEARCHES)
def test_searches_and_the_api_are_closed(path):
    """The searches of the search bar and the API are closed."""
    assert not _general_rules_allow(path)


@pytest.mark.parametrize('path', VARIANTS)
def test_page_variants_are_closed(path):
    """Dated, sorted, other-layout, translated and further pages are
    closed; they use patterns that only RFC 9309 matching reads."""
    assert not _general_rules_allow(path)


@pytest.mark.parametrize('path', OPEN)
def test_catalogue_pages_stay_open(robots, path):
    """Catalogue pages, today's calendars among them, stay open."""
    assert robots.can_fetch('Googlebot', SITE + path)
    assert _general_rules_allow(path)


def test_sitemap_is_named(robots):
    """robots.txt names the sitemap."""
    assert robots.site_maps() == [SITE + '/sitemap.xml']


def test_bulk_users_are_sent_to_the_data_dumps():
    """The comment at the top points to the download page."""
    assert SITE + '/download/' in ROBOTS.read_text(encoding='utf-8')


@pytest.mark.parametrize('agent', [
    'GPTBot', 'ClaudeBot', 'Google-Extended', 'Applebot-Extended',
    'meta-externalagent'])
def test_model_training_crawlers_are_closed(robots, agent):
    """The crawlers that collect pages to train language models are
    closed."""
    assert not robots.can_fetch(agent, SITE + '/issue/1/')
