from django.conf import settings
from django.http import QueryDict
from django.utils import translation
from django.utils.deprecation import MiddlewareMixin

LANGUAGE_SESSION_KEY = 'front_page_language'


class LocaleQueryMiddleware(MiddlewareMixin):
    """
    Activates the language of the request: the lang of the address, else
    the language the reader chose last in the language menu, else English.
    """

    def process_request(self, request):
        """
        A language of the site (settings.LANGUAGES), which the language
        menu puts in the address of any page, is kept in the session,
        written only when it changes. Any other lang counts for this
        request only: the front page takes it to show the counts of that
        language.

        The views do not see lang: some take every parameter of the
        address as a filter or a search term of their own.
        """
        chosen = request.session.get(LANGUAGE_SESSION_KEY, 'en')
        language = request.GET.get('lang', chosen)
        if language != chosen and language in dict(settings.LANGUAGES):
            request.session[LANGUAGE_SESSION_KEY] = language
        translation.activate(language)
        request.LANGUAGE_CODE = translation.get_language()

        if 'lang' in request.GET:
            parameters = request.GET.copy()
            del parameters['lang']
            request.META['QUERY_STRING'] = parameters.urlencode()
            request.GET = QueryDict(request.META['QUERY_STRING'])
