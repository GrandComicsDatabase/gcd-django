from django.utils import translation
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.deprecation import MiddlewareMixin

from apps.stddata.models import Script


class LocaleQueryMiddleware(MiddlewareMixin):
    """
    Activates the language of the request (?lang=, else English) and the
    scripts its visitor reads, from the browser languages, which credits
    on the pages use (Script.activate_reader).
    """

    def process_request(self, request):
        """Activate the language and the visitor's scripts."""
        if 'lang' in request.GET:
            translation.activate(request.GET['lang'])
        else:
            translation.activate('en')
        request.LANGUAGE_CODE = translation.get_language()
        Script.activate_reader(request.META.get('HTTP_ACCEPT_LANGUAGE', ''))

    def process_response(self, request, response):
        """
        Mark a response that read the visitor's scripts as depending on
        Accept-Language and keep it out of shared caches, which do not
        all keep one copy per Accept-Language; then clear the scripts.
        """
        if Script.reader_scripts_read():
            patch_vary_headers(response, ['Accept-Language'])
            patch_cache_control(response, private=True)
        Script.deactivate_reader()
        return response
