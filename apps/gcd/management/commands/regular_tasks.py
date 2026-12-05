"""
Run the clean-ups the site needs at regular times.

For the server's cron, once a night; with stdout thrown away, cron mails
only the errors:

    15 4 * * * cd <site> && python manage.py regular_tasks > /dev/null
"""

from django.core.management import BaseCommand, call_command


class Command(BaseCommand):
    """Delete the keywords that no record uses any more."""

    help = 'Run the regular clean-ups: delete the unused keywords.'

    def handle(self, *args, **options):
        """Run the remove_orphaned_tags command of taggit."""
        call_command('remove_orphaned_tags', stdout=self.stdout)
