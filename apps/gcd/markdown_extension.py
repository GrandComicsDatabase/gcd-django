import re
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from html import unescape

from django.db.models import Prefetch

# Initialize the package before its submodules to avoid circular imports when
# Django's autoreloader and system checks load Markdown concurrently.
import markdown
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor
from markdown.inlinepatterns import InlineProcessor
from markdown.postprocessors import Postprocessor
from markdown.preprocessors import Preprocessor
from xml.etree.ElementTree import Element

import nh3

from django.conf import settings
from django.utils.safestring import mark_safe
from django.utils.html import urlize


MARKDOWN_CLASSES = {
    'p': 'pt-4',
    'ul': 'list-disc list-outside ps-8',
    'ol': 'list-decimal list-outside ps-8',
}
BLOCK_TAGS = {
    'blockquote', 'dd', 'div', 'dl', 'dt', 'h1', 'h2', 'h3', 'h4', 'h5',
    'h6', 'hr', 'li', 'ol', 'p', 'pre', 'ul', 'table', 'thead', 'tbody',
    'tfoot', 'tr', 'td', 'th', 'caption',
}
# Display and Markdownx previews share this allowlist. See
# docs/markdown-sanitization.md for its scope and compatibility effects.
# Exclude Markdown and raw HTML images from display and previews alike.
HTML_CLEANER = nh3.Cleaner(
    tags=BLOCK_TAGS | {'a', 'abbr', 'b', 'br', 'code', 'del', 'em', 'i',
                       's', 'span', 'strong', 'sub', 'sup'},
    attributes={'a': {'href', 'title'}, 'abbr': {'title'},
                'td': {'colspan', 'rowspan'},
                'th': {'colspan', 'rowspan', 'scope'}},
    allowed_classes={tag: set(classes.split())
                     for tag, classes in MARKDOWN_CLASSES.items()},
    url_schemes={'http', 'https', 'mailto'})


def render_markdown(value):
    """Return safe block HTML without changing stored or exported source."""
    if not value:
        return ''
    html = markdown.markdown(
        str(value), extensions=settings.MARKDOWNX_MARKDOWN_EXTENSIONS,
        extension_configs=getattr(
            settings, 'MARKDOWNX_MARKDOWN_EXTENSION_CONFIGS', {}))
    # Safety must not depend on a deployment retaining the preview extension.
    return mark_safe(HTML_CLEANER.clean(html))


class SafeHTMLExtension(Extension):
    """Sanitize after Markdown has restored raw HTML and generated links."""

    def extendMarkdown(self, md):
        md.postprocessors.register(SafeHTMLPostprocessor(md), 'safe_html', 0)


class SafeHTMLPostprocessor(Postprocessor):
    def run(self, text):
        return HTML_CLEANER.clean(text)


# The link type holds no "[": the search from an unclosed "[gcd_link_"
# stops at the next "[".
GCD_REFERENCE_RE = r'\[gcd_link_([^\]\[]+)\]\((\d+)\)'
GCD_REFERENCE_LINK_NAME_RE = (r'\[gcd_link_name_([^\]\[]+)\]\((\d+)\)'
                              r'\{([^\}]+)\}')
# The start of both link forms, with the type and the id.
# gcd_reference_keys() searches the whole text for this start only,
# never for the {text} of a named link: a start holds no second "[", so
# one start cannot hide the next one, and the text is searched in a time
# that grows with its length, not with its square.
GCD_REFERENCE_START_RE = r'\[gcd_link_(?:name_)?([^\]\[]+)\]\((\d+)\)'

# The link types that add the publication date to the issue name.
GCD_REFERENCE_WITH_DATE = {'issue_with_date': 'issue',
                           'story_with_date': 'story'}
# The rows that the link text of a record reads besides the record, by
# model name: an issue shows its series with the publisher, and
# "[unnamed variant]" for a variant; a story the name of its issue; a
# creator the year of birth; characters and groups their universe, a
# universe its multiverse; brand groups and indicia publishers their
# publisher. read_gcd_references() joins them to the records.
GCD_REFERENCE_RELATED = {
    'issue': ('series__publisher', 'variant_of'),
    'story': ('issue__series__publisher', 'issue__variant_of'),
    'series': ('publisher',),
    'creator': ('birth_date',),
    'character': ('universe',),
    'group': ('universe',),
    'universe': ('verse',),
    'feature': ('language', 'feature_type'),
    'storyarc': ('language',),
    'brandgroup': ('parent',),
    'indiciapublisher': ('parent',),
}
# Where the issue of a linked record keeps its publisher code numbers.
GCD_REFERENCE_CODE_NUMBERS = {'issue': 'code_number',
                              'story': 'issue__code_number'}


def gcd_reference_model(ref_type):
    """Return the model of a GCD link type, or None for an unknown type."""
    from apps.oi.views import DISPLAY_CLASSES
    return DISPLAY_CLASSES.get(GCD_REFERENCE_WITH_DATE.get(ref_type,
                                                           ref_type))


# The records of the GCD links that the texts of a page have read so far,
# by (model, id), with None for an id without a record. It is a dictionary
# only while keep_gcd_references() is open.
_kept_references = ContextVar('gcd_references', default=None)


@contextmanager
def keep_gcd_references():
    """Keep the records of GCD links for all the texts of one page.

    Put above a view as "@keep_gcd_references()": while the view runs, a
    record that read_gcd_references() read for one text serves every other
    text of the page. The records are dropped when the view ends, also
    with an error: a thread serves many requests, and the next request
    must read its own records.
    """
    token = _kept_references.set({})
    try:
        yield
    finally:
        _kept_references.reset(token)


def gcd_reference_keys(text):
    """Return the (model, id) of each GCD link of a text, without repeats.

    The whole text is searched for the start of each link
    (GCD_REFERENCE_START_RE). A link of an unknown type has no model and
    is left out.
    """
    keys = {}
    for match in re.finditer(GCD_REFERENCE_START_RE, text):
        model = gcd_reference_model(match.group(1))
        if model:
            keys[model, int(match.group(2))] = None
    return list(keys)


def read_gcd_references(texts):
    """Read the records of the GCD links of all these texts at once.

    Return the records of these texts by (model, id), with None for an id
    without a record. The records of each model are read in one query
    with the rows their names need (GCD_REFERENCE_RELATED), plus one for
    the publisher code numbers of issues. An empty text, or None, has no
    links.

    Inside keep_gcd_references() a record is read once for the page: a
    view names here all the texts that its page shows, and when Markdown
    then renders each text, its records are ready. A text that no view
    named is still shown right: its records are read when it is rendered,
    as outside keep_gcd_references().
    """
    from apps.gcd.models import PublisherCodeNumber
    kept = _kept_references.get()
    if kept is None:
        kept = {}
    keys = []
    for text in texts:
        if text:
            keys.extend(gcd_reference_keys(text))
    ids = defaultdict(set)
    for model, record_id in keys:
        if (model, record_id) not in kept:
            ids[model].add(record_id)
    for model, model_ids in ids.items():
        name = model._meta.model_name
        records = model._default_manager.filter(id__in=model_ids)
        # Only named rows: select_related() without names would join
        # every non-null foreign key of the model.
        if name in GCD_REFERENCE_RELATED:
            records = records.select_related(
                *GCD_REFERENCE_RELATED[name])
        if name in GCD_REFERENCE_CODE_NUMBERS:
            # Issue._publisher_code_suffix reads this list instead of
            # counting the code numbers of each issue.
            records = records.prefetch_related(Prefetch(
                GCD_REFERENCE_CODE_NUMBERS[name],
                queryset=PublisherCodeNumber.objects.filter(
                    number_type_id=1, deleted=False)
                .only('issue_id', 'number'),
                to_attr='_story_search_publisher_codes'))
        # An id without a record is kept too: it is not asked again.
        for record_id in model_ids:
            kept[model, record_id] = None
        for record in records:
            kept[model, record.id] = record
    return {key: kept[key] for key in keys}


class GCDReferencePreprocessor(Preprocessor):
    """Give the links of a text the records that they show.

    GCDReferenceInlineProcessor shows each [gcd_link_<type>](id) and
    [gcd_link_name_<type>](id){text} with the name of its record. Here,
    before Markdown splits the text, read_gcd_references() reads the
    records of all its links, and they are kept in md.gcd_references by
    (model, id): only those of this text, so a link is shown as when the
    text is alone on its page. A text thus costs the same few queries
    with one link or with many, and inside keep_gcd_references() so does
    a page with all its texts.
    """

    def run(self, lines):
        """Read the records of the links of the text; return its lines."""
        self.md.gcd_references = read_gcd_references(['\n'.join(lines)])
        return lines


# Match candidates only; Django handles URL/email validation and punctuation.
URL_RE = (r'(?<![\w@])(?:https?://|www\.)[^\s<>\[\]{}*`]+|'
          r'(?<![\w@])[\w.+%-]+@[\w.-]+')


class URLInlineProcessor(InlineProcessor):
    """Preserve Django's automatic links within Markdown text."""

    ANCESTOR_EXCLUDES = ('a', 'code', 'pre')

    def handleMatch(self, m, data):
        # Stash escaped HTML so Markdown does not reinterpret link text. The
        # shared final sanitizer still applies to these generated links.
        # Keep sentence punctuation outside urlize: some Django versions lose
        # it when trimming a closing parenthesis and punctuation together.
        # Preserve entity terminators and source offsets. Decode before urlize
        # escapes labels, so &amp; does not become visible literal entity text.
        candidate = m.group(0).rstrip('.,:!?')
        html = urlize(unescape(candidate), autoescape=True)
        return (self.md.htmlStash.store(html), m.start(0),
                m.start(0) + len(candidate))


class URLExtension(Extension):
    """Add support for auto-converting URLs to links."""
    def extendMarkdown(self, md):
        # Let Markdown protect raw HTML attributes before matching bare URLs.
        # Otherwise removing an image can leave pieces of its src attribute.
        md.inlinePatterns.register(
            URLInlineProcessor(URL_RE, md),
            'autolink_urls', 85)


class GCDReferenceInlineProcessor(InlineProcessor):
    """Process [gcd_link_object](id) references and convert to links.

    The records come from md.gcd_references, which
    GCDReferencePreprocessor fills for the whole text.
    """

    def handleMatch(self, m, data):
        from apps.gcd.models import Issue, Story
        from apps.oi.views import DISPLAY_CLASSES
        # Check if the regex match has two or three groups
        if len(m.groups()) == 3:
            ref_type = m.group(1)   # The object type
            ref_id = m.group(2)     # The ID
            link_name = m.group(3)  # Custom link text
        else:
            ref_type = m.group(1)   # The object type
            ref_id = m.group(2)     # The ID
            link_name = None

        el = Element('a')

        if ref_type in ['issue', 'issue_with_date']:
            issue = self.md.gcd_references.get((Issue, int(ref_id)))
            if issue is None:
                # If the issue is not found, return the text
                if ref_type == 'issue_with_date':
                    ref_type = 'issue'
                el.text = f"No corresponding GCD object found: {ref_type}" \
                          f" with id {ref_id}"
                return el, m.start(0), m.end(0)
            url = issue.get_absolute_url()
            if link_name:
                el.text = link_name
            else:
                el.text = str(issue.full_name())
            if ref_type == 'issue_with_date' and issue.publication_date:
                # append the publication date to the text
                el.text += f" ({issue.publication_date})"
        elif ref_type in ['story', 'story_with_date']:
            story = self.md.gcd_references.get((Story, int(ref_id)))
            if story is None:
                # If the story is not found, return the text
                if ref_type == 'story_with_date':
                    ref_type = 'story'
                el.text = f"No corresponding GCD object found: {ref_type}" \
                          f" with id {ref_id}"
                return el, m.start(0), m.end(0)
            url = story.get_absolute_url()
            if link_name:
                el.text = link_name
            else:
                el.text = str(story.issue.full_name())
            if ref_type == 'story_with_date' and story.issue.publication_date:
                # append the publication date to the text
                el.text += f" ({story.issue.publication_date})"
        elif ref_type in DISPLAY_CLASSES:
            object = self.md.gcd_references.get(
                (DISPLAY_CLASSES[ref_type], int(ref_id)))
            if object is None:
                # If the object is not found, return the text
                el.text = f"No corresponding GCD object found: {ref_type}" \
                          f" with id {ref_id}"
                return el, m.start(0), m.end(0)
            url = object.get_absolute_url()
            if link_name:
                el.text = link_name
            else:
                try:
                    el.text = str(object.object_markdown_name())
                except AttributeError:
                    url = ''
                    el.text = f'Type {ref_type.capitalize()} not supported.'
        else:
            # Return original text if ref_type is not recognized
            url = "#"  # Set a placeholder URL for unrecognized types
            el.text = f"Not a recognized GCD object: {ref_type}"

        el.set('href', url)
        return el, m.start(0), m.end(0)


class GCDFieldExtension(Extension):
    """Add support for [gcd_link_object](id) references."""

    def extendMarkdown(self, md):
        md.preprocessors.register(
            GCDReferencePreprocessor(md), 'gcd_references', 25)
        md.inlinePatterns.register(
            GCDReferenceInlineProcessor(GCD_REFERENCE_RE, md),
            'object_and_id', 175)


class GCDFieldLinkNameExtension(Extension):
    """Add support for [gcd_link_name_object](id){link_name} references."""

    def extendMarkdown(self, md):
        md.preprocessors.register(
            GCDReferencePreprocessor(md), 'gcd_references', 25)
        md.inlinePatterns.register(
            GCDReferenceInlineProcessor(GCD_REFERENCE_LINK_NAME_RE, md),
            'object_and_name_and_id', 175)


class TailwindExtension(Extension):
    """Add tailwind classes to certain tags"""

    def extendMarkdown(self, md):
        md.treeprocessors.register(
            TailwindTreeProcessor(md), "tailwind", 20)


class TailwindTreeProcessor(Treeprocessor):
    """Walk the root node and modify any discovered tag"""

    classes = MARKDOWN_CLASSES

    def run(self, root):
        # Keep track of which tags we've already seen
        seen_tags = set()

        for node in root.iter():
            # Only apply classes if this is not the first appearance of the tag
            tag_classes = self.classes.get(node.tag)
            if tag_classes:
                # Skip the first occurrence of this tag type
                if node.tag == 'p' and node.tag not in seen_tags:
                    seen_tags.add(node.tag)
                    continue

                # Apply classes to subsequent occurrences
                node.attrib["class"] = tag_classes
