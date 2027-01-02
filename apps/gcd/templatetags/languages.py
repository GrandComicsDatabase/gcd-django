"""The languages of the site for the language menu of the page headers."""

from unicodedata import normalize

from django import template
from django.conf import settings
from django.template.defaultfilters import capfirst
from django.urls import reverse
from django.utils.translation import get_language, get_language_info

from apps.gcd.context_processors import page_language

register = template.Library()


def own_name(code, name):
    """
    The name of a language in that language, as its readers look for it in
    a menu; the name of settings.LANGUAGES for a code Django has no name for.
    """
    try:
        return capfirst(get_language_info(code)['name_local'])
    except KeyError:
        return name


def _menu_order(language):
    """
    Names in Latin letters first, by the alphabet without accents and
    capitals, then the names in other letters.
    """
    name = language['name']
    latin = normalize('NFKD', name).encode('ascii', 'ignore').decode()
    return not latin, latin.lower(), name


@register.simple_tag
def language_in_use():
    """
    The language that the page is in, with its code and its name in itself:
    a language of the site, or another one that the address asks for, such
    as /?lang=fr; English for a code that is no language.
    """
    code = page_language()
    active = get_language()
    if active.split('-')[0] != code.split('-')[0]:
        try:
            code = get_language_info(active)['code']
        except KeyError:
            pass
    return {'code': code, 'name': own_name(code, code)}


@register.simple_tag(takes_context=True)
def site_languages(context):
    """
    The languages of settings.LANGUAGES in the order of the menu, each with
    its code, its name in itself and the link that chooses it. The link
    keeps the address and its parameters. The page of a POST has no address
    to come back to: its links go to the start page.
    """
    request = context['request']
    languages = []
    for code, name in settings.LANGUAGES:
        if request.method == 'POST':
            link = '%s?lang=%s' % (reverse('home'), code)
        else:
            parameters = request.GET.copy()
            parameters['lang'] = code
            link = '?' + parameters.urlencode()
        languages.append({'code': code, 'name': own_name(code, name),
                          'link': link})
    return sorted(languages, key=_menu_order)
