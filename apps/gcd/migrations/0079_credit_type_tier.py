"""
The top tiers of the credit types, and the type of ballot 382.

Ballots 375, 378 and 382 ask "In the credits table, shall the following
top tiers be added?". Each of the 14 credit types of the site gets the
tier of its first role, and the new credit type "publishing and business"
of the tier "Publishing and Business Personnel" follows editing in the
sort order. No credit changes.
"""
from django.db import migrations, models

WRITING, ART, LETTERS, EDITING, PUBLISHING_AND_BUSINESS_PERSONNEL = \
    1, 2, 3, 4, 5
# The ids of the credit types of the site and their tiers: script and
# the combined types that start with it are Writing; pencils, inks,
# colors, painting and their combinations are Art (ballot 378).
TIERS_BY_TYPE = {
    1: WRITING, 10: WRITING, 11: WRITING, 12: WRITING, 13: WRITING,
    2: ART, 3: ART, 4: ART, 7: ART, 8: ART, 9: ART, 14: ART,
    5: LETTERS,
    6: EDITING,
}
# The id of the new type, as PUBLISHING_AND_BUSINESS in
# apps/gcd/models/story.py, and its place after editing (50).
NEW_TYPE_ID = 15
NEW_TYPE_NAME = 'publishing and business'
NEW_TYPE_SORT_CODE = 60


def set_tiers_and_add_type(apps, schema_editor):
    """
    Give the credit types of the site their tier and add the new type,
    once: a second run finds it. A reverse keeps the new type while a
    credit uses it and drops the tier column, so a run after it finds the
    type without a tier and gives it its tier too.
    """
    CreditType = apps.get_model('gcd', 'CreditType')
    for type_id, tier in TIERS_BY_TYPE.items():
        CreditType.objects.filter(id=type_id).update(tier=tier)
    CreditType.objects.get_or_create(
        id=NEW_TYPE_ID,
        defaults={'name': NEW_TYPE_NAME, 'sort_code': NEW_TYPE_SORT_CODE,
                  'tier': PUBLISHING_AND_BUSINESS_PERSONNEL})
    CreditType.objects.filter(id=NEW_TYPE_ID).update(
        tier=PUBLISHING_AND_BUSINESS_PERSONNEL)


def remove_added_type(apps, schema_editor):
    """
    Remove the new type when no sequence or issue credit uses it; a type
    in use stays, so that going back deletes no credit.
    """
    CreditType = apps.get_model('gcd', 'CreditType')
    StoryCredit = apps.get_model('gcd', 'StoryCredit')
    IssueCredit = apps.get_model('gcd', 'IssueCredit')
    if StoryCredit.objects.filter(credit_type_id=NEW_TYPE_ID).exists() or \
       IssueCredit.objects.filter(credit_type_id=NEW_TYPE_ID).exists():
        return
    CreditType.objects.filter(id=NEW_TYPE_ID).delete()


class Migration(migrations.Migration):
    """Add the tier of the credit types and the new credit type."""

    dependencies = [
        ('gcd', '0078_publisher_sort_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='credittype',
            name='tier',
            field=models.PositiveSmallIntegerField(
                choices=[(1, 'Writing'), (2, 'Art'), (3, 'Letters'),
                         (4, 'Editing'),
                         (5, 'Publishing and Business Personnel')],
                null=True),
        ),
        migrations.RunPython(set_tiers_and_add_type, remove_added_type),
    ]
