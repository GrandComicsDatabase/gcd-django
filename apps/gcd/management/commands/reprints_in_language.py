"""
List the stories or issues of a publisher, series or feature with or
without a reprint in a language, as CSV.
"""

import csv

from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.urls import reverse

from apps.gcd.views.details import (annotate_reprinted, in_scope,
                                    issue_counts, original_stories,
                                    stories_by_reprint)
from apps.stddata.models import Language


def _issue_url(issue_id):
    return settings.SITE_URL.rstrip('/') + reverse(
        'show_issue', kwargs={'issue_id': issue_id})


class Command(BaseCommand):
    help = (
        'List the original stories, or issues, of a publisher, series or '
        'feature that have no reprint in a language, or with --reprinted '
        'those that have one. For example the stories of a series never '
        'reprinted in German: --series 12345 --language de). Only reprints '
        'recorded in the GCD count.'
    )

    def add_arguments(self, parser):
        scope = parser.add_argument_group(
            'scope', 'At least one of these, they can be combined.')
        scope.add_argument('--publisher', type=int,
                           help='Stories of this publisher id.')
        scope.add_argument('--series', type=int,
                           help='Stories of this series id.')
        scope.add_argument('--feature', type=int,
                           help='Stories of this feature id.')

        parser.add_argument('--reprinted', action='store_true',
                            help='List the stories or issues with a reprint '
                                 'in the language, instead of those '
                                 'without.')
        parser.add_argument('--list', default='stories',
                            choices=['stories', 'issues'],
                            help='List the stories, or the issues all of '
                                 'whose stories match (default: stories).')
        parser.add_argument('--partial', action='store_true',
                            help='With --list issues, also the issues where '
                                 'only some of the stories match.')
        parser.add_argument('--country',
                            help='Country code of the original series.')
        parser.add_argument('--language',
                            help='Language code of the reprints.')
        parser.add_argument('--hops', type=int, default=1, choices=[0, 1, 2],
                            help='Also count reprints of reprints, up to '
                                 'this many steps (default: 1).')

    def handle(self, *args, **options):
        if not (options['publisher'] or options['series']
                or options['feature']):
            raise CommandError(
                'Give a --publisher, --series and/or --feature id.')
        if options['partial'] and options['list'] != 'issues':
            raise CommandError('--partial only works with --list issues.')
        if not Language.objects.filter(code=options['language']).exists():
            raise CommandError('Unknown language code: %s'
                               % options['language'])

        stories = in_scope(
            original_stories(options['country']),
            publisher_id=options['publisher'],
            series_id=options['series'],
            feature_id=options['feature'])
        stories = annotate_reprinted(stories, options['language'],
                                     options['hops'])

        writer = csv.writer(self.stdout, lineterminator='\n')
        if options['list'] == 'stories':
            self._write_stories(writer, stories, options['reprinted'])
        else:
            self._write_issues(writer, stories, options['reprinted'],
                               options['partial'])

    def _write_stories(self, writer, stories, reprinted):
        writer.writerow(['story_id', 'issue_id', 'publisher', 'series',
                         'year_began', 'issue', 'sequence', 'title', 'url'])
        for story in stories_by_reprint(stories, reprinted).iterator():
            series = story.issue.series
            writer.writerow([
                story.id, story.issue_id, series.publisher.name, series.name,
                series.year_began, story.issue.number,
                story.sequence_number, story.title,
                _issue_url(story.issue_id)])

    def _write_issues(self, writer, stories, reprinted, partial):
        header = ['issue_id', 'publisher', 'series', 'year_began', 'issue']
        if partial:
            header += ['stories',
                       'reprinted' if reprinted else 'not_reprinted']
        writer.writerow(header + ['url'])
        for issue in issue_counts(stories, reprinted, partial).iterator():
            row = [issue['issue_id'], issue['issue__series__publisher__name'],
                   issue['issue__series__name'],
                   issue['issue__series__year_began'],
                   issue['issue__number']]
            if partial:
                row += [issue['stories'], issue['match']]
            writer.writerow(row + [_issue_url(issue['issue_id'])])
