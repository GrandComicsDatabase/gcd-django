from haystack.backends import BaseEngine
from haystack.backends.elasticsearch7_backend import (
  Elasticsearch7SearchBackend, Elasticsearch7SearchQuery)
from haystack.constants import DEFAULT_ALIAS

# The sort key 'undated': 0 for a record with a date, 1 for one without.
# The index stores an unknown year as 9999, or no year at all.
UNDATED_SORT = {'_script': {
  'type': 'number',
  'order': 'asc',
  'script': {'lang': 'expression',
             'source': "doc['year'].empty || doc['year'].value == 9999"}}}


class Elasticsearch7BoostingSearchBackend(Elasticsearch7SearchBackend):
    DEFAULT_FIELD_MAPPING = {
        "type": "text",
        "analyzer": "accents_analyzer",
    }

    def __init__(self, connection_alias, **connection_options):
        super().__init__(connection_alias, **connection_options)
        self.DEFAULT_SETTINGS["settings"]["analysis"]["char_filter"] = {
          "abbreviation_filter": {
            "type": "pattern_replace",
            "pattern": "(\\w+)\\.(?=\\w)",
            "replacement": "$1"
            }
          }
        self.DEFAULT_SETTINGS["settings"]["analysis"]['analyzer']\
                             ["accents_analyzer"] = {  # noqa: E211
                               "tokenizer": "standard",
                               "char_filter": ["abbreviation_filter"],
                               "filter": ["lowercase", "asciifolding"]
                             }

    def build_search_kwargs(
        self,
        query_string,
        boost_fields=None,
        boost_negative=None,
        **extra_kwargs
    ):
        kwargs = super(Elasticsearch7BoostingSearchBackend,
                       self).build_search_kwargs(query_string, **extra_kwargs)
        from haystack import connections
        index = connections[self.connection_alias].get_unified_index()
        content_field = index.document_field

        if query_string != "*:*":
            # we are doing boost on some fields, so not just 'default_field'
            kwargs['query']['bool']['must']['query_string']\
                  .pop('default_field')
            kwargs['query']['bool']['must']['query_string']['fields'] = [
              content_field]
            if boost_fields:
                kwargs['query']['bool']['must']['query_string']['fields'] = []
                for boost_field, boost_value in boost_fields.items():
                    kwargs['query']['bool']['must']['query_string']['fields']\
                          .append('%s^%s' % (boost_field, boost_value))
            # negativ boost for some matches
            if boost_negative:
                boosting = {
                    'positive': kwargs['query']['bool']['must'],
                    'negative': boost_negative[0],
                    'negative_boost': boost_negative[1]
                }
                kwargs['query']['bool']['must'] = {'boosting': boosting}

        # add function_score for relations_weight
        original_query = kwargs['query']
        function_score_query = {
            'function_score': {
                "field_value_factor": {
                    "field": "relations_weight",
                    "factor": 1,
                    "modifier": "ln1p",
                    "missing": 1
                },
                'query': original_query,
                'boost_mode': 'sum'
            }
        }
        kwargs['query'] = function_score_query

        if 'sort' in kwargs:
            kwargs['sort'] = [UNDATED_SORT if 'undated' in key else key
                              for key in kwargs['sort']]
        return kwargs

    def build_schema(self, fields):
        # we modified the globals on the class and use these
        return super(Elasticsearch7BoostingSearchBackend, self)\
                    .build_schema(fields)

    # Elasticsearch serves no hit past index.max_result_window, which our
    # index leaves at its default of 10000. Its count of the hits is capped
    # by another setting, track_total_hits, also 10000 by default, which
    # haystack does not send: so a search with more hits counts 10000.
    MAX_RESULT_WINDOW = 10000

    def search(self, query_string, **kwargs):
        """
        Searches as haystack does, asking for no hit past MAX_RESULT_WINDOW.

        Elasticsearch refuses a request reaching past the window, and
        haystack then returns no hit at all. The table of a story list
        reads one row past its page to know whether a next page exists.
        When the count is capped at 10000 by track_total_hits, the last
        page asks for hits 9901 to 10001, past the window, and got no row
        and raised EmptyPage (#1248). A request that starts before the
        window ends now gets the hits left in it; one that starts at or
        past it is refused as before, and no paginator of the site sends
        one.
        """
        end_offset = kwargs.get('end_offset')
        if end_offset is not None and end_offset > self.MAX_RESULT_WINDOW:
            kwargs['end_offset'] = self.MAX_RESULT_WINDOW
        return super().search(query_string, **kwargs)


class Elasticsearch7BoostingSearchQuery(Elasticsearch7SearchQuery):
    def __init__(self, using=DEFAULT_ALIAS):
        self.boost_fields = {}
        self.boost_negative = []
        super(Elasticsearch7SearchQuery, self).__init__(using=using)

    def build_params(self, spelling_query=None, **kwargs):
        search_kwargs = super(Elasticsearch7SearchQuery,
                              self).build_params(spelling_query, **kwargs)
        if self.boost_fields:
            search_kwargs['boost_fields'] = self.boost_fields
        if self.boost_negative:
            search_kwargs['boost_negative'] = self.boost_negative
        return search_kwargs

    def add_boost_fields(self, fields):
        """Add boosted fields to the query."""
        self.boost_fields = fields

    def add_boost_negative(self, query, negative_boost):
        """Add negative boost to the query."""
        self.boost_negative = [query, negative_boost]

    def _clone(self, klass=None, using=None):
        clone = super(Elasticsearch7SearchQuery, self)._clone(klass, using)
        clone.boost_fields = self.boost_fields.copy()
        clone.boost_negative = self.boost_negative.copy()
        return clone


class Elasticsearch7BoostingSearchEngine(BaseEngine):
    backend = Elasticsearch7BoostingSearchBackend
    query = Elasticsearch7BoostingSearchQuery
