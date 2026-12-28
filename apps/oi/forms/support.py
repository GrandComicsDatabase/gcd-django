# -*- coding: utf-8 -*-

import re
from copy import copy
from datetime import date
from functools import partial

from dal import autocomplete
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist, MultipleObjectsReturned
from django.core.files import File
from django.db import IntegrityError
from django.forms.utils import pretty_name
from django.forms.widgets import TextInput
from django.utils.functional import cached_property
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from markdownx.widgets import MarkdownxWidget

from apps.gcd.models import ImageType, SourceType
from apps.gcd.templatetags.credits import format_page_count
from apps.oi import states
from apps.oi.models import (_get_revision_lock, _old_text_credits,
                            ImageRevision)
from apps.oi.templatetags.editing import is_locked

CREATOR_CREDIT_HELP = (
    'The %s and similar credits for this sequence, where multiple '
    'credits are separated with semicolons. If the credit applies to '
    'this sequence type but the creator is unknown, enter a question mark.')

NO_CREATOR_CREDIT_HELP = (
    'Check this box if %s does not apply to this sequence%s and leave the '
    '%s field blank. ')


KEYWORDS_HELP = (
    'Search terms for significant objects, locations, or themes depicted '
    'in the content, such as <i>Phantom Zone</i>, <i>red kryptonite</i>, '
    '<i>Vietnam</i>, or <i>time travel</i>. Multiple entries are to be '
    'separated by semi-colons.')

NOTES_HELP = (
    'The notes field is for information that does not fit in other fields, '
    'but is worth noting. For visual structure, one can use the '
    '<a href="https://commonmark.org/help/">markdown syntax</a>. E.g. **bold**'
    ' or *italic* for bold and italic text, respectively. Lists start with a '
    '*, or are numbered, and can be nested by indenting with spaces. '
    'Links have the form [Link](http://a.com). '
    'Internal GCD links to other objects in the database have the '
    'general format [gcd_link_<i>object_name</i>](id), '
    'e.g. [gcd_link_issue](442). '
    'The generated links show under the display name of the object, or one '
    'uses the form [gcd_link_name_<i>object_name</i>](id){Link Title}. '
    'For stories and issues there is also a format to show the date, e.g. '
    '[gcd_link_story_with_date](754).')

# titleCaseField is in static/js/oi/title_case.js, the media of the forms;
# the button sits behind the field name, as To Official in the creator tab
TITLE_CASE_LABEL = (
    'Title: <br class="max-sm:hidden">'
    '<button type="button" class="mx-0 btn-blue-editing inline" '
    'title="Capitalizes the words by the English rules of the wiki page '
    'Title Capitalization. Check the result." '
    'onclick="titleCaseField(this.parentElement.control)">To Title Case'
    '</button>')
# shown under the field by the button after it changed a title in capitals
TITLE_CASE_WARNING = (
    '<p data-title-case="warning" class="hidden font-medium text-red-700">'
    'The title was in capitals only: check the abbreviations and names such '
    'as USA or iTunes, which lost their capitals.</p>')

GENERIC_ERROR_MESSAGE = (
    'Please correct the field errors.  Scroll down to see the specific error '
    'message(s) next to each field.')

# shown by the names formsets of characters, groups, creators and features
OFFICIAL_NAME_MESSAGE = (
    "Exactly one name needs to be marked with 'Is official name'.")


class OfficialNameFormSetMixin:
    """
    Ticks 'Is official name' on the first name row of a new record.

    Used by the names formsets of characters, groups, creators and
    features, whose clean() asks for exactly one official name. A new
    record has no name rows yet, so its first row is the official name
    unless the user ticks another one. Rows that exist, and rows added
    with 'Add Another', keep their own value.
    """

    def get_form_kwargs(self, index):
        """
        Return the keyword arguments of the form of row index.

        The first row of a new record shows its box ticked. On the POST
        the initial value of that box is the value sent, so the box alone
        never makes the row changed: a first row with no name, ticked or
        unticked, is left out, as an empty row is, and clean() counts the
        official name among the other rows.
        """
        kwargs = super().get_form_kwargs(index)
        if index == 0 and self.initial_form_count() == 0:
            ticked = True
            if self.is_bound:
                box = self.form.base_fields['is_official_name'].widget
                ticked = box.value_from_datadict(
                  self.data, self.files,
                  '%s-is_official_name' % self.add_prefix(index))
            kwargs['initial'] = {'is_official_name': ticked}
        return kwargs


DOC_URL = 'https://docs.comics.org/wiki/'

PRINTER_HELP_LINKS = {
    'name': 'Printer',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

PUBLISHER_HELP_LINKS = {
    'name': 'Publisher_Name',
    'year_began': 'Years_of_Publication',
    'year_ended': 'Years_of_Publication',
    'year_began_uncertain': 'Years_of_Publication',
    'year_ended_uncertain': 'Years_of_Publication',
    'country': 'Country',
    'url': 'URL',
    'site': 'External_Sites',
    'notes': 'Notes_%28on_Publisher_Screen%29',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

AWARD_HELP_LINKS = {
}

BRAND_HELP_LINKS = {
    'name': 'Brand',
    'year_began': 'Years_of_Use_%28Brand%29',
    'year_ended': 'Years_of_Use_%28Brand%29',
    'year_began_uncertain': 'Years_of_Use_%28Brand%29',
    'year_ended_uncertain': 'Years_of_Use_%28Brand%29',
    'url': 'URL_%28Brand%29',
    'notes': 'Notes_%28Brand%29',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

CREATOR_HELP_LINKS = {
    'gcd_official_name': 'Credits',
    'date': 'Year_/_Month_/_Date_Fields',
    'birth_country': 'Country_/_Province_/_City_Fields',
    'death_country': 'Country_/_Province_/_City_Fields',
    'birth_province': 'Country_/_Province_/_City_Fields',
    'death_province': 'Country_/_Province_/_City_Fields',
    'birth_city': 'Country_/_Province_/_City_Fields',
    'death_city': 'Country_/_Province_/_City_Fields',
    'bio': 'Biography',
    'whos_who': 'Biography',
    'site': 'External_Sites',
    'notes': 'Notes_(Creators)'
}

CREATOR_ARTINFLUENCE_HELP_LINKS = {
    'influence_name': 'Influence_Name',
    'influence_link': 'Influence_Name',
    'notes': 'Notes_(Creator_Influences)',
}

CREATOR_AWARD_HELP_LINKS = {
    'award_name': 'Award_name',
    'award_year': 'Year_fields',
    'notes': 'Notes_(Creator_Awards)'
}

CREATOR_DEGREE_HELP_LINKS = {
    'school': 'School',
    'degree': 'Degree',
    'degree_year': 'Year_fields',
    'notes': 'Notes_(Creator_Degrees)'
}

CREATOR_MEMBERSHIP_HELP_LINKS = {
    'organization_name': 'Organization_name',
    'membership_type': 'Membership_type',
    'membership_year_began': 'Year_fields',
    'membership_year_ended': 'Year_fields',
    'notes': 'Notes_(Creator_Memberships)'
}

CREATOR_NONCOMICWORK_HELP_LINKS = {
    'work_type': 'Work_Type',
    'publication_title': 'Publication_Title',
    'employer_name': 'Employer_Name',
    'work_title': 'Work_Title',
    'work_role': 'Work_Role',
    'notes': 'Work_Notes_(Non_Comic_Work)',
}

CREATOR_RELATION_HELP_LINKS = {
}

CREATOR_SCHOOL_HELP_LINKS = {
    'school': 'School',
    'school_year_began': 'Year_fields',
    'school_year_ended': 'Year_fields',
    'notes': 'Notes_(Creator_Schools)'
}

INDICIA_PUBLISHER_HELP_LINKS = {
    'name': 'Indicia_Publisher',
    'year_began': 'Years_of_Use_%28Indicia_publisher%29',
    'year_ended': 'Years_of_Use_%28Indicia_publisher%29',
    'year_began_uncertain': 'Years_of_Use_%28Indicia_publisher%29',
    'year_ended_uncertain': 'Years_of_Use_%28Indicia_publisher%29',
    'is_surrogate': 'Surrogate',
    'country': 'Country_%28Indicia_publisher%29',
    'url': 'URL_%28Indicia_publisher%29',
    'notes': 'Notes_%28Indicia_publisher%29',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

INDICIA_PRINTER_HELP_LINKS = {
    'name': 'Indicia_Printer',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

ISSUE_HELP_LINKS = {
    'number': 'Issue_Numbers',
    'variant_name': 'Variant_Issues',
    'title': 'Issue_Title',
    'volume': 'Volume',
    'display_volume_with_number': 'Display_Volume_with_Issue_Number',
    'publication_date': 'Published_Date',
    'indicia_frequency': 'Indicia_frequency',
    'key_date': 'Keydate',
    'on_sale_date': 'On-sale_date',
    'year_on_sale': 'On-sale_date',
    'month_on_sale': 'On-sale_date',
    'day_on_sale': 'On-sale_date',
    'indicia_publisher': 'Indicia_publisher',
    'brand': 'Brand',
    'price': 'Cover_Price',
    'page_count': 'Page_Count',
    'creator': 'Editing',
    'editing': 'Editing',
    'no_editing': 'Editing',
    'indicia_printer': 'Indicia Printer',
    'isbn': 'ISBN',
    'barcode': 'Barcode',
    'rating': "Publisher's_Age_Guidelines",
    'site': 'External_Sites',
    'notes': 'Notes_%28issue%29',
    'keywords': 'Keywords',
    'comments': 'Comments'
}

SEQUENCE_HELP_LINKS = {
    'type': 'Type',
    'title': 'Title',
    'first_line': 'First_Line',
    'feature': 'Feature',
    'feature_object': 'Feature',
    'feature_logo': 'Feature_Logo',
    'page_count': 'Page_Count',
    'genre': 'Genre',
    'creator': 'Credits',
    'credit_type': 'Credits#Credit_Types',
    'is_credited': 'Credits#Credited',
    'is_signed': 'Credits#Signed',
    'script': 'Script',
    'no_script': 'Script',
    'pencils': 'Pencils',
    'no_pencils': 'Pencils',
    'inks': 'Inks',
    'no_inks': 'Inks',
    'colors': 'Colors',
    'no_colors': 'Colors',
    'letters': 'Letters',
    'no_letters': 'Letters',
    'editing': 'Editing',
    'no_editing': 'Editing',
    'universe': 'Universe',
    'characters': 'Character_Appearances',
    'appearing_characters': 'Character_Appearances#Character_Records',
    'group_name': 'Character_Appearances#Character_Records',
    'group_members': 'Character_Appearances#Character_Records',
    'character': 'Character_Appearances#Character_Records',
    'group': 'Character_Appearances#Character_Records',
    'synopsis': 'Synopsis',
    'job_number': 'Job_Number',
    'reprint_notes': 'Reprints',
    'notes': 'Notes',
    'keywords': 'Keywords',
    'comments': 'Comments'
}

BIBLIOGRAPHIC_ENTRY_HELP_LINKS = {
    'page_began': 'Biblio_Pages',
    'page_ended': 'Biblio_Pages',
    'abstract': 'Abstract',
    'doi': 'DOI',
}

SERIES_HELP_LINKS = {
    'name': 'Book_Name',
    'leading_article': 'Book_Name',
    'year_began': 'Years_of_Publication',
    'year_began_uncertain': 'Years_of_Publication',
    'year_ended': 'Years_of_Publication',
    'year_ended_uncertain': 'Years_of_Publication',
    'is_current': 'Years_of_Publication',
    'country': 'Country',
    'language': 'Language',
    'tracking_notes': 'Tracking',
    'notes': 'Series_Notes',
    'keywords': 'Keywords',
    'format': 'Format',
    'color': 'Format',
    'dimensions': 'Format',
    'paper_stock': 'Format',
    'binding': 'Format',
    'publishing_format': 'Format',
    'is_comics_publication': 'Comics_Publication',
    'is_singleton': 'Is_Singleton',
    'publication_type': 'Publication_Type',
    'has_barcode': 'Barcode',
    'has_indicia_frequency': 'Indicia_frequency',
    'has_isbn': 'ISBN',
    'has_issue_title': 'Issue_Title',
    'has_rating': "Publisher's_Age_Guidelines",
    'has_about_comics': 'About_Comics',
    'has_volume': 'Volume',
    'site': 'External_Sites',
    'comments': 'Comments'
}

CHARACTER_HELP_LINKS = {
    'name': 'Character_Table#Character_Table',
    'universe': 'Universe',
    'year_first_published': 'Year_first_published',
    'site': 'External_Sites',
    'description': 'Description_(Characters)',
    'notes': 'Notes_(Characters)',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

GROUP_HELP_LINKS = {
    'name': 'Character_Table#Groups',
    'universe': 'Universe',
    'year_first_published': 'Year_first_published',
    'site': 'External_Sites',
    'description': 'Description_(Characters)',
    'notes': 'Notes_(Characters)',
    'keywords': 'Keywords',
    'comments': 'Comments '
}

CREATOR_HELP_TEXTS = {
    'disambiguation':
        'If needed a short phrase for disambiguation of very similar '
        'creator names can be added.',
    'bio':
        "A short biography (1-4 paragraphs) noting highlights of the career "
        "of the creator, which might include a list of characters created."
        "For visual structure, one can use the "
        "<a href='https://commonmark.org/help/'>markdown syntax</a>."
        "See below after notes for more information.",
    'whos_who':
        "Link to the old Who’s Who, if available.",
}

CREATOR_MEMBERSHIP_HELP_TEXTS = {
    'organization_name':
        "Name of society or other organization, related to an artistic "
        "profession, that the creator holds or held a membership in.",
}

CREATOR_ARTINFLUENCE_HELP_TEXTS = {
    'influence_name':
        "Name of an artistic influence of the creator. We only document "
        "influences self-identified by the creator.",
    'influence_link':
        "If the influence is a creator in our database, link to the creator "
        "record instead of entering the name above.",
}

CREATOR_NONCOMICWORK_HELP_TEXTS = {
    'publication_title':
        "Record the publication title if a physical publication, the title of "
        "a play, movie, television, radio, or live show series, the name or "
        "client of an advertising campaign, name of a fine art piece or "
        "internet site, or feature of a web comic.",
    'employer_name':
        "The name of the entity that paid for the work.",
    'work_title':
        "The title of the individual work, such as the title of an article "
        "or web comic story, episode of a show, illustration in an "
        "ad campaign, or blog entry.",
    'work_years':
        "The years of the work. Separate years by ';', use year-year for "
        "ranges and question marks for uncertain years.",
    'work_urls':
        "Links to either the work or more information about the work, such as"
        " the person's entry in the IMDb, a WorldCat search for a creator, or"
        " a link to a web comic site. One URL per line."
}

CREATOR_RELATION_HELP_TEXTS = {
    'relation_type': "The type of relation between the two creators, where "
                     "'Creator A' has the chosen relation with 'Creator B'"
}

CREATOR_SIGNATURE_HELP_TEXTS = {
    'name': "The text of the signature with an optional description of the "
            "visual of the associated scan.",
    'generic': "A generic signature is used to record the text of a signature "
               "without being specific of the individual visual form."
}

FEATURE_HELP_LINKS = {
    'name': 'Feature',
    'genre': 'Genre',
    'year_first_created': 'Year_first_published',
    'year_first_published': 'Year_first_published',
    'feature_type': 'Adding_a_Missing_Feature',
    'site': 'External_Sites',
    'comments': 'Comments '
}

PUBLISHER_HELP_TEXTS = {
    'year_began':
        'The first year in which the publisher was active with comics.',
    'year_ended':
        'The last year in which the publisher was active with comics. '
        'Leave blank if the publisher is still active.',
    'year_began_uncertain':
        'Check if you are not certain of the beginning year.',
    'year_ended_uncertain':
        'Check if you are not certain of the ending year, or if you '
        'are not certain whether the publisher is still active.',
    'year_overall_began':
        'The first year in which the publisher was active.',
    'year_overall_ended':
        'The last year in which the publisher was active. '
        'Leave blank if the publisher is still active.',
    'year_overall_began_uncertain':
        'Check if you are not certain of the beginning year.',
    'year_overall_ended_uncertain':
        'Check if you are not certain of the ending year, or if you '
        'are not certain whether the publisher is still active.',
    'notes':
        "Anything that doesn't fit in other fields.  These notes are part "
        "of the regular display.",
    'keywords':
        KEYWORDS_HELP,
    'url':
        'The official web site of the publisher.  Must include "http://" or '
        '"https://", for example "https://www.example.com" not '
        '"www.example.com"', }

PRINTER_HELP_TEXTS = PUBLISHER_HELP_TEXTS.copy()
PRINTER_HELP_TEXTS.update({
    'year_began':
        'The first year in which the printer was active with comics.',
    'year_ended':
        'The last year in which the printer was active with comics. '
        'Leave blank if the printer is still active.',
    'year_ended_uncertain':
        'Check if you are not certain of the ending year, or if you '
        'are not certain whether the printer is still active.',
    'year_overall_began':
        'The first year in which the printer was active.',
    'year_overall_ended':
        'The last year in which the printer was active. '
        'Leave blank if the printer is still active.',
    'year_overall_ended_uncertain':
        'Check if you are not certain of the ending year, or if you '
        'are not certain whether the printer is still active.',
    'url':
        'The official web site of the printer.  Must include "http://" or '
        '"https://", for example "https://www.example.com" not '
        '"www.example.com"'
})

SERIES_HELP_TEXTS = {
    'name':
        'Series name as it appears in the indicia (or cover only if there '
        'is no indicia).',
    'leading_article':
        'Check if the name starts with an article.',
    'color':
        'What sort of color is used in the printing.  Common '
        'values include color, four color, painted, '
        'two color, duotone, and black and white. '
        'This may change over the life of the series.',
    'dimensions':
        'The size of the comic, such as standard Golden Age US '
        '(or Silver or Modern), A4, A5, tabloid, digest, width x height: '
        '8.5 in. x 11 in., 21 cm x 28 cm. This may change over the life of '
        'the series.',
    'paper_stock':
        'Type of paper used for the interior pages, such as '
        'newsprint, glossy, bond, Mando, Baxter, etc.  Information '
        'about cover paper stock may also be noted. This may change '
        'over the life of the series.',
    'binding':
        'Binding type, such as saddle-stitched (stapled in the spine, '
        'like most U.S. monthly comics), stapled (from front cover '
        'through to back cover, near the spine), bound, squarebound, '
        'perfect bound, hardcover, trade paperback, mass market '
        'paperback. This may change over the life of the series.',
    'publishing_format':
        'Indicates the nature of this publication as a series (or '
        'non-series), such as ongoing series, limited series, '
        'miniseries, maxiseries, one-shot, graphic novel.  '
        '"was ongoing series" may be used if it has ceased '
        'publication.',
    'publication_type':
        "Describe the publication format for user reference.",
    'year_began':
        'Year first issue published.',
    'year_ended':
        'Leave blank if the series is still producing new issues.',
    'year_began_uncertain':
        'Check if you are not certain of the beginning year.',
    'year_ended_uncertain':
        'Check if you are not certain of the ending year.',
    'is_current':
        'Check if new issues are still being produced for this '
        'series. Only uncheck after the last issue is approved '
        'and in our database.',
    'tracking_notes':
        'Field to track numbering from one series to another. '
        'Supports the same Markdown formatting and links as Notes.',
    'has_barcode':
        "Barcodes are present for issues of this series.",
    'has_indicia_frequency':
        "Indicia frequencies are present for issues of this series.",
    'has_indicia_printer':
        "Indicia printers are present for issues of this series.",
    'has_isbn':
        "ISBNs are present for issues of this series.",
    'has_issue_title':
        "Titles are present for issues of this series.",
    'has_volume':
        "Volume numbers are present for issues of this series.",
    'has_rating':
        "Publisher's age guidelines are present for issues of this "
        "series.",
    'is_comics_publication':
        "Publications in this series are mostly comics publications.",
    'has_publisher_code_number':
        "Publisher code numbers from the approved number list are present "
        "for issues of this series.",
    'has_about_comics':
        "Issues in this series can contain sequences about comics.",
    'is_singleton':
        "Series consists of one and only one issue by design. "
        "Note that for an added series, or for a series with no issues, an "
        "issue with no issue number will be created upon approval.",
    'keywords':
        KEYWORDS_HELP,
}

ISSUE_LABELS = {
    'indicia_publisher': 'Indicia/colophon publisher',
    'indicia_pub_not_printed': 'Indicia/colophon pub. not printed',
    'key_date': 'Keydate',
    'isbn': 'ISBN',
    'no_isbn': 'No ISBN',
    'rating': "Publisher's age guidelines",
    'no_rating': "No publisher's age guidelines",
    'brand_emblem': "Publisher's brand emblem",
    'no_brand': "No publisher's brand emblem",
}

# a migrated text credit can bring a description such as "Editor"
CREDIT_NAME_LABEL = (
    'Credit description: '
    '<button type="button" class="mx-0 btn-blue-editing inline" '
    'onclick="const field = this.parentElement.control; '
    'field.value = field.value.toLowerCase()">To Lower Case</button> '
    )

ISSUE_HELP_TEXTS = {
    'number':
        'The issue number (or other label) as it appears in the indicia. '
        'If there is no indicia the cover number may be used. '
        'Series that number by year (mostly European series) should write '
        'the year after a slash: <i>4/2009</i> for issue #4 in publication '
        'year 2009.  Place brackets around an issue number if there is an '
        'indicia but the number does not appear in it.  Use <i>[nn]</i> or '
        'the next logical number in brackets like <i>[2]</i> if '
        'there is no number printed anywhere on the issue.',

    'title':
        'The title of the issue. Refer to the wiki for the '
        'cases when an issue can have a title.',
    'no_title':
        'Check if there is no title.',

    'volume':
        'Volume number (only if listed on the item). For collections '
        'or other items that only have a volume or book number, '
        'put the same number in both this field and the issue number '
        'and do *not* check "Display volume with number". ',
    'no_volume':
        'If there is no volume, check this box and leave the volume field '
        'blank. This lets us distinguish between confirmed no-volume '
        'issues and issues indexed before we started tracking volume.',
    'display_volume_with_number':
        'Check to cause the site to display the volume as part of the '
        'issue number.  For example with a volume of "2" and an issue '
        'number of "1", checking this box will display "v2#1" instead '
        'of just "1" in the status grids and issues lists for the series.',
    'publication_date':
        'The publication date as printed on or in the comic, using the full '
        'year and the name of the month (if any) spelled out. Any part of the '
        'date that is not printed on the comic but is known should be put '
        'in square brackets, such as <i>[January] 2009</i>. ',
    'key_date':
        'Keydate is a translation of the publication date, possibly '
        'supplemented by the on-sale date, into numeric '
        'form for chronological ordering and searches. It is in the '
        'format YYYY-MM-DD, where the parts of the date not given are '
        'filled up with 00. For comics dated only by year, the keydate '
        'is YYYY-00-00. For comics only dated by month the day (DD) '
        'is 00. For the month (MM) on quarterlies, use 04 for Spring, '
        '07 for Summer, 10 for Fall and 01 or 12 for Winter (in the '
        'northern hemisphere, shift accordingly in the southern).',
    'on_sale_date_uncertain':
        'The uncertain flag only relates to the actual entered data, '
        'therefore if e.g. no day is entered, but the month and year are '
        'certain, the uncertain flag is not set.',
    'indicia_frequency':
        'If relevant, the frequency of publication specified in the '
        'indicia, which may not match the actual publication schedule. '
        'This is most often found on ongoing magazine series.',
    'no_indicia_frequency':
        'Check this box if there is no publication frequency printed '
        'on the comic.',
    'no_indicia_printer':
        'Check this box if there is no printer given in the issue.',
    'price':
        'Price in ISO format (<i>0.50 USD</i> for 50 cents (U.S.), '
        '<i>2.99 CAD</i> for $2.99 Canadian.  Use a format like '
        '<i>2/6 [0-2-6 GBP]</i> for pre-decimal British pounds. '
        'Use <i>0.00 FREE</i> for free issues. '
        'Separate multiple prices with a semicolon.  Use parentheses '
        'after the currency code for notes: <i>2.99 USD; 3.99 USD '
        '(newsstand)</i>. Use country codes after the currency code if more '
        'than one price uses the same currency: '
        '<i>3,99 EUR DE; 3,50 EUR AT; 1,50 EUR FR</i>.',
    'page_count':
        "Count of all pages in the issue, including the covers but "
        "excluding dust jackets and inserts.  A single sheet of paper "
        "folded in half would count as 4 pages.",
    'page_count_uncertain':
        "Check if you do not know or aren't sure about the page count.",

    'editing':
        'Text credits can be used for creators not currently in the '
        'database or for special credit entries. ',
    'no_editing':
        'Check if there is no editor or similar credit (such as '
        'publisher) for the issue as a whole.',
    'keywords':
        KEYWORDS_HELP,
    'indicia_publisher':
        'The exact corporation listed as the publisher in the '
        'indicia or colophon, if any.  If there is none, the copyright '
        'holder (if any) may be used, with a comment in the notes field',
    'indicia_pub_not_printed':
        "Check this box if no publisher name is listed "
        "in the indicia or colophon.",
    'brand_emblem':
        "The publisher's logo or tagline on the cover of the comic, "
        "if any. If no matching brand emblem exists, it either "
        " needs to be added to the database, or information for the "
        "years used of an existing one needs to be changed.",
    'no_brand':
        "Some comics do not have any identifiable brand marks. Check "
        "this box if there is no publisher's logo or tagline.",
    'isbn':
        'The ISBN as printed on the item. Do not use this field for '
        'numbering systems other than ISBN. If both ISBN 10 and '
        'ISBN 13 are listed, separate them with a semi-colon. '
        ' Example: <i>978-0-307-29063-2; 0-307-29063-8</i>.',
    'no_isbn':
        "Check this box if there is no ISBN.",
    'barcode':
        'The barcode as printed on the item with no spaces. In case '
        'two barcodes are present, separate them with a semi-colon.',
    'no_barcode':
        'Check this box if there is no barcode.',

    'rating':
        "The publisher's age guidelines as printed on the item.",
    'no_rating':
        "Check this box if there are no publisher's age guidelines.",
}

VARIANT_NAME_HELP_TEXT = (
    'Name of this variant. Examples are: <i>Cover A</i> (if listed as such in '
    'the issue), <i>Second Printing</i>, <i>Newsstand</i>, <i>Direct</i>, or '
    'the name of the artist if different from the base issue.')

VARIANT_COVER_STATUS_HELP_TEXT = (
    'Select among <i>variant with both cover artwork and cover image scan '
    'identical to base</i> (No Difference), '
    '<i>variant with different cover image scan, but cover artwork identical '
    'to base</i> (Only Scan Difference), and '
    '<i>variant with cover artwork different to base</i> '
    '(Artwork Difference).')

BIBLIOGRAPHIC_ENTRY_HELP_TEXT = {
    'page_began': 'Enter the first and if existing last page.',
    'abstract': 'The printed abstract of the bibliographic entry.',
    'doi': 'The Digital Object Identifier (DOI) for the entry.',
}


def _set_help_labels(self, help_links):
    for field in self.fields:
        if field in help_links:
            if not self.fields[field].label:
                label = pretty_name(field)
            else:
                label = self.fields[field].label
            self.fields[field].label = mark_safe(
                label +
                ' <a href="%s%s" target=_blank>[?]</a>' %
                (DOC_URL, help_links[field]))


def _set_title_case_button(form, language):
    """
    Put the To Title Case button in the label of the title field, behind
    the field name and its colon, and its warning in the help text, only
    for a series in English: the button applies the English rules.
    """
    if language.code == 'en':
        title = form.fields['title']
        title.label = TITLE_CASE_LABEL
        title.label_suffix = ''
        title.help_text += TITLE_CASE_WARNING


def _init_no_isbn(series, revision):
    """
    Set nice defaults for the no_isbn flag if we can figure out when this is.
    """
    if revision is not None and revision.issue is not None:
        return revision.issue.no_isbn

    if series.year_ended and series.year_ended < 1970:
        return True

    return False


def _init_no_barcode(series, revision):
    """
    Set nice defaults for no_barcode if we can figure out when this is.
    """
    if revision is not None and revision.issue is not None:
        return revision.issue.no_barcode

    if series.year_ended and series.year_ended < 1974:
        return True

    return False


def _render_known_choices(widget, known, selected_choices):
    """
    Keep only the empty choice and the chosen ones, as ModelSelect2 does.

    It stands for filter_choices_to_render of the ModelSelect2 widget of a
    credit row (see CreditRevisionFormSet.add_fields). The chosen choices
    come from known(), the choices the formset read for all its rows at
    once. ModelSelect2 reads them only for a value that is none of them:
    a value that is the id of no record.
    """
    chosen = [choice for choice in selected_choices if choice]
    choices = known()
    if not all(choice in choices for choice in chosen):
        return type(widget).filter_choices_to_render(widget,
                                                     selected_choices)
    field = widget.choices.field
    empty = [('', field.empty_label)] if field.empty_label is not None else []
    widget.choices = empty + [choices[choice] for choice in chosen]


def _known_record(field, known, value):
    """
    Return the record of the value a credit row sent in a record field.

    It stands for to_python of the field of a sent form (see
    CreditRevisionFormSet.add_fields). The record is a copy of the one in
    known(), the records the formset read for all its rows at once, so
    that each row has its own, as from the field. A value that is none
    of them goes to the field, which reads it or refuses it.
    """
    record = known().get(str(value))
    if record is None:
        return type(field).to_python(field, value)
    return copy(record)


def _clean_fields_not_read(row, exclude=None):
    """
    Check the fields of the credit row, but not the records it holds.

    It stands for clean_fields of the credit row of a sent form (see
    CreditRevisionFormSet.add_fields). The row holds the record of each
    record field that its form read. The model would read that record
    again, one row at a time, only to see that it exists.
    """
    read = {field.name for field in row._meta.concrete_fields
            if field.is_relation
            and field.get_cached_value(row, None) is not None}
    type(row).clean_fields(row, exclude={*(exclude or ()), *read})


class CreditRevisionFormSet(forms.BaseInlineFormSet):
    """
    Credits formset of the edit form of a sequence or an issue.

    It reads the old text credits of all its saved rows at once, when the
    first row is built, and hands them to each saved row for its Revert
    migration box (see _init_revert_migration). It also reads at once the
    records its rows offer or have chosen: the credit types of a plain
    list, the creators and signatures of the autocomplete boxes and, in a
    sent form, the record of each value of its rows (see add_fields), so
    that the reads of the page, of its check and of its Save do not grow
    with its rows. Save writes each row.
    """

    # The relations that the form follows from the record of an
    # autocomplete box (CreatorNameDetail and CreatorSignature: the
    # creator and its birth year, for the label of the record and for the
    # check of the signature), read in the same query as the records.
    label_related = {'creator': ['creator__birth_date'],
                     'signature': ['creator__birth_date']}

    def add_fields(self, form, index):
        """
        Share the records of the record fields of the row with all rows.

        A plain list (the credit type) gets the choices the formset read
        for the first row. A ModelSelect2
        box gets the choices of the values the rows hold, read at its first
        rendering. The box keeps its class, whose name is the CSS class
        that the page writes for it. Each record field (the row itself, its
        creator, credit type and signature) takes the record of a sent
        value from one read for all rows, and the model does not read that
        record again.
        """
        super().add_fields(form, index)
        form.instance.clean_fields = partial(_clean_fields_not_read,
                                             form.instance)
        for name, field in form.fields.items():
            if isinstance(field, forms.ModelChoiceField):
                field.to_python = partial(
                  _known_record, field,
                  partial(self._chosen_records, name, field))
            if isinstance(field.widget, autocomplete.ModelSelect2):
                field.widget.filter_choices_to_render = partial(
                  _render_known_choices, field.widget,
                  partial(self._chosen_choices, name, field))
            elif (isinstance(field, forms.ModelChoiceField)
                  and type(field.widget) is forms.Select):
                field.choices = self._list_choices(name, field)

    def _list_choices(self, name, field):
        """
        Return the choices of the plain list field of a row.

        The records are read once per field name: the rows of one formset
        offer the same records (the issue form sets its credit types in
        __init__, which runs before add_fields for each row and for the
        empty form). The empty choice follows the field of the row, as
        each row may set its own empty_label.
        """
        records = self._read_records.get(name)
        if records is None:
            records = self._read_records[name] = list(field.queryset)
        iterator = field.iterator(field)
        empty = ([('', field.empty_label)]
                 if field.empty_label is not None else [])
        return empty + [iterator.choice(record) for record in records]

    def _chosen_choices(self, name, field):
        """
        Return the choices of the values the rows hold in field name.

        They are made at the first call from the records of those values
        (see _chosen_records), and kept by the value as text.
        """
        known = self._known_choices.get(name)
        if known is None:
            iterator = field.iterator(field)
            known = self._known_choices[name] = {
              value: iterator.choice(record) for value, record
              in self._chosen_records(name, field).items()}
        return known

    def _chosen_records(self, name, field):
        """
        Return the records of the values the rows hold in field name.

        They are read in one query at the first call, with the relations
        the form follows from the record, and kept by the value as text.
        A value that is no record id is left out, so that its row falls
        back to the field or to ModelSelect2.
        """
        known = self._known_records.get(name)
        if known is None:
            values = {str(form[name].value()) for form in self.forms}
            records = field.queryset.filter(
              pk__in=[value for value in values if value.isdigit()])
            related = self.label_related.get(name)
            if related:
                records = records.select_related(*related)
            known = self._known_records[name] = {
              str(record.pk): record for record in records}
        return known

    @cached_property
    def _read_records(self):
        """
        Return the records of the plain lists, by field name.

        The name alone is the key, as all rows of the formset offer the
        same records in a field (see _list_choices).
        """
        return {}

    @cached_property
    def _known_choices(self):
        """Return the choices of the autocomplete boxes, by field name."""
        return {}

    @cached_property
    def _known_records(self):
        """Return the records of the values of the rows, by field name."""
        return {}

    @cached_property
    def old_text_credits(self):
        """Return the old text credits of the saved rows, by row id."""
        if self.instance.pk is None:
            return {}
        rows = self.model._default_manager.filter(
          **{self.fk.name: self.instance})
        return _old_text_credits(self.instance, rows)

    def get_form_kwargs(self, index):
        """Give a saved row the old text credits; new rows have none."""
        kwargs = super().get_form_kwargs(index)
        if index is not None and index < self.initial_form_count():
            kwargs['old_text_credits'] = self.old_text_credits
        return kwargs


def _init_revert_migration(form, old_text_credits):
    """
    Keep the revert checkbox only on a row traced to one old text credit.

    old_text_credits maps a row id to its old text credit, as the credits
    formset read it, or is None. The credit is kept as old_text_credit for
    the save, and the help text shows it, escaped as it is rendered safe.
    """
    credit = (old_text_credits or {}).get(form.instance.pk)
    form.old_text_credit = credit
    if credit is None:
        del form.fields['revert_migration']
    else:
        form.fields['revert_migration'].help_text = format_html(
          'On saving, remove this credit and put <i>{}</i> back in the '
          'text field.', credit)


def _clean_revert_migration(form):
    """Refuse a revert with Save And Migrate, which would migrate it again."""
    if form.cleaned_data.get('revert_migration') \
       and 'save_migrate' in form.data:
        form.add_error('revert_migration',
                       'Save And Migrate would migrate this credit again. '
                       'Use Save to revert it.')


class HiddenInputWithHelp(forms.TextInput):
    input_type = 'hidden'

    def __init__(self, *args, **kwargs):
        super(HiddenInputWithHelp, self).__init__(*args, **kwargs)
        self.attrs = kwargs.get('attrs', {})
        self.key = self.attrs.get('key', False)

    @property
    def is_hidden(self):
        # As of Django 1.7 this is tied to whether input_type is 'hidden',
        # which then means that it is not rendered in line with the
        # non-hidden fields.  Override this so that we can get the
        # help text to appear in the appropriate order among the regular
        # form fields.
        return False

    def render(self, name, value, renderer=None, *args, **kwargs):
        return mark_safe(super(HiddenInputWithHelp, self).render(name, value,
                                                                 self.attrs))


def _get_comments_form_field():
    return forms.CharField(
        widget=forms.Textarea(attrs={'class': 'w-full lg:w-4/5',
                                     'rows': 5}), required=False,
        help_text='Information about the changes submitted. Will not be '
                  'displayed, but is stored in the change history.')


def _check_year_range(form):
    """
    Raise a ValidationError if a year began or ended that was changed is
    not between 1700 and next year. A year already stored stays allowed,
    so that old data does not block an unrelated change.
    """
    last_year = date.today().year + 1
    for field in ('year_began', 'year_ended'):
        year = form.cleaned_data.get(field)
        if year is not None and field in form.changed_data and \
           not 1700 <= year <= last_year:
            raise forms.ValidationError(
              '%s must be between 1700 and %d.' % (
                field.replace('_', ' ').capitalize(), last_year))


def _check_year_order(cleaned_data):
    """
    Raise a ValidationError if a year ended is before its year began.
    """
    for began, ended in (('year_began', 'year_ended'),
                         ('year_overall_began', 'year_overall_ended')):
        if cleaned_data.get(began) and cleaned_data.get(ended) and \
           cleaned_data[ended] < cleaned_data[began]:
            raise forms.ValidationError(
              '%s cannot be before %s.' % (
                ended.replace('_', ' ').capitalize(),
                began.replace('_', ' ')))


def _clean_keywords(cleaned_data):
    keywords = cleaned_data['keywords']
    if keywords is not None and keywords != '':
        not_allowed = False
        for c in ['<', '>', '{', '}', ':', '/', '\\', '|', '@', ',', '\n',
                  '’']:
            if c in keywords:
                not_allowed = True
                break
        if not_allowed:
            raise forms.ValidationError(
                'The following characters are not allowed in a keyword: '
                '< > { } : / \\ | @ , ’ Also a linebreak is not allowed.')
        for keyword in keywords.split(';'):
            if len(keyword) >= 100:
                raise forms.ValidationError(
                    'A keyword cannot be longer than 100 characters.')
            if keyword.strip() == '':
                raise forms.ValidationError(
                  'An extra ";" needs to removed.')
    return keywords


def _strip_list(value):
    """Strip whitespace and trailing ';' of a ';'-separated list."""
    value = value.strip()
    end = len(value)
    while end and (value[end - 1] == ';' or value[end - 1].isspace()):
        end -= 1
    return value[:end]


def init_data_source_fields(field_name, revision, fields):
    data_source_revision = revision.changeset.datasourcerevisions\
                                             .filter(field=field_name)
    if data_source_revision:
        # TODO we want to be able to support more than one revision
        data_source_revision = data_source_revision[0]
        if not data_source_revision.deleted:
            fields['%s_source_description' % field_name].initial = \
                                        data_source_revision.source_description
            fields['%s_source_type' % field_name].initial = \
                data_source_revision.source_type


def add_data_source_fields(form, field_name):
    form.fields['%s_source_description' % field_name] = forms.CharField(
      widget=forms.Textarea(attrs={'class': 'w-full', 'rows': '3'}),
      required=False)
    form.fields['%s_source_type' % field_name] = forms.ModelChoiceField(
      queryset=SourceType.objects.all(), required=False)


def insert_data_source_fields(field_name, ordering, fields, insert_after):
    index = ordering.index(insert_after)

    ordering.insert(index+1, '%s_source_description' % field_name)
    fields.update({'%s_source_description' % field_name: forms.CharField(
      widget=forms.Textarea(attrs={'class': 'w-full lg:w-4/5', 'rows': '3'}),
      required=False)})

    ordering.insert(index+2, '%s_source_type' % field_name)
    fields.update({'%s_source_type' % field_name: forms.ModelChoiceField(
                        queryset=SourceType.objects.all(), required=False)})


def _create_embedded_image_revision(instance, file, object_name):
    if not instance.image_revision:
        image_revision = ImageRevision(type=ImageType.objects.get(
                                            name=object_name),
                                       changeset_id=1)
        image_revision.save()
        instance.image_revision = image_revision
    else:
        image_revision = instance.image_revision
    image_revision.image_file.save(str(image_revision.id) + '.jpg',
                                   content=File(file))
    return instance


def _save_runtime_embedded_image_revision(instance, revision, image):
    instance.image_revision.changeset = revision.changeset
    instance.image_revision.object_id = instance.id
    content_type = ContentType.objects.get_for_model(instance)
    instance.image_revision.content_type = content_type

    if revision.source and image:
        img_lock = _get_revision_lock(image,
                                      changeset=revision.changeset)
        if img_lock is None:
            lock = is_locked(image)
            if lock.changeset != revision.changeset:
                raise IntegrityError("needed Image lock not possible")
        previous = image.revisions.filter(
                            changeset__state=states.APPROVED).last()
        instance.image_revision.previous_revision = previous
        instance.image_revision.is_replacement = True
        instance.image_revision.image = image

    instance.image_revision.save()

    return instance


def combine_reverse_relations(choices, additional_choices):
    choices.extend(additional_choices)
    choices.sort()
    for choice in additional_choices:
        index = choices.index(choice)
        choices.insert(index, tuple((-choice[0], choice[1])))
        choices.pop(index+1)
    choices.insert(0, (None, '--------'))
    return choices


class PageCountInput(TextInput):
    def render(self, name, value, renderer=None, attrs=None):
        try:
            value = format_page_count(value)
        except ValueError:
            pass
        return super(PageCountInput, self).render(name, value, attrs)


class ForeignKeyField(forms.IntegerField):
    def __init__(self, queryset, target_name=None, **kwargs):
        forms.IntegerField.__init__(self, **kwargs)
        self.queryset = queryset
        if target_name is not None:
            self.target_name = target_name

    def clean(self, value):
        id = forms.IntegerField.clean(self, value)
        if id is None:
            return id
        try:
            return self.queryset.get(id=id)
        except ObjectDoesNotExist:
            raise forms.ValidationError("%d is not the ID of a valid %s" %
                                        (id, self.target_name))
        except MultipleObjectsReturned:
            raise forms.ValidationError(
              "%d matched multiple instances of %s" % (id, self.target_name))


class KeywordsWidget(forms.TextInput):
    def render(self, name, value, renderer=None, attrs=None):
        if value is not None and not isinstance(value, str):
            value = '; '.join([
                o.tag.name for o in value.select_related("tag")])
        return super(KeywordsWidget, self).render(name, value, attrs)


# TODO: Is this used anywhere?
class KeywordsField(forms.CharField):
    _SPLIT_RE = re.compile(r'\s*;\s*')
    _NOT_ALLOWED = ['<', '>', '{', '}', ':', '/', '\\', '|', '@', ',']

    widget = KeywordsWidget

    def clean(self, value):
        value = super(KeywordsField, self).clean(value)
        value.strip()

        for c in self._NOT_ALLOWED:
            if c in value:
                raise forms.ValidationError(
                    'The following characters are not allowed in a keyword: ' +
                    ' '.join(self._NOT_ALLOWED))

        keywords = [k for k in self._SPLIT_RE.split(value) if k]
        keywords.sort()
        return keywords


class ModifiedPagedownWidget(MarkdownxWidget):
    pass


class BaseForm(forms.ModelForm):
    notes = forms.CharField(widget=MarkdownxWidget(
      attrs={'class': 'w-full lg:w-4/5', 'rows': 7}), required=False,
      help_text=NOTES_HELP)

    comments = _get_comments_form_field()


class KeywordBaseForm(BaseForm):
    keywords = forms.CharField(widget=forms.Textarea(
      attrs={'class': 'w-full lg:w-4/5', 'rows': '3'}), required=False)

    def clean_keywords(self):
        return _clean_keywords(self.cleaned_data)


class CharacterBaseForm(KeywordBaseForm):
    description = forms.CharField(widget=MarkdownxWidget(
      attrs={'class': 'w-full lg:w-4/5', 'rows': 7}), required=False,
      help_text='A concise description, including background and premise. '
                'For visual structure, one can use the '
                '<a href="https://commonmark.org/help/">markdown syntax</a>. '
                'See below after notes for more information.')
