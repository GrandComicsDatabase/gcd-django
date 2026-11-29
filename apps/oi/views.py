# -*- coding: utf-8 -*-


import re
from uuid import UUID, uuid4
import sys
import glob
from copy import copy
import PIL.Image as pyImage
from urllib.parse import unquote

from django.forms import (CheckboxInput, FileField, HiddenInput,
                          ModelChoiceField, MultipleHiddenInput)
import django.urls as urlresolvers
from django.conf import settings
from django.urls import reverse, NoReverseMatch
from django.http import HttpResponseBadRequest, HttpResponseRedirect, QueryDict
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import get_object_or_404, render, redirect
from django.db import transaction, IntegrityError
from django.db.models import Min, Max, Count, F, Q
from django.db.models.fields import Field
from django.utils.html import (mark_safe, conditional_escape as esc,
                               format_html, format_html_join)
from django.utils.translation import gettext as _, gettext_lazy

from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.contenttypes.models import ContentType

from django_filters import ChoiceFilter, FilterSet, MultipleChoiceFilter

from apps.stddata.models import Country

from apps.indexer.models import Indexer
from apps.indexer.views import ViewTerminationError, render_error

from apps.gcd.models import (
    Brand, BrandGroup, BrandUse, Cover, Image, IndiciaPublisher, Issue,
    Publisher, Reprint, IssueCredit,
    Series, SeriesBond, Award, ReceivedAward, Creator,
    CreatorMembership, CreatorArtInfluence, CreatorDegree, CreatorNonComicWork,
    CreatorRelation, CreatorSchool, CreatorNameDetail,
    Story, StoryType, StoryArc, StoryArcRelation, STORY_TYPES, BiblioEntry,
    CharacterOrderType,
    Feature, FeatureLogo, FeatureRelation,
    Printer, IndiciaPrinter,
    CreatorSignature, Character, CharacterRelation, Group,
    GroupRelation, GroupMembership, Universe, CREDIT_TYPES, VCS_Codes)
from apps.gcd.views import paginate_response
# need this for preview-call
from apps.gcd.views.details import (  # noqa: F401
    show_publisher, show_indicia_publisher,
    show_brand_group, show_brand, show_series, show_issue, show_creator,
    show_creator_membership, show_received_award, show_creator_art_influence,
    show_creator_non_comic_work, show_creator_school, show_creator_degree,
    show_award, show_printer, show_indicia_printer, show_character,
    show_universe)

from apps.gcd.views.covers import get_image_tag, get_image_tags_per_issue, \
                                  get_box_scan_url, get_box_tag, box_alt_text
from apps.gcd.views.search import do_advanced_search, used_search
from apps.gcd.models.cover import ZOOM_LARGE, ZOOM_MEDIUM, ZOOM_SMALL, \
                                  box_covers, BOX_SIZE_SMALL
from apps.gcd.models.reprint import INTERNAL_REPRINT_ERROR, \
                                    validate_reprint_issue_ids
from apps.oi.templatetags.editing import show_revision_short
from apps.select.views import store_select_data, get_cached_stories, \
                              get_cached_covers, get_ordered_cached_ids

from apps.oi.models import (
    Changeset, BrandGroupRevision, BrandRevision, BrandUseRevision,
    CoverRevision, ImageRevision, IndiciaPublisherRevision, IssueRevision,
    PublisherRevision, ReprintRevision, SeriesBondRevision, SeriesRevision,
    StoryRevision, BiblioEntryRevision, CharacterOrderRevision,
    CoverCharacterBoxRevision, OngoingReservation, RevisionLock,
    change_moves, cover_shows_sequence_after,
    _get_revision_lock, _free_revision_lock, CTYPES,
    get_issue_field_list, set_series_first_last,
    AwardRevision, ReceivedAwardRevision, IssueCreditRevision,
    StoryCreditRevision, StoryCharacterRevision, StoryGroupRevision,
    StoryArcRevision, StoryArcRelationRevision, CreatorRevision,
    CreatorMembershipRevision,
    CreatorArtInfluenceRevision, CreatorNonComicWorkRevision,
    CreatorSchoolRevision, CreatorDegreeRevision, CreatorRelationRevision,
    FeatureRevision, FeatureLogoRevision, UniverseRevision,
    CharacterRevision, CharacterRelationRevision, GroupRevision,
    GroupRelationRevision, GroupMembershipRevision,
    PreviewBrand, PreviewIssue, PreviewStory, PreviewCharacter,
    PreviewReceivedAward, PreviewCreator, PreviewCreatorArtInfluence,
    PreviewCreatorDegree, PreviewCreatorMembership, PreviewCreatorNonComicWork,
    PreviewCreatorSchool, _get_creator_sourced_fields, on_sale_date_as_string,
    FeatureRelationRevision, process_data_source, PrinterRevision,
    IndiciaPrinterRevision, CreatorSignatureRevision, ChangesetComment,
    validated_isbn)

from apps.oi.forms import (get_brand_group_revision_form,  # noqa: F401
                           get_brand_revision_form,
                           get_brand_use_revision_form,
                           get_bulk_issue_revision_form,
                           get_award_revision_form,
                           get_received_award_revision_form,
                           get_creator_revision_form,
                           get_indicia_publisher_revision_form,
                           get_publisher_revision_form,
                           get_revision_form,
                           get_series_revision_form,
                           IssueRevisionFormSet,
                           ExternalLinkRevisionFormSet,
                           PublisherCodeNumberFormSet,
                           get_story_revision_form,
                           StoryRevisionFormSet,
                           StoryCharacterRevisionFormSet,
                           StoryGroupRevisionFormSet,
                           get_story_arc_relation_revision_form,
                           get_feature_logo_revision_form,
                           get_feature_relation_revision_form,
                           get_date_revision_form,
                           get_issue_revision_form_set_extra,
                           OngoingReservationForm,
                           CreatorRevisionFormSet,
                           CreatorArtInfluenceRevisionForm,
                           CreatorMembershipRevisionForm,
                           GroupMembershipRevisionForm,
                           CharacterRevisionFormSet,
                           GroupRevisionFormSet,
                           FeatureRevisionFormSet,
                           ReceivedAwardRevisionForm,
                           CreatorNonComicWorkRevisionForm,
                           CreatorRelationRevisionForm,
                           CreatorSchoolRevisionForm,
                           CreatorDegreeRevisionForm,
                           CreatorSignatureRevisionForm,
                           DateRevisionForm)
from apps.oi.forms.story import non_comics_sequence_types
from apps.oi.forms.support import CREATOR_HELP_LINKS
from apps.oi.forms.cover_character_box import (
    CoverCharacterBoxFormSet, BOX_DRAWN_FIELDS)

from apps.oi.covers import get_preview_image_tag, \
                           get_preview_generic_image_tag, \
                           get_preview_image_tags_per_page, UPLOAD_WIDTH
from apps.oi import states
from apps.oi.templatetags.editing import is_locked

REVISION_CLASSES = {
    'publisher': PublisherRevision,
    'indicia_publisher': IndiciaPublisherRevision,
    'brand_group': BrandGroupRevision,
    'brand': BrandRevision,
    'brand_emblem': BrandRevision,
    'brand_use': BrandUseRevision,
    'printer': PrinterRevision,
    'indicia_printer': IndiciaPrinterRevision,
    'series': SeriesRevision,
    'series_bond': SeriesBondRevision,
    'issue': IssueRevision,
    'story': StoryRevision,
    'biblio_entry': BiblioEntryRevision,
    'character_order': CharacterOrderRevision,
    'story_arc': StoryArcRevision,
    'story_arc_relation': StoryArcRelationRevision,
    'feature': FeatureRevision,
    'feature_logo': FeatureLogoRevision,
    'feature_relation': FeatureRelationRevision,
    'universe': UniverseRevision,
    'character': CharacterRevision,
    'character_relation': CharacterRelationRevision,
    'group': GroupRevision,
    'group_relation': GroupRelationRevision,
    'group_membership': GroupMembershipRevision,
    'cover': CoverRevision,
    'reprint': ReprintRevision,
    'image': ImageRevision,
    'award': AwardRevision,
    'received_award': ReceivedAwardRevision,
    'creator': CreatorRevision,
    'creator_signature': CreatorSignatureRevision,
    'creator_art_influence': CreatorArtInfluenceRevision,
    'creator_degree': CreatorDegreeRevision,
    'creator_membership': CreatorMembershipRevision,
    'creator_non_comic_work': CreatorNonComicWorkRevision,
    'creator_relation': CreatorRelationRevision,
    'creator_school': CreatorSchoolRevision,
}

# naming convention: xxx_yyy_zzz <-> XxxYyyZzz
DISPLAY_CLASSES = {
    'publisher': Publisher,
    'indicia_publisher': IndiciaPublisher,
    'brand_group': BrandGroup,
    'brand': Brand,
    'brand_emblem': Brand,
    'brand_use': BrandUse,
    'printer': Printer,
    'indicia_printer': IndiciaPrinter,
    'series': Series,
    'series_bond': SeriesBond,
    'issue': Issue,
    'story': Story,
    'biblio_entry': BiblioEntry,
    'story_arc': StoryArc,
    'story_arc_relation': StoryArcRelation,
    'feature': Feature,
    'feature_logo': FeatureLogo,
    'feature_relation': FeatureRelation,
    'universe': Universe,
    'character': Character,
    'character_relation': CharacterRelation,
    'group': Group,
    'group_relation': GroupRelation,
    'group_membership': GroupMembership,
    'cover': Cover,
    'reprint': Reprint,
    'image': Image,
    'award': Award,
    'received_award': ReceivedAward,
    'creator': Creator,
    'creator_signature': CreatorSignature,
    'creator_art_influence': CreatorArtInfluence,
    'creator_degree': CreatorDegree,
    'creator_membership': CreatorMembership,
    'creator_non_comic_work': CreatorNonComicWork,
    'creator_relation': CreatorRelation,
    'creator_school': CreatorSchool,
}

REACHED_CHANGE_LIMIT = 'You have reached your limit of open changes.  You ' \
  'must submit or discard some changes from your edit queue before you ' \
  'can edit any more.  If you are a new user this number is very low ' \
  'but will be increased as your first changes are approved. ' \
  'If you are an experienced indexer and frequently hit ' \
  'your reservation limit please contact us.'

SUBMIT_CHANGES_FOR_APPROVAL = gettext_lazy('Submit Changes For Approval')
APPROVE = gettext_lazy('Approve')
SEND_BACK_TO_INDEXER = gettext_lazy('Send Back To Indexer')

WORKFLOW_ACTION_LABELS = {
    'submit': SUBMIT_CHANGES_FOR_APPROVAL,
    'approve': APPROVE,
    'disapprove': SEND_BACK_TO_INDEXER,
}
INTERNAL_REPRINT_SELECT_TITLE = \
  'Cannot select because reprint links must connect different issues.'
INTERNAL_REPRINT_SELECT_HELP = \
  'Current issue; cannot select for a reprint link.'

##############################################################################
# Helper functions
##############################################################################


def _value_for_post(value):
    if hasattr(value, 'pk'):
        return value.pk
    return value


def _add_form_data(data, form):
    """Serialize an unbound form's current values as browser-like POST data."""
    for name, field in form.fields.items():
        if isinstance(field, FileField):
            # Omitting a file input preserves the file already on the instance.
            continue

        key = form.add_prefix(name)
        value = form[name].value()

        # A select without an empty choice submits its first option even when
        # the unbound BoundField has no explicit initial value.
        if value is None and isinstance(field, ModelChoiceField) and \
           not getattr(field.widget, 'allow_multiple_selected', False) and \
           field.empty_label is None:
            first_choice = field.queryset.first()
            if first_choice is not None:
                value = first_choice.pk

        if getattr(field.widget, 'allow_multiple_selected', False) or \
           isinstance(value, (list, tuple)) or hasattr(value, 'all'):
            # An empty multi-select is omitted from browser POST data; posting
            # one empty value makes Django reject it as an invalid choice.
            if value is None or value == '':
                values = []
            elif hasattr(value, 'all'):
                values = value.all()
            elif isinstance(value, (list, tuple)):
                values = value
            else:
                values = [value]
            data.setlist(key, [str(_value_for_post(item))
                               for item in values])
        elif isinstance(field.widget, CheckboxInput):
            if value:
                data[key] = 'on'
        else:
            value = _value_for_post(value)
            data[key] = '' if value is None else str(value)


def _add_formset_data(data, formset):
    prefix = formset.prefix
    data['%s-TOTAL_FORMS' % prefix] = str(formset.total_form_count())
    data['%s-INITIAL_FORMS' % prefix] = str(formset.initial_form_count())
    data['%s-MIN_NUM_FORMS' % prefix] = str(formset.min_num)
    data['%s-MAX_NUM_FORMS' % prefix] = str(formset.max_num)
    for form in formset.forms:
        _add_form_data(data, form)


def _validation_messages(form, extra_forms):
    messages = []
    for errors in form.errors.values():
        messages.extend(str(error) for error in errors)
    for formset in extra_forms.values():
        if formset is None:
            continue
        for errors in formset.errors:
            for field_errors in errors.values():
                messages.extend(str(error) for error in field_errors)
        messages.extend(str(error) for error in formset.non_form_errors())
    return list(dict.fromkeys(messages))


def validate_revision_for_transition(revision, request):
    """Run the editing form and formset validators against saved values."""
    # extra_forms() reads request.POST, so use request copies rather than
    # replacing the data submitted to the workflow action itself.
    unbound_request = copy(request)
    unbound_request.POST = QueryDict()

    form_class = get_revision_form(revision, user=request.user)
    unbound_form = form_class(instance=revision)
    unbound_extra_forms = revision.extra_forms(unbound_request)

    data = QueryDict('', mutable=True)
    _add_form_data(data, unbound_form)
    for formset in unbound_extra_forms.values():
        if formset is not None:
            _add_formset_data(data, formset)

    bound_request = copy(request)
    bound_request.POST = data
    form = form_class(data, instance=revision)
    extra_forms = revision.extra_forms(bound_request)

    # Evaluate every formset even if the main form fails so the indexer sees
    # all persisted-data errors in one pass.
    valid = form.is_valid()
    for formset in extra_forms.values():
        if formset is not None:
            if not formset.is_valid():
                valid = False

    if valid:
        return []
    return _validation_messages(form, extra_forms)


def validate_changeset_revisions(changeset, request):
    """Return invalid changed issue/story revisions and their errors."""
    invalid = []
    revisions = list(changeset.issuerevisions.filter(deleted=False))
    revisions.extend(changeset.storyrevisions.filter(deleted=False))
    page_count_sum = 0
    page_count_uncertain = False
    page_count_changed = False
    for revision in revisions:
        if type(revision) is StoryRevision and revision.page_count is not None:
            page_count_sum += revision.page_count
            if revision.page_count_uncertain:
                page_count_uncertain = True
        # A changeset can contain cloned sequences that the indexer did not
        # edit. Recompute comparison state so legacy data in those untouched
        # sequences does not become part of the indexer's required work.
        revision.compare_changes()
        if not revision.is_changed:
            continue
        elif type(revision) in [StoryRevision, IssueRevision]:
            if revision.changed['page_count'] or revision.changed['page_count_uncertain']:
                page_count_changed = True
        messages = validate_revision_for_transition(revision, request)
        if messages:
            invalid.append((revision, messages))
    if changeset.change_type == CTYPES['issue'] and page_count_sum > 0:
        issue = changeset.issuerevisions.first()
        if issue.page_count is not None and page_count_changed and \
           not issue.page_count_uncertain and \
           page_count_sum > issue.page_count and not page_count_uncertain:
            invalid.append((issue,
                            ['Sum of the page count of all sequences is %d, '
                             'which exceeds the issue page count of %d. In '
                             'doubt, flag page count uncertain for the '
                             'issue or at least one of the sequences.'
                             % (page_count_sum, issue.page_count)]))
    return invalid


def _cant_get(request):
    return render_error(
      request,
      'This page may only be accessed through the proper form.',
      redirect=False)


def oi_render(request, template_name, context={}):
    context['EDITING'] = True
    context['workflow_action_labels'] = WORKFLOW_ACTION_LABELS
    return render(request, template_name, context)

##############################################################################
# Generic view functions
##############################################################################


@permission_required('indexer.can_reserve')
def delete(request, id, model_name):
    display_obj = get_object_or_404(DISPLAY_CLASSES[model_name], id=id)
    if request.method == 'GET':

        # These can only be reached if people try to paste in URLs directly,
        # but as we know, some people do that sort of thing.
        if getattr(display_obj, 'deleted', False):
            return render_error(
              request,
              'Cannot delete "%s" as it is already deleted.' % display_obj,
              redirect=False)
        if not display_obj.deletable():
            return render_error(
              request,
              '"%s" cannot be deleted.' % display_obj, redirect=False)

        return oi_render(
          request,
          'oi/edit/deletion_comment.html',
          {
            'model_name': model_name,
            'id': id,
            'object': display_obj,
            'no_comment': False
          })

    if 'cancel' in request.POST:
        if model_name == 'cover':
            return HttpResponseRedirect(urlresolvers.reverse('edit_covers',
                                        kwargs={'issue_id':
                                                display_obj.issue.id}))
        if model_name == 'series_bond':
            return HttpResponseRedirect(urlresolvers.reverse('show_series',
                                        kwargs={'series_id':
                                                display_obj.origin_id}))
        return HttpResponseRedirect(
          urlresolvers.reverse('show_%s' % model_name,
                               kwargs={'%s_id' % model_name: id}))

    if not request.POST.__contains__('comments') or \
       request.POST['comments'].strip() == '':
        return oi_render(
          request,
          'oi/edit/deletion_comment.html',
          {
            'model_name': model_name,
            'id': id,
            'object': display_obj,
            'no_comment': True
          })

    return reserve(request, id, model_name, delete=True)


@permission_required('indexer.can_reserve')
def reserve(request, id, model_name, delete=False,
            callback=None, callback_args=None):
    if request.method != 'POST':
        return _cant_get(request)
    display_obj = get_object_or_404(DISPLAY_CLASSES[model_name], id=id)

    if getattr(display_obj, 'deleted', False):
        if model_name == 'cover':
            return HttpResponseRedirect(
              urlresolvers.reverse('show_issue',
                                   kwargs={'issue_id': display_obj.issue.id}))
        return HttpResponseRedirect(
          urlresolvers.reverse('change_history',
                               kwargs={'model_name': model_name, 'id': id}))

    try:  # if something goes wrong we unreserve
        if delete:
            # TODO, this likely should not be needed anymore with the new
            # transaction handling ?
            # In case someone else deleted while page was open or if it is not
            # deletable because of other actions in the interim (adding to an
            # issue for brand/ind_pub, modifying covers for issue, etc.)
            if not display_obj.deletable():
                # Technically nothing to roll back, but keep this here in case
                # someone adds more code later.
                return render_error(
                  request, 'This object fails the requirements for deletion.')

            changeset = _do_reserve(request.user, display_obj, model_name,
                                    delete=True)
        else:
            changeset = _do_reserve(request.user, display_obj, model_name)

        if changeset is False:
            return render_error(request, REACHED_CHANGE_LIMIT)
        if changeset is None:
            return render_error(
              request,
              'Cannot edit "%s" as it is reserved, or data objects required'
              ' for its editing are reserved.' % display_obj)

        if delete:
            changeset.submit(notes=request.POST['comments'], delete=True)
            if model_name in ['image', 'series_bond']:
                return HttpResponseRedirect(urlresolvers.reverse('editing'))
            if model_name == 'cover':
                return HttpResponseRedirect(urlresolvers.reverse(
                  'edit_covers',
                  kwargs={'issue_id': display_obj.issue.id}))
            if model_name == 'brand_use':
                return HttpResponseRedirect(urlresolvers.reverse(
                     'show_brand',
                     kwargs={str('brand_id'): display_obj.emblem.id}))
            return HttpResponseRedirect(urlresolvers.reverse(
                     'show_%s' % model_name,
                     kwargs={str('%s_id' % model_name): id}))
        else:
            if callback:
                if not callback(changeset, display_obj, **callback_args):
                    _free_revision_lock(display_obj)
                    changeset.delete()
                    return render_error(
                      request, 'Not all objects could be reserved.')
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit', kwargs={'id': changeset.id}))

    except ValueError:
        # _free_revision_lock(display_obj)
        raise


def _lock_current(display_obj, changeset=None):
    """
    Take the lock of display_obj and read the object again, as an approval
    frees the lock before it writes the object and commits.  Return the
    lock, or None if another change holds it, or if the object was
    deleted or removed by then, in which case no lock is kept.
    """
    revision_lock = _get_revision_lock(display_obj, changeset)
    if revision_lock is None:
        return None
    try:
        display_obj.refresh_from_db()
        gone = getattr(display_obj, 'deleted', False)
    except ObjectDoesNotExist:
        gone = True
    if gone:
        revision_lock.delete()
        return None
    return revision_lock


def _do_reserve(indexer, display_obj, model_name, delete=False,
                changeset=None):
    """
    The creation of the revision and if needed changeset happens here.
    Returns either the changeset, False (when indexer cannot reserve more)
    or None (when something goes wrong). The revision_lock is deleted for
    both False and None as return values.
    The revision starts from the object as it is once its lock is taken;
    an object deleted or removed by then gives None.
    """
    if model_name != 'cover' and (delete is False or indexer.indexer.is_new)\
       and indexer.indexer.can_reserve_another() is False:
        return False

    revision_lock = _lock_current(display_obj)
    if not revision_lock:
        return None

    if delete:
        # Deletions are submitted immediately which will set the correct state.
        new_state = states.UNRESERVED
    else:
        comment = ''
        new_state = states.OPEN

    if not changeset:
        changeset_created = True
        changeset = Changeset(indexer=indexer, state=new_state,
                              change_type=CTYPES[model_name])
        changeset.save()

        if not delete:
            # Deletions are immediately submitted, which will add the
            # appropriate initial comment- no need to add two.
            changeset.comments.create(commenter=indexer,
                                      text=comment,
                                      old_state=states.UNRESERVED,
                                      new_state=changeset.state)
    else:
        changeset_created = False

    revision_lock.changeset = changeset
    revision_lock.save()

    # TODO clone_revision is deprecated
    if hasattr(REVISION_CLASSES[model_name].objects, 'clone_revision'):
        revision = REVISION_CLASSES[model_name].objects.clone_revision(
          display_obj, changeset=changeset)
    else:
        revision = REVISION_CLASSES[model_name].clone(display_obj,
                                                      changeset=changeset)

    if delete:
        revision.deleted = True
        revision.save()

    try:
        with transaction.atomic():
            revision._create_dependent_revisions(delete=delete)
    except IntegrityError:
        _free_revision_lock(revision.source)
        if changeset_created:
            changeset.delete()
        return None

    return changeset


@permission_required('indexer.can_reserve')
def edit_two_issues(request, issue_id):
    issue = get_object_or_404(Issue, id=issue_id, deleted=False)
    if is_locked(issue):
        return render_error(request, 'Issue %s is reserved.' % issue,
                            redirect=False)
    data = {'issue_id': issue_id,
            'issue': True,
            'heading': 'Select issue to edit with %s' % esc(issue.full_name()),
            'target': 'an issue',
            'return': 'confirm_two_edits',
            'cancel': urlresolvers.reverse('show_issue',
                                           kwargs={'issue_id': issue_id})}
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse(
      'select_object', kwargs={'select_key': select_key}))


@permission_required('indexer.can_reserve')
def confirm_two_edits(request, data, object_type, issue_two_id):
    if object_type != 'issue':
        raise ValueError
    issue_one = get_object_or_404(Issue, id=data['issue_id'], deleted=False)
    if is_locked(issue_one):
        return render_error(request, 'Issue %s is reserved.' % issue_one,
                            redirect=False)

    issue_two = get_object_or_404(Issue, id=issue_two_id, deleted=False)
    if is_locked(issue_two):
        return render_error(request, 'Issue %s is reserved.' % issue_two,
                            redirect=False)
    return oi_render(
      request, 'oi/edit/confirm_two_edits.html',
      {'issue_one': issue_one, 'issue_two': issue_two})


@permission_required('indexer.can_reserve')
# in case of variants: issue_one = variant, issue_two = base
def reserve_two_issues(request, issue_one_id, issue_two_id):
    if request.method != 'POST':
        return _cant_get(request)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'show_issue', kwargs={'issue_id': issue_one_id}))
    issue_one = get_object_or_404(Issue, id=issue_one_id, deleted=False)

    kwargs = {'issue_one': issue_one}
    return reserve(request, issue_two_id, 'issue',
                   callback=reserve_other_issue,
                   callback_args=kwargs)


def reserve_other_issue(changeset, revision, issue_one):
    if not _do_reserve(changeset.indexer, issue_one, 'issue',
                       changeset=changeset):
        return False
    changeset.change_type = CTYPES['two_issues']
    changeset.save()
    return True


@permission_required('indexer.can_reserve')
def edit_revision(request, id, model_name):
    revision = get_object_or_404(REVISION_CLASSES[model_name], id=id)
    form_class = get_revision_form(revision, user=request.user)
    form = form_class(instance=revision)
    extra_forms = revision.extra_forms(request)
    return _display_edit_form(request, revision.changeset, form, revision,
                              extra_forms)


@permission_required('indexer.can_reserve')
def edit(request, id):
    changeset = get_object_or_404(Changeset, id=id)

    if changeset.inline():
        revision = changeset.inline_revision()
        form_class = get_revision_form(revision, user=request.user)
        form = form_class(instance=revision)
        extra_forms = revision.extra_forms(request)
    else:
        form = None
        revision = None
        extra_forms = None
    # Note that for non-inline changesets, no form is expected so
    # it may be None.
    return _display_edit_form(request, changeset, form, revision, extra_forms)


def _display_edit_form(request, changeset, form, revision=None,
                       extra_forms=None):
    if revision is None or changeset.inline():
        template = 'oi/edit/changeset.html'
        if revision is None:
            revision = changeset.inline_revision()
    else:
        template = 'oi/edit/revision.html'

    context_vars = {
        'changeset': changeset,
        'revision': revision,
        'form': form,
        'states': states,
        'settings': settings,
        'CTYPES': CTYPES
    }
    if extra_forms:
        context_vars.update(extra_forms)
    response = oi_render(request, template, context_vars)
    response['Cache-Control'] = "no-cache, no-store," \
                                " max-age=0, must-revalidate"
    return response


def _invalid_revision_response(request, invalid_revisions, instruction):
    """Render links to revisions that must be corrected before an action."""
    error_items = []
    for revision, messages in invalid_revisions:
        error_items.append((
          urlresolvers.reverse(
            'edit_revision',
            kwargs={'model_name': revision.source_name,
                    'id': revision.id}),
          str(revision),
          '; '.join(messages)))
    errors = format_html_join(
      '', '<li><a href="{}">{}</a>: {}</li>', error_items)
    return oi_render(
      request, 'indexer/error.html',
      {'error_text': format_html(
        '{} {}<ul>{}</ul>',
        _('This change still contains invalid issue or sequence data.'),
        instruction, errors)})


def _has_changed_revision(changeset):
    """
    Whether a revision changes data, also if the change gives no IMPs,
    e.g. a new order of the sequences.
    """
    for revision in changeset.revisions:
        revision.compare_changes()
        if revision.is_changed:
            return True
    return False


@permission_required('indexer.can_reserve')
def submit(request, id):
    """
    Submit a change and go to the reservations queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(),
                                  id=id)
    if (request.user != changeset.indexer):
        return oi_render(
          request, 'indexer/error.html',
          {'error_text': 'A change may only be submitted by its author.'})

    # Revalidate saved values because migrations and other non-form code paths
    # can modify a revision after its edit form was last submitted.
    invalid_revisions = validate_changeset_revisions(changeset, request)
    if invalid_revisions:
        instruction = format_html(
          _('Correct and save the revisions, then select '
            '<strong>{submit}</strong>. Affected revisions:'),
          submit=SUBMIT_CHANGES_FOR_APPROVAL)
        return _invalid_revision_response(
          request, invalid_revisions, instruction)

    comment_text = request.POST['comments'].strip()
    if comment_text == '' and changeset.approver is None and \
       changeset.comments.count() == 1:
        changeset.calculate_imps()
        if changeset.imps == 0 and not \
           changeset.characterorderrevisions.exists() and not \
           _has_changed_revision(changeset):
            edit_url = urlresolvers.reverse('edit', kwargs={'id':
                                                            changeset.id})
            return oi_render(
              request, 'indexer/error.html',
              {'error_text': mark_safe('A submission needs to consists of at '
                                       'least one change to the data or have '
                                       'a comment. <a href="%s">Go back.</a>'
                                       % request.META.get('HTTP_REFERER',
                                                          edit_url))
               })

    changeset.submit(notes=comment_text)
    if changeset.approver is not None:
        if comment_text:
            comment = 'The submission includes the comment:\n"%s"' % \
                      comment_text
        else:
            comment = ''
        compare_url = settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
          'compare', kwargs={'id': changeset.id})
        if (hasattr(changeset.approver, 'indexer') and
                changeset.approver.indexer.collapse_compare_view):
            # The compare route currently has no query parameters. If any are
            # added later, merge this parameter instead of appending another ?.
            compare_url += '?collapse=1'
        email_body = """
Hello from the %s!


  You have a change for "%s" by %s to review. %s

Please go to %s to compare the changes.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                     str(changeset),
                     str(changeset.indexer.indexer),
                     comment,
                     compare_url,
                     settings.SITE_NAME,
                     settings.SITE_URL)

        changeset.approver.email_user('GCD change to review', email_body,
                                      settings.EMAIL_INDEXING)

    if comment_text:
        send_comment_observer(request, changeset, comment_text)

    # If there are only CharacterOrderRevisions, and no actual changes,
    # we can skip the reviewing and commit.
    if changeset.imps == 0 and changeset.characterorderrevisions.exists():
        is_changed = False
        for c in changeset.revisions:
            c.compare_changes()
            if c.is_changed and type(c) is not CharacterOrderRevision:
                is_changed = True
                break
        if not is_changed:
            changeset.approver = User.objects.get(username='anon')
            changeset.state = states.REVIEWING
            changeset.approve('Auto-approved since there are only character '
                              'order changes.')

    return HttpResponseRedirect(urlresolvers.reverse('editing'))


def show_error_with_return(request, text, changeset):
    return render_error(
      request, '%s <a href="%s">Return to changeset.</a>'
      % (esc(text), urlresolvers.reverse('edit',
                                         kwargs={'id': changeset.id})),
      is_safe=True)


def _save_data_source_revision(form, revision, field):
    data_source_revision = revision.changeset\
        .datasourcerevisions.filter(field=field)
    if data_source_revision:
        # TODO support more than one revision
        data_source_revision = data_source_revision[0]
    process_data_source(form, field, revision.changeset,
                        revision=data_source_revision,
                        sourced_revision=revision)


def _extra_forms_valid(request, extra_forms):
    is_valid = True
    for form in extra_forms:
        if extra_forms[form]:  # some forms are sometimes None
            is_valid = is_valid and extra_forms[form].is_valid()
    return is_valid


def _save(request, form, revision, changeset=None, model_name=None):
    extra_forms = revision.extra_forms(request)
    if form.is_valid() and _extra_forms_valid(request, extra_forms):
        revision = form.save(commit=False)
        changeset = revision.changeset
        if 'comments' in form.cleaned_data and 'submit' not in request.POST:
            comments = form.cleaned_data['comments']
            if comments is not None and comments != '':
                revision.comments.create(commenter=request.user,
                                         changeset=changeset,
                                         text=comments,
                                         old_state=changeset.state,
                                         new_state=changeset.state)

        revision.save()
        revision.process_extra_forms(extra_forms)
        if revision.changeset.change_type == CTYPES['series'] and \
           'move_to_publisher_with_id' in form.cleaned_data and \
           request.user.has_perm('indexer.can_approve') and \
           form.cleaned_data['move_to_publisher_with_id']:
            try:
                publisher_id = form.cleaned_data['move_to_publisher_with_id']
                publisher = Publisher.objects.get(id=publisher_id,
                                                  deleted=False)
            except Publisher.DoesNotExist:
                return show_error_with_return(
                  request,
                  'No publisher with id %d.' % publisher_id, changeset)
            if publisher.pending_deletion():
                return show_error_with_return(
                  request, 'Publisher %s is '
                  'pending deletion' % str(publisher), changeset)
            if revision.changeset.issuerevisions.count() == 0:
                revision.series.active_issues()
                if RevisionLock.objects.filter(
                  object_id__in=revision.series.active_issues()
                                               .values_list('id', flat=True),
                  content_type=ContentType.objects.get(model='Issue')
                ).exists():
                    return show_error_with_return(
                      request,
                      ('Some issues for series %s are reserved. '
                       'No move possible.') % revision.series,
                      changeset)
            return HttpResponseRedirect(urlresolvers.reverse(
              'move_series', kwargs={'series_revision_id': revision.id,
                                     'publisher_id': publisher_id}))

        if hasattr(form, 'save_m2m'):
            # TODO handle sources in standard workflow
            # I don't quite understand what is going on here, but for image
            # and cover revision form.save_m2m() fails with a comment.
            # But we don't need form.save_m2m() for these anyway. I suspect
            # problems since relation to ChangesetComment is called 'comments'
            # and the text 'field' is called that as well.
            if not (len(form.cleaned_data) == 1 and
               'comments' in form.cleaned_data):
                if revision.changeset.change_type in [
                                        CTYPES['received_award'],
                                        CTYPES['creator_art_influence'],
                                        CTYPES['creator_degree'],
                                        CTYPES['creator_membership'],
                                        CTYPES['creator_non_comic_work'],
                                        CTYPES['creator_relation'],
                                        CTYPES['creator_school'],
                                        CTYPES['creator_signature']]:
                    _save_data_source_revision(form, revision, '')
                    if revision.changeset.change_type == \
                       CTYPES['creator_relation']:
                        form.save_m2m()
                elif revision.changeset.change_type == CTYPES['creator']:
                    for field in _get_creator_sourced_fields():
                        data_source_revision = revision.changeset \
                            .datasourcerevisions.filter(field=field)
                        if data_source_revision:
                            # TODO support more than one revision
                            data_source_revision = data_source_revision[0]
                        process_data_source(form, field, revision.changeset,
                                            revision=data_source_revision,
                                            sourced_revision=revision)
                else:
                    form.save_m2m()

        revision.post_form_save()

        if 'submit' in request.POST:
            return submit(request, revision.changeset.id)
        if 'queue' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse('editing'))
        if 'save' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_revision',
              kwargs={'model_name': model_name, 'id': revision.id}))
        if 'save_migrate' in request.POST:
            if model_name == 'issue':
                if revision.editing:
                    revision.migrate_credits()
            else:
                if revision.old_credits():
                    revision.migrate_credits()
                if revision.feature:
                    revision.migrate_feature()
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_revision',
              kwargs={'model_name': model_name, 'id': revision.id}))
        if 'save_migrate_feature' in request.POST:
            if revision.feature:
                revision.migrate_feature()
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_revision',
              kwargs={'model_name': model_name, 'id': revision.id}))
        if 'create_appearance_order' in request.POST and model_name == 'story':
            return HttpResponseRedirect(urlresolvers.reverse(
              'create_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 1}))
        if 'edit_appearance_order' in request.POST and model_name == 'story':
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 1}))
        if 'create_importance_order' in request.POST and model_name == 'story':
            return HttpResponseRedirect(urlresolvers.reverse(
              'create_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 2}))
        if 'edit_importance_order' in request.POST and model_name == 'story':
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 2}))
        if 'mark_cover_characters' in request.POST and model_name == 'story':
            return HttpResponseRedirect(urlresolvers.reverse(
              'mark_cover_characters',
              kwargs={'story_revision_id': revision.id}))
        if 'save_and_set_universe' in request.POST:
            if revision.universe.count() == 1:
                characters = revision.story_character_revisions.filter(
                  universe=None,
                  deleted=False)
                for character in characters:
                    character.universe = revision.universe.get()
                    character.save()
                groups = revision.story_group_revisions.filter(
                  universe=None,
                  deleted=False)
                for group in groups:
                    group.universe = revision.universe.get()
                    group.save()
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit_revision',
              kwargs={'model_name': model_name, 'id': revision.id}))
        if 'save_return' in request.POST:
            # BiblioEntry needs second form for specific fields
            if revision.source_class == Story \
              and revision.type.id == STORY_TYPES['about comics']:
                if hasattr(revision, 'biblioentryrevision'):
                    biblio_revision = revision.biblioentryrevision
                else:
                    biblio_revision = BiblioEntryRevision(
                      storyrevision_ptr=revision)
                    biblio_revision.__dict__.update(revision.__dict__)
                    biblio_revision.save()
                return HttpResponseRedirect(
                  urlresolvers.reverse('edit_revision',
                                       kwargs={'model_name': 'biblio_entry',
                                               'id': biblio_revision.id}))
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit',
              kwargs={'id': revision.changeset.id}))
        return render_error(
          request,
          'Revision saved but cannot determine which '
          'page to load now.  Contact an editor if this error persists.')

    if changeset is None:
        changeset = revision.changeset
    revision.extra_forms_errors(request, form, extra_forms)
    return _display_edit_form(request, changeset, form, revision,
                              extra_forms=extra_forms)


@permission_required('indexer.can_reserve')
def retract(request, id):
    """
    Retract a pending change back into your reserved queue.
    """
    if request.method != 'POST':
        return _cant_get(request)
    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)

    if request.user != changeset.indexer:
        return oi_render(
          request, 'indexer/error.html',
          {'error_text': 'A change may only be retracted by its author.'})
    comment_text = request.POST['comments'].strip()
    changeset.retract(notes=comment_text)

    if comment_text:
        send_comment_observer(request, changeset, comment_text)

    return HttpResponseRedirect(
      urlresolvers.reverse('edit', kwargs={'id': changeset.id}))


@permission_required('indexer.can_reserve')
def confirm_discard(request, id, has_comment=0):
    """
    Indexer has to confirm the discard of a change.
    """
    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the author of the changeset can access this page.',
          redirect=False)

    if changeset.state not in states.ACTIVE:
        return render_error(
          request, 'Only ACTIVE changes can be discarded.')

    if request.method != 'POST':
        return oi_render(request, 'oi/edit/confirm_discard.html',
                         {'changeset': changeset})

    if 'discard' in request.POST:
        if has_comment == '1' and changeset.approver:
            comment_text = changeset.comments.latest('created').text
            comment = 'The discard includes the comment:\n"%s"' % comment_text
        else:
            comment = ''
            comment_text = ''
        changeset.discard(discarder=request.user)
        if changeset.approver:
            email_body = """
Hello from the %s!


  The change for "%s" by %s which you were reviewing was discarded. %s

You can view the full change at %s.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                         str(changeset),
                         str(changeset.indexer.indexer),
                         comment,
                         settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                           'compare', kwargs={'id': changeset.id}),
                         settings.SITE_NAME,
                         settings.SITE_URL)

            changeset.approver.email_user('Reviewed GCD change discarded',
                                          email_body, settings.EMAIL_INDEXING)
        if comment_text:
            send_comment_observer(request, changeset, comment_text)
        return HttpResponseRedirect(urlresolvers.reverse('editing'))
    else:
        # it would be nice if we would be able to go back the page
        # from where the 'discard' originated, but due to the
        # redirect we don't have this information here.
        return HttpResponseRedirect(urlresolvers.reverse('edit',
                                    kwargs={'id': changeset.id}))


@permission_required('indexer.can_reserve')
def discard(request, id):
    """
    Discard a change and go to the reservations queue.
    """
    if request.method != 'POST':
        return _cant_get(request)
    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)

    if request.user != changeset.indexer and \
       request.user != changeset.approver:
        return oi_render(request, 'indexer/error.html',
                         {'error_text': 'Only the author or the assigned '
                                        'editor can discard a change.'})

    comment_text = request.POST['comments'].strip()
    if request.user != changeset.indexer and not comment_text:
        return render_error(request,
                            'You must explain why you are rejecting this '
                            'change.  Please press the "back" button and use '
                            'the comments field for the explanation.')

    # get a confirmation to avoid unwanted discards
    if request.user == changeset.indexer:
        if comment_text:
            changeset.comments.create(commenter=request.user,
                                      text=comment_text,
                                      old_state=changeset.state,
                                      new_state=changeset.state)
            has_comment = 1
        else:
            has_comment = 0
        return HttpResponseRedirect(urlresolvers.reverse('confirm_discard',
                                    kwargs={'id': changeset.id,
                                            'has_comment': has_comment}))

    changeset.discard(discarder=request.user, notes=comment_text)

    if request.user == changeset.approver:
        email_body = """
Hello from the %s!


  Your change for "%s" was rejected by GCD editor %s with the comment:
"%s"

You can view the full change at %s.

If you disagree please either contact the editor directly via the e-mail
%s or post a message on the main mailing-list
which is also reachable via http://groups.google.com/group/gcd-main.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                     str(changeset),
                     str(changeset.approver.indexer),
                     comment_text,
                     settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                       'compare', kwargs={'id': changeset.id}),
                     changeset.approver.email,
                     settings.SITE_NAME,
                     settings.SITE_URL)

        changeset.indexer.email_user('GCD change rejected', email_body,
                                     settings.EMAIL_INDEXING)
        if comment_text:
            send_comment_observer(request, changeset, comment_text)
        if request.user.approved_changeset.filter(state=states.REVIEWING)\
                                          .count():
            return HttpResponseRedirect(urlresolvers.reverse('reviewing'))
        else:
            if changeset.change_type is CTYPES['cover']:
                return HttpResponseRedirect(
                  urlresolvers.reverse('pending_covers'))
            else:
                return HttpResponseRedirect(urlresolvers.reverse('pending'))


@permission_required('indexer.can_approve')
def assign(request, id):
    """
    Move a change into your approvals queue, and go to the queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user == changeset.indexer:
        return render_error(request, 'You may not approve your own changes.')

    comment_text = request.POST['comments'].strip()
    # TODO: rework error checking strategy.  This is a hack for the most
    # common case but we probably shouldn't be doing this check in the
    # model layer in the first place.
    try:
        changeset.assign(approver=request.user, notes=comment_text)
    except ViewTerminationError:
        if changeset.approver is None:
            return render_error(
              request,
              'This change has been retracted by the indexer after you loaded '
              'the previous page. This results in you seeing an "Assign" '
              'button. Please use the back button to return to the '
              'Pending queue.',
              redirect=False)
        else:
            return render_error(
              request,
              ('This change is already being reviewed by %s who may have '
               'assigned it after you loaded the previous page.  '
               'This results in you seeing an '
               '"Assign" button even though the change is under review. '
               'Please use the back button to return to the Pending queue.') %
              changeset.approver.indexer,
              redirect=False)

    # One statement, so that of two editors only one becomes the mentor,
    # and only of an indexer who is still new.
    if changeset.indexer.indexer.is_new and \
       changeset.change_type is not CTYPES['cover'] and \
       Indexer.objects.filter(id=changeset.indexer.indexer.id,
                              mentor__isnull=True, is_new=True) \
              .update(mentor=request.user):
        changeset.indexer.indexer.assign_pending_changes(request.user)

    if comment_text:
        email_body = """
Hello from the %s!


  %s became editor of the change "%s" with the comment:
"%s"

You can view the full change at %s.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                     str(request.user.indexer),
                     str(changeset),
                     comment_text,
                     settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                       'compare', kwargs={'id': changeset.id}),
                     settings.SITE_NAME,
                     settings.SITE_URL)
        changeset.indexer.email_user('GCD comment', email_body,
                                     settings.EMAIL_INDEXING)

        send_comment_observer(request, changeset, comment_text)

    if changeset.approver.indexer.collapse_compare_view:
        option = '?collapse=1'
    else:
        option = ''
    return HttpResponseRedirect(urlresolvers.reverse(
                                'compare', kwargs={'id': changeset.id})
                                + option)


@permission_required('indexer.can_approve')
def release(request, id):
    """
    Move a change out of your approvals queue, and go back to your queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user != changeset.approver:
        return oi_render(
          request, 'indexer/error.html',
          {'error_text': 'A change may only be released by its approver.'})

    comment_text = request.POST['comments'].strip()
    changeset.release(notes=comment_text)
    if comment_text:
        email_body = """
Hello from the %s!


  editor %s released the change "%s" with the comment:
"%s"

You can view the full change at %s.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                     str(request.user.indexer),
                     str(changeset),
                     comment_text,
                     settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                       'compare', kwargs={'id': changeset.id}),
                     settings.SITE_NAME,
                     settings.SITE_URL)
        changeset.indexer.email_user(
          'GCD comment', email_body, settings.EMAIL_INDEXING)

        send_comment_observer(request, changeset, comment_text)

    if request.user.approved_changeset.filter(state=states.REVIEWING).count():
        return HttpResponseRedirect(urlresolvers.reverse('reviewing'))
    else:
        if changeset.change_type is CTYPES['cover']:
            return HttpResponseRedirect(urlresolvers.reverse('pending_covers'))
        else:
            return HttpResponseRedirect(urlresolvers.reverse('pending'))


def discuss(request, id):
    """
    Move a change into the discussion state and go back to your queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user != changeset.approver and \
       request.user != changeset.indexer:
        return oi_render(
          request, 'indexer/error.html',
          {'error_text': 'A change may only be put into discussion by its '
                         'indexer or approver.'})
    if request.user == changeset.approver and \
       changeset.state != states.REVIEWING:
        return render_error(
          request, 'Only REVIEWING changes can be put into discussion.')
    if request.user == changeset.indexer and \
       changeset.state not in [states.OPEN, states.REVIEWING]:
        return render_error(
          request,
          'Only EDITING OR REVIEWING changes can be put into discussion.')

    comment_text = request.POST.get('comments', '').strip()
    if not comment_text:
        return render_error(
          request, 'A comment is required to put a change into discussion.')

    changeset.discuss(commenter=request.user, notes=comment_text)

    email_comments = ' with the comment:\n"%s"' % comment_text

    if request.user == changeset.indexer:
        action_by = 'indexer %s' % str(changeset.indexer.indexer)
        start_comment = 'The reviewed'
    else:
        action_by = 'editor %s' % str(changeset.approver.indexer)
        start_comment = 'Your'

    email_body = """
Hello from the %s!


  %s change for "%s" was put into the discussion state by GCD %s%s

You can view the full change at %s.

thanks,
-the %s team

%s
""" % (settings.SITE_NAME,
       start_comment,
       str(changeset),
       action_by,
       email_comments,
       settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
         'compare', kwargs={'id': changeset.id}),
       settings.SITE_NAME,
       settings.SITE_URL)

    subject = 'GCD change put into discussion with a comment'
    send_comment_observer(request, changeset, comment_text)

    if request.user == changeset.indexer:
        changeset.approver.email_user(subject, email_body,
                                      settings.EMAIL_INDEXING)
        return HttpResponseRedirect(urlresolvers.reverse('editing'))
    else:
        changeset.indexer.email_user(subject, email_body,
                                     settings.EMAIL_INDEXING)

        if request.user.approved_changeset.filter(
          state=states.REVIEWING).count():
            return HttpResponseRedirect(urlresolvers.reverse('reviewing'))
        else:
            if changeset.change_type is CTYPES['cover']:
                return HttpResponseRedirect(
                  urlresolvers.reverse('pending_covers'))
            else:
                return HttpResponseRedirect(urlresolvers.reverse('pending'))


def _reserve_newly_created_issue(issue, changeset, indexer):
    new_change = _do_reserve(indexer, issue, 'issue')
    # TODO maybe check for False vs. None here ?
    if not new_change:
        _send_declined_reservation_email(indexer, issue)


@permission_required('indexer.can_approve')
def approve(request, id):

    """
    Approve a change and return to your approvals queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user != changeset.approver:
        return render_error(
          request, 'A change may only be approved by its approver.')

    if changeset.state not in [states.DISCUSSED, states.REVIEWING] \
       or changeset.approver is None:
        return render_error(
          request, 'Only REVIEWING changes with an approver can be approved.')

    # Administrators may intentionally make backend corrections that the
    # editing forms cannot express. Validate at submission, not approval.

    comment_text = request.POST['comments'].strip()
    changeset.approve(notes=comment_text)
    email_comments = '.'
    postscript = ''
    if comment_text:
        email_comments = ' with the comment:\n"%s"' % comment_text
    else:
        postscript = """
PS: You can change your email settings on your profile page:
%s
Currently, your profile is set to receive emails about change approvals even
if the approver did not comment.  To turn these off, just edit your profile
and uncheck the "Approval emails" box.
""" % (settings.SITE_URL.rstrip('/') + urlresolvers.reverse('default_profile'))

    if changeset.indexer.indexer.notify_on_approve or comment_text:
        email_body = """
Hello from the %s!


  Your change for "%s" was approved by GCD editor %s%s

You can view the full change at %s.

thanks,
-the %s team

%s
%s
""" % (settings.SITE_NAME,
                     str(changeset),
                     str(changeset.approver.indexer),
                     email_comments,
                     settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                       'compare', kwargs={'id': changeset.id}),
                     settings.SITE_NAME,
                     settings.SITE_URL,
                     postscript)

        if comment_text:
            subject = 'GCD change approved with a comment'
            send_comment_observer(request, changeset, comment_text)
        else:
            subject = 'GCD change approved'
        changeset.indexer.email_user(subject, email_body,
                                     settings.EMAIL_INDEXING)

    # Note that series ongoing reservations must be processed first, as
    # they could potentially apply to the issue reservations if we ever
    # implement complex changesets.
    # TODO does this belong into model.py ?
    for series_revision in \
        changeset.seriesrevisions.filter(deleted=False,
                                         reservation_requested=True,
                                         series__created__gt=F('created'),
                                         series__is_current=True,
                                         series__ongoing_reservation=None,
                                         is_singleton=False):
        if (changeset.indexer.ongoing_reservations.count() >=
           changeset.indexer.indexer.max_ongoing):
            _send_declined_ongoing_email(changeset.indexer,
                                         series_revision.series)

        ongoing = OngoingReservation(indexer=changeset.indexer,
                                     series=series_revision.series)
        ongoing.save()

    # here created_gte needed for singleton issues freshly created
    for issue_revision in \
        changeset.issuerevisions.filter(deleted=False,
                                        reservation_requested=True,
                                        issue__created__gte=F('created'),
                                        series__ongoing_reservation=None):
        _reserve_newly_created_issue(issue_revision.issue, changeset,
                                     changeset.indexer)

    for issue_revision in \
        changeset.issuerevisions.filter(
                                 deleted=False,
                                 reservation_requested=True,
                                 issue__created__gt=F('created'),
                                 series__ongoing_reservation__isnull=False,
                                 issue__variant_of__isnull=False):
        _reserve_newly_created_issue(issue_revision.issue, changeset,
                                     changeset.indexer)

    # here created_gt since for issues reserved by an ongoing reservation the
    # timestamps can be the same
    for issue_revision in \
        changeset.issuerevisions.filter(
                                 deleted=False,
                                 issue__created__gt=F('created'),
                                 series__ongoing_reservation__isnull=False,
                                 issue__variant_of=None):
        _reserve_newly_created_issue(
          issue_revision.issue, changeset,
          issue_revision.series.ongoing_reservation.indexer)

    # Move brand new indexers to probationary status on first approval.
    if changeset.change_type is not CTYPES['cover'] and \
       changeset.indexer.indexer.max_reservations == \
       settings.RESERVE_MAX_INITIAL:
        i = changeset.indexer.indexer
        i.max_reservations = settings.RESERVE_MAX_PROBATION
        i.max_ongoing = settings.RESERVE_MAX_ONGOING_PROBATION
        i.save()

    if request.user.approved_changeset.filter(state=states.REVIEWING).count():
        return HttpResponseRedirect(urlresolvers.reverse('reviewing'))
    else:
        # to avoid counting assume for now that cover queue is never empty
        if changeset.change_type is CTYPES['cover']:
            return HttpResponseRedirect(urlresolvers.reverse('pending_covers'))
        else:
            return HttpResponseRedirect(urlresolvers.reverse('pending'))


def _send_declined_reservation_email(indexer, issue):
    email_body = """
Hello from the %s!


  Your requested reservation of issue "%s" was declined because you have
reached your maximum number of open changes.  Please visit your editing
queue at %s%s and submit or discard some changes and then
try your edit again.

  Your maximum change limit starts low as a new user but is increased as
more of your changes are approved.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
       issue,
       settings.SITE_URL,
       urlresolvers.reverse('editing'),
       settings.SITE_NAME, settings.SITE_URL)

    indexer.email_user(
      'GCD automatic reservation declined',
      email_body,
      settings.EMAIL_INDEXING)


def _send_declined_ongoing_email(indexer, series):
    course_of_action = ("Please contact a GCD Editor on the gcd_main group "
                        "(http://groups.google.com/group/gcd-main/) "
                        "if you would like to request a limit increase.")
    if indexer.indexer.is_new:
        course_of_action = ("As a new user you will gain the ability to hold "
                            "series revisions as your initial changes get "
                            "approved.")
    email_body = """
Hello from the %s!


  Your requested ongoing reservation of series "%s" was declined because
you have reached your maximum number of ongoing reservations.  %s

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
       series,
       course_of_action,
       settings.SITE_NAME, settings.SITE_URL)

    indexer.email_user(
      'GCD automatic reservation declined',
      email_body,
      settings.EMAIL_INDEXING)


@permission_required('indexer.can_approve')
def disapprove(request, id):
    """
    Disapprove a change and return to your approvals queue.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset.objects.select_for_update(), id=id)
    if request.user != changeset.approver:
        return render_error(
          request, 'A change may only be rejected by its approver.')

    comment_text = request.POST['comments'].strip()
    if not comment_text:
        return render_error(
          request,
          format_html(
            _('Enter an explanation in the comment field before selecting '
              '<strong>{send_back}</strong>.'),
            send_back=SEND_BACK_TO_INDEXER))

    changeset.disapprove(notes=comment_text)

    email_body = """
Hello from the %s!


  Your change for "%s" was sent back by GCD editor %s with the comment:
"%s"

Please go to %s to re-edit or reply.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
       str(changeset),
       str(changeset.approver.indexer),
       comment_text,
       settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
         'edit', kwargs={'id': changeset.id}),
       settings.SITE_NAME,
       settings.SITE_URL)

    changeset.indexer.email_user(
      'GCD change sent back', email_body, settings.EMAIL_INDEXING)

    send_comment_observer(request, changeset, comment_text)

    if request.user.approved_changeset.filter(state=states.REVIEWING).count():
        return HttpResponseRedirect(urlresolvers.reverse('reviewing'))
    else:
        if changeset.change_type is CTYPES['cover']:
            return HttpResponseRedirect(
                urlresolvers.reverse('pending_covers'))
        else:
            return HttpResponseRedirect(urlresolvers.reverse('pending'))


def send_comment_observer(request, changeset, comments):
    email_body = """
Hello from the %s!


  %s added a comment to the change "%s" to which you added a comment before:
"%s"

You can view the full change at %s.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
       str(request.user.indexer),
       str(changeset),
       comments,
       settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
         'compare', kwargs={'id': changeset.id}),
       settings.SITE_NAME,
       settings.SITE_URL)

    if changeset.approver:
        excluding = [changeset.indexer, changeset.approver, request.user]
    else:
        excluding = [changeset.indexer, request.user]
    commenters = set(changeset.comments.exclude(text='')
                     .exclude(commenter__in=excluding)
                     .values_list('commenter', flat=True))
    for commenter in commenters:
        User.objects.get(id=commenter).email_user(
          'GCD comment', email_body, settings.EMAIL_INDEXING)


@permission_required('indexer.can_reserve')
def add_comments(request, id):
    """
    Comment on a change and return to the compare page.
    """
    if request.method != 'POST':
        return _cant_get(request)

    changeset = get_object_or_404(Changeset, id=id)
    comment_text = request.POST['comments'].strip()
    if comment_text:
        changeset.comments.create(commenter=request.user,
                                  text=comment_text,
                                  old_state=changeset.state,
                                  new_state=changeset.state)

        email_body = """
Hello from the %s!


  %s added a comment to the change "%s":
"%s"

You can view the full change at %s.

thanks,
-the %s team
%s
""" % (settings.SITE_NAME,
                     str(request.user.indexer),
                     str(changeset),
                     comment_text,
                     settings.SITE_URL.rstrip('/') + urlresolvers.reverse(
                       'compare', kwargs={'id': changeset.id}),
                     settings.SITE_NAME,
                     settings.SITE_URL)

        if request.user != changeset.indexer:
            changeset.indexer.email_user(
              'GCD comment', email_body, settings.EMAIL_INDEXING)
        if changeset.approver and request.user != changeset.approver:
            changeset.approver.email_user(
              'GCD comment', email_body, settings.EMAIL_INDEXING)

        send_comment_observer(request, changeset, comment_text)

    if 'HTTP_REFERER' in request.META:
        return HttpResponseRedirect(request.META['HTTP_REFERER'])

    return HttpResponseRedirect(urlresolvers.reverse(compare,
                                                     kwargs={'id': id}))


@permission_required('indexer.can_reserve')
def process(request, id):
    """
    Entry point for forms with multiple actions.

    This handles adding comments (with no state change) directly, and routes
    the request to other views for all other cases.
    """
    if request.method != 'POST':
        return _cant_get(request)

    if 'submit' in request.POST:
        changeset = get_object_or_404(Changeset, id=id)
        if request.user != changeset.indexer:
            return oi_render(
              request, 'indexer/error.html',
              {'error_text': 'A change may only be submitted by its author.'})
        if changeset.inline():
            revision = changeset.inline_revision()
            form_class = get_revision_form(revision, user=request.user)
            form = form_class(request.POST, request.FILES, instance=revision)
            return _save(request, form, revision, changeset=changeset)
        else:
            return submit(request, id)

    if 'retract' in request.POST:
        return retract(request, id)

    if 'discard' in request.POST or 'cancel' in request.POST:
        return discard(request, id)

    if 'assign' in request.POST:
        return assign(request, id)

    if 'release' in request.POST:
        return release(request, id)

    if 'discuss' in request.POST:
        return discuss(request, id)

    if 'approve' in request.POST:
        return approve(request, id)

    if 'disapprove' in request.POST:
        return disapprove(request, id)

    if 'add_comment' in request.POST:
        return add_comments(request, id)

    return render_error(
      request, 'Unknown action requested!  Please try again. '
      'If this error message persists, please contact an Editor.')


@permission_required('indexer.can_reserve')
def process_revision(request, id, model_name):
    if request.method != 'POST':
        return _cant_get(request)

    if 'cancel_return' in request.POST:
        revision = get_object_or_404(REVISION_CLASSES[model_name], id=id)
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': revision.changeset.id}))

    if 'save' in request.POST or 'save_return' in request.POST \
       or 'save_migrate' in request.POST \
       or 'save_migrate_feature' in request.POST \
       or 'save_and_set_universe' in request.POST \
       or 'edit_appearance_order' in request.POST \
       or 'create_appearance_order' in request.POST \
       or 'edit_importance_order' in request.POST \
       or 'create_importance_order' in request.POST \
       or 'mark_cover_characters' in request.POST:
        revision = get_object_or_404(REVISION_CLASSES[model_name], id=id)
        if request.user != revision.changeset.indexer:
            return oi_render(
              request, 'indexer/error.html',
              {'error_text': 'A revision may only be saved by its author.'})
        form = get_revision_form(revision,
                                 user=request.user)(request.POST,
                                                    instance=revision)
        return _save(request, form, revision, model_name=model_name)

    return render_error(
      request,
      'Unknown action requested!  Please try again.  If this error message '
      'persists, please contact an Editor.')


##############################################################################
# Bulk Changes
##############################################################################


def _clean_bulk_issue_change_form(form, remove_fields, items,
                                  number_of_issues=True):
    for i in remove_fields:
        form.fields.get(i).widget = HiddenInput()
        if i in ['brand_emblem', 'indicia_printer']:
            form.fields.get(i).widget = MultipleHiddenInput()
    return form


@permission_required('indexer.can_reserve')
def edit_issues_in_bulk(request):
    """
    Handles the bulk editing of multiple issues found via advanced search.

    This view allows an indexer to apply the same change to multiple issues
    at once. The process is as follows:
    1.  The view is initiated from an advanced search result for issues.
    2.  It fetches all issues matching the search criteria.
    3.  It checks which of these issues are not currently reserved (locked) by
        other users. If all are reserved, an error is shown.
    4.  It analyzes the fields of the unreserved issues. A field is only
        made available for editing if all selected issues share the exact same
        initial value for that field. Fields with differing values across the
        set of issues are not displayed on the form. Certain fields that are
        inherently unique per issue (e.g., 'number', 'isbn', 'key_date') are
        always excluded from bulk editing.
    5.  A similar analysis is performed for credits.
        If all issues have an identical set of credits, a formset is provided
        to edit them. Otherwise, credit editing is disabled.
    6.  On a GET request, it displays a form containing only the editable
        fields, pre-populated with their common values.
    7.  On a POST request, it validates the submitted form data. If valid, it
        creates a new Changeset, reserves each unreserved issue and generates
        an IssueRevision, applying the submitted changes. It also handles the
        creation and modification of credit revisions if applicable.

    Returns:
        HttpResponse:
        - Renders the bulk edit form on a GET request.
        - Redirects to the advanced search page if the request is invalid,
          canceled, or if no issues can be edited.
        - Renders an error page if a critical error occurs (e.g., user has
          reached their change limit, all issues are reserved).
        - Redirects to the submit page upon successful creation of the
          bulk change revisions.
    """
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if request.GET.get('target') != 'issue':
        return HttpResponseRedirect(urlresolvers.reverse(
          'process_advanced_search') + '?' + request.GET.urlencode())

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'process_advanced_search') + '?' + request.GET.urlencode())

    search_values = request.GET.copy()
    target, method, logic, used_search_terms = used_search(search_values)

    try:
        items, target_name = do_advanced_search(request)
    except ViewTerminationError:
        return render_error(
          request,
          'The search underlying the bulk change was not successful. '
          'This should not happen. Please try again. If this error message '
          'persists, please contact an Editor.')

    ids = list(items.values_list('id', flat=True))
    items = Issue.objects.filter(id__in=ids)
    nr_items = items.count()
    items_reserved = RevisionLock.objects.filter(
      object_id__in=ids,
      content_type=ContentType.objects.get_for_model(Issue))
    nr_items_reserved = items_reserved.count()
    nr_items_unreserved = nr_items - nr_items_reserved
    items_reserved_ids = items_reserved.values_list('object_id', flat=True)
    items_reserved = Issue.objects.filter(id__in=items_reserved_ids)
    if nr_items_unreserved == 0:
        if nr_items == 0:  # shouldn't really happen
            return HttpResponseRedirect(urlresolvers.reverse(
              'process_advanced_search') + '?' + request.GET.urlencode())
        else:
            return render_error(
              request,
              'All issues fulfilling the search criteria for the bulk change'
              ' are currently reserved.')

    remove_fields = []  # field to take out of the form

    series_list = list(set(items.values_list('series', flat=True)))
    ignore_publisher = False
    if len(series_list) == 1:
        series = Series.objects.get(id=series_list[0])
        series_list = []
    else:
        if len(items) > 100:  # shouldn't happen, just in case
            raise ValueError(
              'not more than 100 issues if more than one series')
        publisher_list = Publisher.objects.exclude(deleted=True) \
                                  .filter(series__in=series_list).distinct()
        series_list = Series.objects.exclude(deleted=True)\
                                    .filter(id__in=series_list)
        series = series_list[0]
        if len(publisher_list) > 1:
            ignore_publisher = True

    if not series.has_barcode or \
       any(series.has_barcode != s.has_barcode for s in series_list):
        remove_fields.append('no_barcode')
    if not series.has_indicia_frequency or \
       any(series.has_indicia_frequency != s.has_indicia_frequency
            for s in series_list):
        remove_fields.append('no_indicia_frequency')
        remove_fields.append('indicia_frequency')
    if not series.has_indicia_printer or \
       any(series.has_indicia_printer != s.has_indicia_printer
           for s in series_list):
        remove_fields.append('indicia_printer_not_printed')
        remove_fields.append('indicia_printer')
        remove_fields.append('indicia_printer_sourced_by')
    if not series.has_isbn or \
       any(series.has_isbn != s.has_isbn for s in series_list):
        remove_fields.append('no_isbn')
    if not series.has_issue_title or \
       any(series.has_issue_title != s.has_issue_title for s in series_list):
        remove_fields.append('no_title')
    if not series.has_rating or \
       any(series.has_rating != s.has_rating for s in series_list):
        remove_fields.append('no_rating')
        remove_fields.append('rating')
    if not series.has_volume or \
       any(series.has_volume != s.has_volume for s in series_list):
        remove_fields.append('no_volume')
        remove_fields.append('volume')
        remove_fields.append('volume_not_printed')
        remove_fields.append('display_volume_with_number')

    form_class = get_bulk_issue_revision_form(series, 'bulk_edit',
                                              user=request.user)

    fields = get_issue_field_list()
    fields.remove('number')
    fields.remove('year_on_sale')
    fields.remove('month_on_sale')
    fields.remove('day_on_sale')
    fields.remove('on_sale_date_uncertain')
    fields.remove('isbn')
    fields.remove('notes')
    fields.remove('barcode')
    fields.remove('title')
    fields.remove('keywords')
    # look at values for the issue fields
    # if only one it gives the initial value
    # if several, the field is not editable
    initial = {}  # init value is the common value for all issues
    empty_not_allowed = ['publication_date', 'key_date', ]

    # there are several publishers, ignore publisher related fields
    if ignore_publisher:
        remove_fields.append('brand_emblem')
        remove_fields.append('no_brand')
        remove_fields.append('indicia_publisher')
        remove_fields.append('indicia_pub_not_printed')

    for i in fields:
        if i not in remove_fields:
            values_list = list(set(items.values_list(i, flat=True)))
            if len(values_list) > 1 or (len(values_list) == 1 and
                                        i in empty_not_allowed and
                                        values_list[0] in [None, '']):
                remove_fields.append(i)
                # some fields belong together, both are either in or out
                if i in ['volume', 'brand', 'editing', 'indicia_frequency',
                         'rating']:
                    if 'no_' + i not in remove_fields:
                        remove_fields.append('no_' + i)
                elif i in ['no_volume', 'no_editing',
                           'no_indicia_frequency', 'no_rating']:
                    if i[3:] not in remove_fields:
                        remove_fields.append(i[3:])
                elif i == 'no_brand':
                    if 'brand_emblem' not in remove_fields:
                        remove_fields.append('brand_emblem')
                elif i == 'brand_emblem':
                    if 'no_brand' not in remove_fields:
                        remove_fields.append('no_brand')
                elif i == 'indicia_publisher':
                    remove_fields.append('indicia_pub_not_printed')
                elif i == 'indicia_pub_not_printed':
                    remove_fields.append('indicia_publisher')
                elif i == 'indicia_printer':
                    remove_fields.append('indicia_printer_not_printed')
                elif i == 'indicia_printer_not_printed':
                    remove_fields.append('indicia_printer')
                elif i == 'page_count':
                    remove_fields.append('page_count_uncertain')
                elif i == 'page_count_uncertain':
                    remove_fields.append('page_count')
                elif i == 'publication_date':
                    remove_fields.append('key_date')
                elif i == 'key_date':
                    remove_fields.append('publication_date')

    for i in ['no_barcode', 'no_isbn']:
        if i not in remove_fields:
            values_list = list(set(items.values_list(i[3:], flat=True)))
            if len(values_list) > 1:
                remove_fields.append(i)

    # creator_id is first field in processing, exclude and add back later
    excluded_names = ['id', 'issue_id', 'deleted', 'modified', 'created',
                      'creator_id']
    data_fields = {
        f.get_attname(): f
        for f in IssueCredit._meta.get_fields()
        if isinstance(f, Field) and f.get_attname() not in excluded_names
    }
    editing_credits = items.filter(credits__deleted=False).exists()
    if editing_credits and 'editing' not in remove_fields and 'no_editing' \
       not in remove_fields:
        reference_issue = items[0]
        editing_credits = reference_issue.credits.filter(deleted=False)
        issue_count = 1
        for issue in items[1:]:
            if issue.credits.filter(deleted=False).count() == editing_credits\
                                                              .count():
                count = 0
                for credit in issue.credits.filter(deleted=False):
                    query = Q(**{'%s' % ('creator_id'): getattr(credit,
                                                                'creator_id')})
                    for field in data_fields:
                        query &= Q(**{'%s' % (field): getattr(credit, field)})
                    if editing_credits.filter(query).exists():
                        count += 1
                    else:
                        break
                if count != editing_credits.count():
                    break
                else:
                    issue_count += 1
            else:
                break
        if issue_count == len(items):
            if request.method != 'POST':
                credits_formset = get_issue_revision_form_set_extra(
                    extra=editing_credits.count()+1)(
                      initial=editing_credits.values(
                              *editing_credits[0].revisions.first()
                                                 ._field_list()))
            else:
                credits_formset = IssueRevisionFormSet(request.POST or None)
        else:
            credits_formset = None
            if 'no_editing' not in remove_fields:
                remove_fields.append('no_editing')
    elif 'editing' not in remove_fields and 'no_editing' not in remove_fields:
        credits_formset = IssueRevisionFormSet(request.POST or None)
    else:
        credits_formset = None
    data_fields = list(data_fields)
    data_fields.append('creator_id')

    for i in fields:
        if i not in remove_fields:
            values_list = list(set(items.values_list(i, flat=True)))
            initial[i] = values_list[0]

    if request.method != 'POST':
        form = _clean_bulk_issue_change_form(form_class(initial=initial),
                                             remove_fields, items)
        return _display_bulk_issue_change_form(
          request, form, credits_formset, nr_items, nr_items_unreserved,
          items_reserved,
          request.GET.urlencode(), target, method, logic, used_search_terms)

    form = form_class(request.POST)
    if not form.is_valid() or (credits_formset and
                               not credits_formset.is_valid()):
        form = _clean_bulk_issue_change_form(form, remove_fields, items,
                                             number_of_issues=False)
        return _display_bulk_issue_change_form(
          request, form, credits_formset, nr_items, nr_items_unreserved,
          items_reserved,
          request.GET.urlencode(), target, method, logic, used_search_terms)

    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['issue_bulk'])
    changeset.save()
    comment = 'Used search terms:\n'
    for search in used_search_terms:
        comment += '%s : %s\n' % (search[0], search[1])
    comment += 'method : %s\n' % method
    comment += 'behavior : %s\n' % logic
    # cannot use urlencode since urlize needs plain text
    # and urlencode would encode non-ASCII characters
    query_string = ''
    for entry in request.GET.items():
        if query_string == '':
            query_string += '?%s=%s' % entry
        else:
            query_string += '&%s=%s' % entry
    comment += 'Search results: %s%s%s' % (
      settings.SITE_URL.rstrip('/'),
      urlresolvers.reverse('process_advanced_search'),
      query_string.replace(' ', '+'))

    changeset.comments.create(commenter=request.user,
                              text=comment,
                              old_state=changeset.state,
                              new_state=changeset.state)

    cd = form.cleaned_data
    if credits_formset:
        cd_credits = []
        for form in credits_formset:
            # a removed credit is left out, so it gets deleted below
            if form.is_valid() and not form.cleaned_data.get('DELETE'):
                cd_credits.append(form.cleaned_data)
    for issue in items:
        revision_lock = _lock_current(issue, changeset)
        if revision_lock:
            revision = IssueRevision.clone(issue, changeset=changeset)
            for field in initial:
                if field in ['brand', 'indicia_publisher'] and \
                   cd[field] is not None:
                    setattr(revision, field + '_id', cd[field].id)
                elif field in ['brand_emblem', 'indicia_printer'] and \
                        cd[field] is not None:
                    getattr(revision, field).set(cd[field].all())
                else:
                    setattr(revision, field, cd[field])
            revision.save()

            if credits_formset:
                existing_credits = issue.credits.filter(deleted=False)
                for cd_credit in cd_credits:
                    if existing_credits.filter(
                       creator__creator__id=cd_credit['creator'].creator_id)\
                       .exists():
                        credit = existing_credits.filter(
                          creator__creator__id=cd_credit['creator'].creator_id
                          ).first()
                        revision_lock = _get_revision_lock(credit, changeset)
                        if not revision_lock:
                            raise ValueError('could not lock credit')
                        credit_revision = IssueCreditRevision.clone(
                          credit, issue_revision=revision, changeset=changeset)
                    else:
                        credit_revision = IssueCreditRevision(
                          issue_revision=revision, changeset=changeset,
                          creator=cd_credit['creator'],
                          credit_type=cd_credit['credit_type'])
                    for field in data_fields:
                        if field in ['creator_id', 'credit_type_id']:
                            setattr(credit_revision, field,
                                    cd_credit[field[:-3]].id)
                        else:
                            setattr(credit_revision, field, cd_credit[field])
                    credit_revision.save()
                for credit in issue.active_credits:
                    if not is_locked(credit):
                        revision_lock = _get_revision_lock(credit, changeset)
                        if not revision_lock:
                            raise ValueError('could not lock credit')
                        credit_revision = IssueCreditRevision.clone(
                          credit, issue_revision=revision, changeset=changeset)
                        credit_revision.deleted = True
                        credit_revision.save()
    # safety check, did happen that issues got reserved in-between
    if not changeset.issuerevisions.exists():
        return render_error(
          request,
          'All issues fulfilling the search criteria for the bulk change'
          ' are currently reserved.')

    return submit(request, changeset.id)


def _display_bulk_issue_change_form(request, form, credits_formset,
                                    nr_items, nr_items_unreserved,
                                    items_reserved,
                                    search_option,
                                    target, method, logic, used_search_terms):
    url_name = 'edit_issues_in_bulk'
    url = urlresolvers.reverse(url_name) + '?' + search_option
    return oi_render(
      request, 'oi/edit/bulk_frame.html',
      {
        'object_name': 'Issues',
        'object_url': url,
        'action_label': 'Submit bulk change',
        'form': form,
        'credits_formset': credits_formset,
        'nr_items': nr_items,
        'nr_items_unreserved': nr_items_unreserved,
        'items_reserved': items_reserved,
        'target': target,
        'method': method,
        'logic': logic,
        'used_search_terms': used_search_terms,
      })

##############################################################################
# Adding Items
##############################################################################


@permission_required('indexer.can_reserve')
def add_publisher(request):
    return add_generic(request, 'publisher')


@permission_required('indexer.can_reserve')
def add_indicia_publisher(request, parent_id):
    parent = get_object_or_404(Publisher, id=parent_id)
    if parent.deleted or parent.pending_deletion():
        return render_error(
          request,
          'Cannot add indicia / colophon publishers since '
          '"%s" is deleted or pending deletion.' % parent)
    save_kwargs = {'parent': parent}
    cancel = urlresolvers.reverse('show_publisher',
                                  kwargs={'publisher_id': parent_id})
    object_url = urlresolvers.reverse('add_indicia_publisher',
                                      kwargs={'parent_id': parent.id})
    return add_generic(
      request, 'indicia_publisher',
      object_url=object_url,
      object_name='Indicia / Colophon Publisher',
      cancel=cancel,
      save_kwargs=save_kwargs)


@permission_required('indexer.can_reserve')
def add_brand_group(request, parent_id):
    parent = get_object_or_404(Publisher, id=parent_id)
    if parent.deleted or parent.pending_deletion():
        return render_error(
          request,
          'Cannot add brands since '
          '"%s" is deleted or pending deletion.' % parent)
    save_kwargs = {'parent': parent}
    cancel = urlresolvers.reverse('show_publisher',
                                  kwargs={'publisher_id': parent_id})
    object_url = urlresolvers.reverse('add_brand_group',
                                      kwargs={'parent_id': parent.id})
    return add_generic(
      request, 'brand_group',
      object_url=object_url,
      object_name='Brand Group',
      cancel=cancel,
      save_kwargs=save_kwargs)


@permission_required('indexer.can_reserve')
def add_brand(request, brand_group_id=None, publisher_id=None):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if brand_group_id is not None:
        try:
            brand_group = BrandGroup.objects.get(id=brand_group_id)
            if brand_group.deleted or brand_group.pending_deletion():
                return render_error(
                  request, 'Cannot add brands '
                  'since "%s" is deleted or pending deletion.' % brand_group)
        except (BrandGroup.DoesNotExist, BrandGroup.MultipleObjectsReturned):
            return render_error(
              request, 'Could not find Brand Group for id %d' % brand_group_id)
        publisher = None
    else:
        try:
            publisher = Publisher.objects.get(id=publisher_id)
            if publisher.deleted or publisher.pending_deletion():
                return render_error(
                  request, 'Cannot add brands '
                  'since "%s" is deleted or pending deletion.' % publisher)
        except (Publisher.DoesNotExist, Publisher.MultipleObjectsReturned):
            return render_error(
              request, 'Could not find Publisher for id %d' % publisher_id)
        brand_group = None

    if request.method != 'POST':
        form = get_brand_revision_form(user=request.user, publisher=publisher,
                                       brand_group=brand_group)()
        return _display_add_brand_form(request, form, brand_group, publisher)

    if 'cancel' in request.POST:
        if brand_group_id:
            return HttpResponseRedirect(urlresolvers.reverse(
                'show_brand_group',
                kwargs={'brand_group_id': brand_group_id}))
        else:
            return HttpResponseRedirect(urlresolvers.reverse(
                'show_publisher',
                kwargs={'publisher_id': publisher_id}))

    form = get_brand_revision_form(user=request.user, publisher=publisher,
                                   brand_group=brand_group)(request.POST,
                                                            request.FILES)
    if not form.is_valid():
        return _display_add_brand_form(request, form, brand_group, publisher)

    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['brand'])
    changeset.save()
    revision = form.save(commit=False)
    revision.save_added_revision(changeset=changeset)
    form.save_m2m()
    # TODO make generic
    if revision.image_revision:
        revision.image_revision.changeset = changeset
        revision.image_revision.object_id = revision.id
        revision.image_revision.content_type = ContentType\
                               .objects.get_for_model(revision)
        revision.image_revision.save()

    return submit(request, changeset.id)


def _display_add_brand_form(request, form, brand_group=None, publisher=None):
    object_name = 'Brand Emblem'
    if brand_group:
        object_url = urlresolvers.reverse('add_brand_via_group',
                                          kwargs={'brand_group_id':
                                                  brand_group.id})
    else:
        object_url = urlresolvers.reverse(
          'add_brand_via_publisher', kwargs={'publisher_id': publisher.id})

    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': object_name,
        'object_url': object_url,
        'action_label': 'Submit new',
        'form': form,
      })


@permission_required('indexer.can_reserve')
def add_brand_use(request, brand_id, publisher_id=None):
    brand = get_object_or_404(Brand, id=brand_id, deleted=False)
    if brand.pending_deletion():
        return render_error(
          request, 'Cannot add a brand use '
          'since "%s" is pending deletion.' % brand)
    if publisher_id:
        publisher = get_object_or_404(Publisher, id=publisher_id,
                                      deleted=False)
        if publisher.pending_deletion():
            return render_error(
              request, 'Cannot add a brand use '
              'since "%s" is pending deletion.' % publisher)
        if request.method != 'POST':
            # we should only get here by a POST
            raise NotImplementedError

        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
                'show_brand',
                kwargs={'brand_id': brand_id}))

        form = get_brand_use_revision_form(user=request.user)(request.POST)
        if not form.is_valid():
            return _display_add_brand_use_form(request, form, brand, publisher)

        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['brand_use'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset, emblem=brand,
                                     publisher=publisher)
        return submit(request, changeset.id)
    else:
        data = {'heading': 'Select Publisher where the Brand %s '
                           'was in use' % esc(brand.name),
                'target': 'a publisher',
                'brand_id': brand_id,
                'publisher': True,
                'return': 'process_add_brand_use',
                'cancel': urlresolvers.reverse('show_brand',
                                               kwargs={'brand_id': brand_id})}
        select_key = store_select_data(request, None, data)
        return HttpResponseRedirect(urlresolvers.reverse(
          'select_object', kwargs={'select_key': select_key}))


@permission_required('indexer.can_reserve')
def process_add_brand_use(request, data, object_type, publisher_id):
    if object_type != 'publisher':
        raise ValueError
    brand = get_object_or_404(Brand, id=data['brand_id'], deleted=False)

    publisher = get_object_or_404(Publisher, id=publisher_id, deleted=False)

    form = get_brand_use_revision_form(user=request.user)
    return _display_add_brand_use_form(request, form, brand, publisher)


def _display_add_brand_use_form(request, form, brand, publisher):
    object_name = 'BrandUse for %s at %s' % (brand, publisher)
    object_url = urlresolvers.reverse('add_brand_use',
                                      kwargs={'brand_id': brand.id,
                                              'publisher_id': publisher.id})

    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': object_name,
        'object_url': object_url,
        'action_label': 'Submit new',
        'form': form,
      })


@permission_required('indexer.can_reserve')
def add_printer(request):
    return add_generic(request, 'printer')


@permission_required('indexer.can_reserve')
def add_indicia_printer(request, parent_id):
    parent = get_object_or_404(Printer, id=parent_id)
    if parent.deleted or parent.pending_deletion():
        return render_error(
          request,
          'Cannot add indicia printers since '
          '"%s" is deleted or pending deletion.' % parent)
    save_kwargs = {'parent': parent}
    cancel = urlresolvers.reverse('show_printer',
                                  kwargs={'printer_id': parent_id})
    object_url = urlresolvers.reverse('add_indicia_printer',
                                      kwargs={'parent_id': parent.id})
    return add_generic(request, 'indicia_printer',
                       object_url=object_url,
                       object_name='Indicia Printer',
                       cancel=cancel,
                       save_kwargs=save_kwargs)


@permission_required('indexer.can_reserve')
def add_series(request, publisher_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    # Process add form if this is a POST.
    try:
        publisher = Publisher.objects.get(id=publisher_id)
        if publisher.deleted or publisher.pending_deletion():
            return render_error(
              request, 'Cannot add series '
              'since "%s" is deleted or pending deletion.' % publisher)

        if request.method != 'POST':
            initial = {}
            initial['country'] = publisher.country.id
            # TODO: make these using same code as get_blank_values
            initial['has_barcode'] = True
            initial['has_isbn'] = True
            initial['is_comics_publication'] = True
            form = get_series_revision_form(publisher,
                                            user=request.user)(initial=initial)
            return _display_add_series_form(request, publisher, form)

        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'show_publisher',
              kwargs={'publisher_id': publisher_id}))

        form = get_series_revision_form(publisher,
                                        user=request.user)(request.POST)
        if not form.is_valid():
            return _display_add_series_form(request, publisher, form)

        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['series'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset,
                                     publisher=publisher)
        return submit(request, changeset.id)

    except (Publisher.DoesNotExist, Publisher.MultipleObjectsReturned):
        return render_error(
          request, 'Could not find publisher for id ' + publisher_id)


def _display_add_series_form(request, publisher, form):
    kwargs = {
        'publisher_id': publisher.id,
    }
    url = urlresolvers.reverse('add_series', kwargs=kwargs)
    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': 'Series',
        'object_url': url,
        'action_label': 'Submit New',
        'form': form,
      })


def init_added_variant(form_class, initial, issue, revision=False):
    for key in list(initial):
        if key.startswith('_'):
            initial.pop(key)
    if issue.brand_emblem:
        initial['brand_emblem'] = issue.brand_emblem.all()
    if issue.indicia_printer:
        initial['indicia_printer'] = issue.indicia_printer.all()
    if issue.indicia_publisher:
        initial['indicia_publisher'] = issue.indicia_publisher.id
    initial['variant_name'] = ''
    if revision:
        issue = issue.issue
    if issue.variant_set.filter(deleted=False).count():
        initial['after'] = issue.variant_set.filter(deleted=False)\
                                            .latest('sort_code').id
    form = form_class(initial=initial)
    return form


def _save_add_form_comment(request, form, revision, changeset):
    """
    Store the comment of an add form, for adds which do not go directly to
    the submission with the comment.
    """
    comments = form.cleaned_data.get('comments')
    if comments:
        revision.comments.create(commenter=request.user,
                                 changeset=changeset,
                                 text=comments,
                                 old_state=changeset.state,
                                 new_state=changeset.state)


@permission_required('indexer.can_reserve')
def add_issue(request, series_id, sort_after=None, variant_of=None,
              variant_cover=None, edit_with_base=False):
    """
    Add a new issue to a series with optional variant handling.
    This view handles the creation of new issues, including base issues and
    variant issues. It manages the complete workflow from form display through
    validation to changeset creation.

    Args:
        series_id: The ID of the series to which the issue will be added
        sort_after: Optional; issue after which this issue should be sorted
        variant_of: Optional; base issue if this is a variant issue
        variant_cover: Optional; cover associated with the variant
        edit_with_base: Boolean flag indicating if editing alongside base issue

    Returns:
        HttpResponse: On GET requests or invalid forms, displays the issue
                        addition form. On successful POST with variant_of and
                        edit_with_base, redirects to reserve the base issue or
                        cover. On successful POST for base issues, redirects to
                        either issue comparison (if copying from predecessor)
                        or submission. Returns error page if user has reached
                        change limit or series is deleted.

    Raises:
        Http404: If the series with the given series_id does not exist.

    Notes:
        - Checks if user can reserve another change before proceeding.
        - Handles cancellation by redirecting to appropriate pages.
        - Validates series is not deleted or pending deletion.
        - Creates formsets for credits, publisher codes, and external links.
        - For variants, initializes form with base issue data.
        - Creates changeset and issue revision on successful form submission.
    """

    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if 'cancel' in request.POST:
        if variant_of:
            return HttpResponseRedirect(urlresolvers.reverse(
              'show_issue',
              kwargs={'issue_id': variant_of.id}))
        else:
            return HttpResponseRedirect(urlresolvers.reverse(
              'show_series',
              kwargs={'series_id': series_id}))

    series = get_object_or_404(Series, id=series_id)
    if series.deleted or series.pending_deletion():
        return render_error(
          request, 'Cannot add an issue '
          'since "%s" is deleted or pending deletion.' % series)

    form_class = get_revision_form(model_name='issue',
                                   series=series,
                                   publisher=series.publisher,
                                   variant_of=variant_of,
                                   user=request.user,
                                   edit_with_base=edit_with_base)
    credits_formset = IssueRevisionFormSet(request.POST or None)
    if series.has_publisher_code_number:
        code_number_formset = PublisherCodeNumberFormSet(request.POST or None)
    else:
        code_number_formset = None
    external_link_formset = ExternalLinkRevisionFormSet(request.POST or None)

    if request.method != 'POST':
        if variant_of:
            initial = dict(variant_of.__dict__)
            form = init_added_variant(form_class, initial, variant_of)
            credits = variant_of.active_credits.exclude(deleted=True)
            if credits:
                credits_formset = get_issue_revision_form_set_extra(
                  extra=credits.count()+1)(initial=credits.values(
                                           *credits[0].revisions.first()
                                           ._field_list()))
        else:
            initial = {}
            reversed_issues = series.active_issues().order_by('-sort_code')
            if reversed_issues.count():
                initial['after'] = reversed_issues[0].id
            form = form_class(initial=initial)
        return _display_add_issue_form(request, series, form,
                                       credits_formset, code_number_formset,
                                       external_link_formset,
                                       variant_of, variant_cover)

    form = form_class(request.POST)
    if not form.is_valid() or not credits_formset.is_valid() \
       or not external_link_formset.is_valid() \
       or (code_number_formset and not code_number_formset.is_valid()):
        return _display_add_issue_form(request, series, form,
                                       credits_formset, code_number_formset,
                                       external_link_formset,
                                       variant_of, variant_cover)

    if variant_of and edit_with_base:
        kwargs = {'request': request,
                  'variant_of': variant_of,
                  'form': form}
        if variant_cover:
            return reserve(request, variant_cover.id, 'cover',
                           callback=add_variant_issuerevision,
                           callback_args=kwargs)
        return reserve(request, variant_of.id, 'issue',
                       callback=add_variant_issuerevision,
                       callback_args=kwargs)

    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['issue_add'])
    changeset.save()
    revision = form.save(commit=False)
    revision.save_added_revision(changeset=changeset,
                                 series=series,
                                 variant_of=variant_of)
    form.save_m2m()
    extra_forms = {'credits_formset': credits_formset,
                   'code_number_formset': code_number_formset,
                   'external_link_formset': external_link_formset}
    revision.process_extra_forms(extra_forms)

    if variant_of:
        _save_add_form_comment(request, form, revision, changeset)
        return edit(request, changeset.id)
    if 'copy_from_predecessor' in request.POST and revision.after:
        issue = revision.after
        if issue.variant_of:
            issue = issue.variant_of
        return HttpResponseRedirect(urlresolvers.reverse(
          'compare_issues_copy',
          kwargs={'issue_id': issue.id,
                  'issue_revision_id': revision.id}))

    return submit(request, changeset.id)


def add_variant_to_issue_revision(request, changeset_id, issue_revision_id):
    """
    Add a variant issue to an existing issue revision within a changeset.
    This view allows the changeset owner to add a variant of an issue to their
    existing issue revision. The variant inherits initial data from the base
    issue revision and can be customized with its own credits, publisher codes,
    and external links.

    Args:
        changeset_id: The ID of the changeset to add the variant to.
        issue_revision_id: The ID of the base issue revision that the variant
            will be associated with.

    Returns:
        HttpResponse: On GET, displays the add variant form with formsets for
            credits, publisher codes, and external links.
        HttpResponseRedirect: On successful POST, redirects to the changeset
            edit page. On cancel, redirects to the changeset edit page.
        HttpResponse: On validation error, redisplays the form with errors.

    Raises:
        Http404: If the changeset does not exist.

    Notes:
        - Variants cannot be added to changesets of type 'variant_add' or
          'two_issues'.
        - The changeset type is updated to 'variant_add' upon successful
          variant creation.
    """

    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may add variants.')
    if changeset.change_type in [CTYPES['variant_add'], CTYPES['two_issues']]:
        return render_error(
          request, 'You cannot add a variant to this changeset.')
    issue_revision = changeset.issuerevisions.get(id=issue_revision_id)
    series = issue_revision.series

    form_class = get_revision_form(model_name='issue',
                                   series=series,
                                   publisher=issue_revision.series.publisher,
                                   variant_of=issue_revision.issue,
                                   user=request.user)
    credits_formset = IssueRevisionFormSet(request.POST or None)
    if series.has_publisher_code_number:
        code_number_formset = PublisherCodeNumberFormSet(request.POST or None)
    else:
        code_number_formset = None
    external_link_formset = ExternalLinkRevisionFormSet(request.POST or None)

    if request.method != 'POST':
        initial = dict(issue_revision.__dict__)
        form = init_added_variant(form_class, initial, issue_revision,
                                  revision=True)
        credits = issue_revision.issue_credit_revisions.exclude(deleted=True)
        if credits:
            credits_formset = get_issue_revision_form_set_extra(
              extra=credits.count() + 1)(initial=credits.values(
                                         *credits[0]._field_list()))
        return _display_add_issue_form(request, series, form, credits_formset,
                                       code_number_formset,
                                       external_link_formset, None, None,
                                       issue_revision=issue_revision)

    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit',
          kwargs={'id': changeset_id}))

    form = form_class(request.POST)
    if not form.is_valid() or not credits_formset.is_valid() \
       or not external_link_formset.is_valid() \
       or (code_number_formset and not code_number_formset.is_valid()):
        return _display_add_issue_form(request, series, form, credits_formset,
                                       code_number_formset,
                                       external_link_formset, None, None,
                                       issue_revision=issue_revision)

    variant_revision = form.save(commit=False)
    variant_revision.save_added_revision(changeset=changeset,
                                         series=issue_revision.series,
                                         variant_of=issue_revision.issue)
    form.save_m2m()
    extra_forms = {'credits_formset': credits_formset,
                   'code_number_formset': code_number_formset,
                   'external_link_formset': external_link_formset}
    variant_revision.process_extra_forms(extra_forms)
    _save_add_form_comment(request, form, variant_revision, changeset)
    changeset.change_type = CTYPES['variant_add']
    changeset.save()

    return HttpResponseRedirect(urlresolvers.reverse(
      'edit',
      kwargs={'id': changeset_id}))


def add_variant_issuerevision(changeset, revision, variant_of, form,
                              request):
    """
    Add a variant issue revision to a changeset.

    This function creates a new variant issue revision and associates it with
    the provided changeset. If the changeset is for a cover, it first reserves
    the original issue. The function then processes the form data, saves the
    issue revision, and handles related formsets for credits, publisher code
    numbers, and external links.

    Args:
        changeset: The changeset object to which the variant will be added.
        revision: The revision object (used when converting from cover).
        variant_of: The issue object that this variant is based on.
        form: The form containing the variant issue data.
        request: The HTTP request object containing POST data for formsets.
    Returns:
        bool: True if the variant was successfully added, False if the
                reservation failed (when processing a cover changeset).
    Side Effects:
        - Modifies the changeset's change_type to CTYPES['variant_add'].
        - Creates and saves an issue revision for the variant.
        - May create an issue reservation if the changeset is for a cover.
        - Processes and saves related formsets (credits, code numbers,
            external links).
    """

    issuerevision = form.save(commit=False)

    if changeset.change_type == CTYPES['cover']:
        # via create variant for cover
        issue = revision.issue

        # create issue revision for the issue of the cover
        if not _do_reserve(changeset.indexer, issue, 'issue',
                           changeset=changeset):
            return False

    changeset.change_type = CTYPES['variant_add']
    changeset.save()

    # save issue revision for the new variant record
    issuerevision.save_added_revision(changeset=changeset,
                                      series=variant_of.series,
                                      variant_of=variant_of)
    form.save_m2m()
    credits_formset = IssueRevisionFormSet(request.POST or None)
    if variant_of.series.has_publisher_code_number:
        code_number_formset = PublisherCodeNumberFormSet(request.POST or None)
    else:
        code_number_formset = None
    external_link_formset = ExternalLinkRevisionFormSet(request.POST or None)
    extra_forms = {'credits_formset': credits_formset,
                   'code_number_formset': code_number_formset,
                   'external_link_formset': external_link_formset}
    issuerevision.process_extra_forms(extra_forms)
    _save_add_form_comment(request, form, issuerevision, changeset)

    return True


@permission_required('indexer.can_reserve')
def add_variant_issue(request, issue_id, cover_id=None, edit_with_base=False):
    """
    Add a variant issue based on an existing issue.

    This view handles the creation of a variant issue by delegating to the
    add_issue function with variant-specific parameters. It validates that if
    a cover is provided, it corresponds to the selected issue.

    Args:
        issue_id: The ID of the base issue that this variant is based on.
        cover_id: Optional ID of a cover image to associate with the variant
                  issue. If provided, cover must be from the base issue.
        edit_with_base: Boolean flag indicating whether to edit the variant
                        in a changeset with the base issue. Defaults to False.

    Returns:
        HttpResponse: Either redirects to the add_issue view with appropriate
                      variant parameters, or returns an error response if the
                      cover doesn't correspond to the issue.

    Raises:
        Http404: If the issue or cover with the given ID does not exist.
    """
    if cover_id:
        cover = get_object_or_404(Cover, id=cover_id)
        if cover.issue.id != int(issue_id):
            return render_error(
              request, 'Selected cover does not correspond to selected issue.')
    else:
        cover = None
    issue = get_object_or_404(Issue, id=issue_id)

    if 'edit_with_base' in request.POST or edit_with_base:
        return add_issue(request, issue.series.id, variant_of=issue,
                         variant_cover=cover, edit_with_base=True)
    else:
        return add_issue(request, issue.series.id, variant_of=issue,
                         variant_cover=cover)


def _display_add_issue_form(request, series, form, credits_formset,
                            code_number_formset, external_link_formset,
                            variant_of, variant_cover, issue_revision=None):
    action_label = 'Submit New'
    alternative_action = None
    alternative_label = None

    if variant_of:
        kwargs = {
            'issue_id': variant_of.id,
        }
        if variant_cover:
            kwargs['cover_id'] = variant_cover.id
            action_label = 'Save New'
            object_name = 'Variant Issue'
            extra_adding_info = 'of %s and edit both' % variant_of
        else:
            alternative_action = 'edit_with_base'
            alternative_label = 'Save New Variant Issue For *%s* And Edit ' \
                                'Both' % variant_of
            object_name = 'Variant Issue'
            extra_adding_info = 'of %s' % variant_of

        url = urlresolvers.reverse('add_variant_issue', kwargs=kwargs)
    elif issue_revision:
        kwargs = {
            'issue_revision_id': issue_revision.id,
            'changeset_id': issue_revision.changeset.id,
        }
        action_label = 'Save New'
        url = urlresolvers.reverse('add_variant_to_issue_revision',
                                   kwargs=kwargs)
        object_name = 'Variant Issue'
        extra_adding_info = 'of %s' % issue_revision
    else:
        kwargs = {
            'series_id': series.id,
        }
        url = urlresolvers.reverse('add_issue', kwargs=kwargs)
        object_name = 'Issue'
        extra_adding_info = 'to %s' % series
        alternative_action = 'copy_from_predecessor'
        alternative_label = 'Submit New Issue And Copy From Predecessor'

    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': object_name,
        'object_url': url,
        'extra_adding_info': extra_adding_info,
        'action_label': action_label,
        'form': form,
        'credits_formset': credits_formset,
        'code_number_formset': code_number_formset,
        'external_link_formset': external_link_formset,
        'alternative_action': alternative_action,
        'alternative_label': alternative_label,
      })


@permission_required('indexer.can_reserve')
def add_issues(request, series_id, method=None):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    issue_annotated = Changeset.objects.annotate(
      issue_revision_count=Count('issuerevisions'))
    issue_adds = issue_annotated.filter(issue_revision_count__gte=1) \
                                .filter(issuerevisions__issue=None) \
                                .filter(issuerevisions__series__id=series_id) \
                                .filter(state__in=states.ACTIVE)
    series = get_object_or_404(Series, id=series_id)
    if series.deleted or series.pending_deletion():
        return render_error(
          request, 'Cannot add issues '
          'since "%s" is deleted or pending deletion.' % series)

    if method is None:
        return oi_render(request, 'oi/edit/add_issues.html',
                         {'series': series,
                          'issue_adds': issue_adds})

    form_class = get_bulk_issue_revision_form(series=series, method=method,
                                              user=request.user)
    credits_formset = IssueRevisionFormSet(request.POST or None)

    if request.method != 'POST':
        reversed_issues = series.active_issues().order_by('-sort_code')
        initial = {}
        if reversed_issues.count():
            initial['after'] = reversed_issues[0].id
        form = form_class(initial=initial)
        return _display_bulk_issue_form(request, series, form,
                                        credits_formset, method)

    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'show_series',
          kwargs={'series_id': series_id}))

    form = form_class(request.POST)
    if not form.is_valid() or not credits_formset.is_valid():
        return _display_bulk_issue_form(request, series, form,
                                        credits_formset, method)

    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['issue_add'])
    changeset.save()
    if method == 'number':
        new_issues = _build_whole_numbered_issues(series, form, changeset)
    elif method == 'volume':
        new_issues = _build_per_volume_issues(series, form, changeset)
    elif method == 'year':
        new_issues = _build_per_year_issues(series, form, changeset)
    elif method == 'year_volume':
        new_issues = _build_per_year_volume_issues(series, form, changeset)
    else:
        return render_error(
          request, 'Unknown method for generating issues: %s' % method)

    # "after" for the rest of the issues gets set when they are all
    # committed to display.
    new_issues[0].after = form.cleaned_data['after']

    # Process editor credits from the formset - these will be cloned
    # to all issues
    credit_revisions_data = []
    for credit_form in credits_formset:
        if (credit_form.cleaned_data and
                not credit_form.cleaned_data.get('DELETE', False)):
            # Skip empty forms
            if ('creator' in credit_form.cleaned_data and
                    credit_form.cleaned_data['creator']):
                credit_revisions_data.append(credit_form.cleaned_data)

    for revision in new_issues:
        revision.save_added_revision(changeset=changeset, series=series)
        if form.cleaned_data['brand_emblem']:
            revision.brand_emblem.set(form.cleaned_data['brand_emblem'].all())
        if form.cleaned_data['indicia_printer']:
            revision.indicia_printer.set(form.cleaned_data['indicia_printer']
                                             .all())
        # Clone editor credits to each issue
        for credit_data in credit_revisions_data:
            credit = IssueCreditRevision(
                issue_revision=revision,
                creator=credit_data['creator'],
                credit_type=credit_data['credit_type'],
                is_credited=credit_data.get('is_credited', False),
                credited_as=credit_data.get('credited_as', ''),
                uncertain=credit_data.get('uncertain', False),
                credit_name=credit_data.get('credit_name', ''),
                is_sourced=credit_data.get('is_sourced', False),
                sourced_by=credit_data.get('sourced_by', ''),
                changeset=changeset
            )
            credit.save()
    return submit(request, changeset.id)


def _build_whole_numbered_issues(series, form, changeset):
    issue_revisions = []
    cd = form.cleaned_data
    first_number = cd['first_number']
    increment = 0
    for number in range(first_number, first_number + cd['number_of_issues']):
        issue_revisions.append(_build_issue(
          form,
          revision_sort_code=increment,
          number=number,
          volume=cd['volume'],
          no_volume=cd['no_volume'],
          display_volume_with_number=cd['display_volume_with_number']))
        increment += 1
    return issue_revisions


def _build_per_volume_issues(series, form, changeset):
    issue_revisions = []
    cd = form.cleaned_data
    first_number = cd['first_number']
    num_issues = cd['number_of_issues']
    per_volume = cd['issues_per_volume']
    current_volume = cd['first_volume']
    for increment in range(0, num_issues):
        current_number = (first_number + increment) % per_volume
        if current_number == 0:
            current_number = per_volume
        elif increment > 0 and current_number == 1:
            current_volume += 1
        issue_revisions.append(_build_issue(
          form,
          revision_sort_code=increment,
          number=current_number,
          volume=current_volume,
          no_volume=False,
          display_volume_with_number=True))
    return issue_revisions


def _build_per_year_issues(series, form, changeset):
    issue_revisions = []
    cd = form.cleaned_data
    first_number = cd['first_number']
    num_issues = cd['number_of_issues']
    per_year = cd['issues_per_year']
    current_year = cd['first_year']
    for increment in range(0, num_issues):
        current_number = (first_number + increment) % per_year
        if current_number == 0:
            current_number = per_year
        elif increment > 0 and current_number == 1:
            current_year += 1
        issue_revisions.append(_build_issue(
          form,
          revision_sort_code=increment,
          number='%d/%d' % (current_number, current_year),
          volume=cd['volume'],
          no_volume=cd['no_volume'],
          display_volume_with_number=cd['display_volume_with_number']))
    return issue_revisions


def _build_per_year_volume_issues(series, form, changeset):
    issue_revisions = []
    cd = form.cleaned_data
    first_number = cd['first_number']
    num_issues = cd['number_of_issues']
    per_cycle = cd['issues_per_cycle']
    current_year = cd['first_year']
    current_volume = cd['first_volume']
    for increment in range(0, num_issues):
        current_number = (first_number + increment) % per_cycle
        if current_number == 0:
            current_number = per_cycle
        elif increment > 0 and current_number == 1:
            current_year += 1
            current_volume += 1
        issue_revisions.append(_build_issue(
          form,
          revision_sort_code=increment,
          number='%d/%d' % (current_number, current_year),
          volume=current_volume,
          no_volume=False,
          display_volume_with_number=cd['display_volume_with_number']))
    return issue_revisions


def _build_issue(form, revision_sort_code, number,
                 volume, no_volume, display_volume_with_number):
    cd = form.cleaned_data
    # Don't specify series and changeset as save_added_revision handles that.
    return IssueRevision(
      number=number,
      volume=volume,
      no_volume=no_volume,
      display_volume_with_number=display_volume_with_number,
      indicia_publisher=cd['indicia_publisher'],
      indicia_pub_not_printed=cd['indicia_pub_not_printed'],
      no_brand=cd['no_brand'],
      indicia_frequency=cd['indicia_frequency'],
      no_indicia_frequency=cd['no_indicia_frequency'],
      price=cd['price'],
      page_count=cd['page_count'],
      page_count_uncertain=cd['page_count_uncertain'],
      editing=cd['editing'],
      no_editing=cd['no_editing'],
      no_isbn=cd['no_isbn'],
      no_barcode=cd['no_barcode'],
      rating=cd['rating'],
      no_rating=cd['no_rating'],
      revision_sort_code=revision_sort_code)


def _display_bulk_issue_form(request, series, form, credits_formset,
                             method=None):
    kwargs = {
        'series_id': series.id,
    }
    url_name = 'add_issues'
    if method is not None:
        kwargs['method'] = method
        url_name = 'add_multiple_issues'
    url = urlresolvers.reverse(url_name, kwargs=kwargs)
    extra_adding_info = 'to %s' % series
    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': 'Issues',
        'object_url': url,
        'extra_adding_info': extra_adding_info,
        'action_label': 'Submit new',
        'form': form,
        'credits_formset': credits_formset,
      })


@permission_required('indexer.can_reserve')
def compare_issues_copy(request, issue_revision_id, issue_id):
    revision = get_object_or_404(IssueRevision, id=issue_revision_id)
    issue = get_object_or_404(Issue, id=issue_id)
    compare_revision = issue.revisions.filter(
      changeset__state=5,
      next_revision=None) | issue.revisions.filter(
      changeset__state=5,
      next_revision__changeset__state__lt=5)
    compare_revision = compare_revision.get()
    if request.method != 'POST':
        revision.compare_changes(compare_revision=compare_revision)
        field_list = revision.field_list()
        if 'after' in field_list:
            field_list.remove('after')
        field_list.remove('number')
        return oi_render(
          request, 'oi/edit/compare_and_copy.html',
          {
           'prev_rev': compare_revision,
           'revision': revision,
           'field_list': field_list
          }
        )
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': revision.changeset_id}))

    selected_fields = request.POST.getlist('field_to_copy')
    fields_to_copy = revision._get_single_value_fields().copy()
    fields_to_copy.update(revision._get_meta_fields())
    fields_to_set = revision._get_multi_value_fields()
    for field in selected_fields:
        # single value fields
        if field in fields_to_copy:
            setattr(revision, field, getattr(compare_revision, field))
        # m2m fields
        if field in fields_to_set:
            getattr(revision, field).clear()
            getattr(revision, field).add(*list(getattr(compare_revision,
                                                       field).all()))
    if 'year_on_sale' in selected_fields:
        revision.year_on_sale = compare_revision.year_on_sale
    if 'month_on_sale' in selected_fields:
        revision.month_on_sale = compare_revision.month_on_sale
    if 'day_on_sale' in selected_fields:
        revision.day_on_sale = compare_revision.day_on_sale
    revision.save()

    if 'editing' in selected_fields:
        credits = compare_revision.issue_credit_revisions.exclude(deleted=True)
        existing_credits = revision.issue_credit_revisions\
                                   .exclude(deleted=True)
        for credit in credits:
            q_vals = {}
            for field in credit._get_single_value_fields():
                q_vals[field] = getattr(credit, field)
            credit_revision = revision.issue_credit_revisions.filter(
                                       Q(**q_vals), deleted=False)
            if credit_revision:
                existing_credits = existing_credits.exclude(
                  id=credit_revision[0].id)
            else:
                new_credit = IssueCreditRevision.clone(
                  credit, revision.changeset,
                  fork=True, issue_revision=revision)
                existing_credits = existing_credits.exclude(
                  id=new_credit.id)

        for existing_credit in existing_credits:
            if existing_credit.issue_credit:
                existing_credit.deleted = True
                existing_credit.save()
            else:
                existing_credit.delete()

    return HttpResponseRedirect(
        urlresolvers.reverse('edit_revision',
                             kwargs={'model_name': 'issue',
                                     'id': revision.id}))


@permission_required('indexer.can_reserve')
def add_generic(request, model_name,
                object_url='', object_name=None,
                initial={}, cancel='', save_kwargs={},
                extra_forms=None):
    """
    Add a new object through the Online Indexer interface.

    This view handles the creation of new objects through a
    revision/changeset workflow.

    It requires the user to have the 'indexer.can_reserve' permission and
    checks if the user can reserve another item.

    Args:
        request (HttpRequest): The HTTP request object.
        model_name (str): The name of the model being added (e.g.,
                          'publisher', 'feature').
        object_url (str, optional): The URL to redirect to for the form.
            Defaults to ''.
        object_name (str, optional): Display name for the object type.
            Defaults to None.
        initial (dict, optional): Initial data for the form. Defaults to {}.
        cancel (str, optional): URL to redirect to on cancel. Defaults to ''.
        save_kwargs (dict, optional): Additional keyword arguments to pass to
            the save_added_revision method. Defaults to {}.
        extra_forms (dict, optional): Extra forms/formsets to validate and
            process, keyed by template context name. Values are form/formset
            classes (instantiated with POST data). Defaults to None.

    Returns:
        HttpResponse:
            - If user has reached change limit: error page
            - If form is cancelled: redirect to cancel URL or add page
            - If form is valid: redirect to submit page for the created
              changeset
            - If form is invalid or GET request: renders the add form template

    Notes:
        - Creates a new Changeset with OPEN state when form is valid
        - Uses get_revision_form to dynamically get the appropriate form class
        - Optionally validates and processes extra forms/formsets
        - Object name and URL are auto-generated if not provided
    """
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if extra_forms is None:
        extra_forms = {}

    if request.method == 'POST' and 'cancel' in request.POST:
        if cancel:
            return HttpResponseRedirect(cancel)
        return HttpResponseRedirect(urlresolvers.reverse('add'))

    form = get_revision_form(model_name=model_name,
                             user=request.user)(request.POST or None,
                                                initial=initial)

    instantiated_extra_forms = {}
    for extra_form_name, extra_form in extra_forms.items():
        instantiated_extra_forms[extra_form_name] = extra_form(
          request.POST or None)

    valid = form.is_valid()
    for extra_form in instantiated_extra_forms.values():
        valid = extra_form.is_valid() and valid

    if valid:
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES[model_name])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset, **save_kwargs)
        if instantiated_extra_forms:
            revision.process_extra_forms(instantiated_extra_forms)
        return submit(request, changeset.id)
    else:
        if not object_name:
            object_name = DISPLAY_CLASSES[model_name].__name__
        if not object_url:
            object_url = urlresolvers.reverse('add_%s' % model_name)

        context = {
          'object_name': object_name,
          'object_url': object_url,
          'action_label': 'Submit New',
          'form': form,
        }
        context.update(instantiated_extra_forms)

        return oi_render(
          request, 'oi/edit/add_frame.html',
          context)


def add_feature(request):
    feature_names_formset = FeatureRevisionFormSet
    external_link_formset = ExternalLinkRevisionFormSet

    return add_generic(request, 'feature',
                       extra_forms={'feature_names_formset':
                                    feature_names_formset,
                                    'external_link_formset':
                                    external_link_formset})


@permission_required('indexer.can_reserve')
def add_feature_logo(request, feature_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    feature = get_object_or_404(Feature, id=feature_id, deleted=False)

    if feature.pending_deletion():
        return render_error(
          request,
          'Cannot add a feature logo since "%s" is pending deletion.'
          % feature)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'show_feature', kwargs={'feature_id': feature_id}))

    initial = {'feature': feature}
    form = get_feature_logo_revision_form(
      user=request.user)(request.POST or None,
                         request.FILES or None,
                         initial=initial)

    if form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['feature_logo'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset)
        form.save_m2m()
        # TODO make generic
        if revision.image_revision:
            revision.image_revision.changeset = changeset
            revision.image_revision.object_id = revision.id
            revision.image_revision.content_type = ContentType\
                                   .objects.get_for_model(revision)
            revision.image_revision.save()

        return submit(request, changeset.id)

    object_name = 'Feature Logo'
    object_url = urlresolvers.reverse('add_feature_logo',
                                      kwargs={'feature_id': feature.id})

    return oi_render(
      request, 'oi/edit/add_frame.html',
      {
        'object_name': object_name,
        'object_url': object_url,
        'action_label': 'Submit new',
        'form': form,
      })


@permission_required('indexer.can_reserve')
def add_feature_relation(request, feature_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    feature = get_object_or_404(Feature, id=feature_id, deleted=False)

    if feature.pending_deletion():
        return render_error(request, 'Cannot add Relation for '
                                     'feature "%s" since the record is '
                                     'pending deletion.' % feature)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
                'show_feature', kwargs={'feature_id': feature_id}))

    initial = {}
    initial['from_feature'] = feature
    relation_form = get_feature_relation_revision_form(
      user=request.user)(request.POST or None, initial=initial)

    if relation_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['feature_relation'])
        changeset.save()

        revision = relation_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, feature=feature)
        revision.save()

        return submit(request, changeset.id)

    context = {'form': relation_form,
               'object_name': 'Relation with Feature',
               'object_url': urlresolvers.reverse('add_feature_relation',
                                                  kwargs={'feature_id':
                                                          feature_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


def add_story_arc(request):
    return add_generic(request, 'story_arc')


@permission_required('indexer.can_reserve')
def add_story_arc_relation(request, story_arc_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    story_arc = get_object_or_404(StoryArc, id=story_arc_id, deleted=False)

    if story_arc.pending_deletion():
        return render_error(request, 'Cannot add Relation for '
                                     'story arc "%s" since the record is '
                                     'pending deletion.' % story_arc)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
                'show_story_arc', kwargs={'story_arc_id': story_arc_id}))

    initial = {}
    initial['from_story_arc'] = story_arc
    relation_form = get_story_arc_relation_revision_form(
      user=request.user)(request.POST or None, initial=initial)

    if relation_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['story_arc_relation'])
        changeset.save()

        revision = relation_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, story_arc=story_arc)
        revision.save()

        return submit(request, changeset.id)

    context = {'form': relation_form,
               'object_name': 'Relation with Story Arc',
               'object_url': urlresolvers.reverse('add_story_arc_relation',
                                                  kwargs={'story_arc_id':
                                                          story_arc_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


def add_universe(request):
    return add_generic(request, 'universe')


# TODO: add extra_forms to add_generic
# could work with extra_forms_name and extra_form in call to it
# needs also changes in add_frame-template
# compare the following with add_generic


@permission_required('indexer.can_reserve')
def add_character(request):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse('add'))

    form = get_revision_form(model_name='character',
                             user=request.user)(request.POST or None)
    character_names_formset = CharacterRevisionFormSet(request.POST or None)
    external_link_formset = ExternalLinkRevisionFormSet(request.POST or None)

    if not form.is_valid() or not character_names_formset.is_valid()\
       or not external_link_formset.is_valid():
        return oi_render(
          request, 'oi/edit/add_frame.html',
          {
            'object_name': 'Character',
            'object_url': urlresolvers.reverse('add_character'),
            'action_label': 'Submit new',
            'form': form,
            'character_names_formset': character_names_formset,
            'external_link_formset': external_link_formset,
          })
    else:
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['character'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset)
        extra_forms = {'character_names_formset': character_names_formset,
                       'external_link_formset': external_link_formset}
        revision.process_extra_forms(extra_forms)
        return submit(request, changeset.id)


@permission_required('indexer.can_reserve')
def add_character_relation(request, character_id):
    character = get_object_or_404(Character, id=character_id, deleted=False)

    if character.pending_deletion():
        return render_error(request, 'Cannot add Relation for '
                                     'character "%s" since the record is '
                                     'pending deletion.' % character)

    initial = {}
    initial['from_character'] = character_id
    initial['language_code'] = character.language.code

    cancel = urlresolvers.reverse('show_character',
                                  kwargs={'character_id': character_id})
    object_url = urlresolvers.reverse('add_character_relation',
                                      kwargs={'character_id': character_id})
    return add_generic(request,
                       'character_relation',
                       initial=initial,
                       object_url=object_url,
                       object_name='Relation with Character',
                       cancel=cancel)


def add_group(request):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse('add'))

    form = get_revision_form(model_name='group',
                             user=request.user)(request.POST or None)
    group_names_formset = GroupRevisionFormSet(request.POST or None)

    if not form.is_valid() or not group_names_formset.is_valid():
        return oi_render(
          request, 'oi/edit/add_frame.html',
          {
            'object_name': 'Group',
            'object_url': urlresolvers.reverse('add_group'),
            'action_label': 'Submit new',
            'form': form,
            'group_names_formset': group_names_formset,
          })
    else:
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['group'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset)
        extra_forms = {'group_names_formset': group_names_formset}
        revision.process_extra_forms(extra_forms)
        return submit(request, changeset.id)


@permission_required('indexer.can_reserve')
def add_group_relation(request, group_id):
    group = get_object_or_404(Group, id=group_id, deleted=False)

    if group.pending_deletion():
        return render_error(request, 'Cannot add Relation for '
                                     'group "%s" since the record is '
                                     'pending deletion.' % group)

    initial = {}
    initial['from_group'] = group_id
    initial['language_code'] = group.language.code

    cancel = urlresolvers.reverse('show_group',
                                  kwargs={'group_id': group_id})
    object_url = urlresolvers.reverse('add_group_relation',
                                      kwargs={'group_id': group_id})
    return add_generic(request,
                       'group_relation',
                       initial=initial,
                       object_url=object_url,
                       object_name='Relation with Character',
                       cancel=cancel)


@permission_required('indexer.can_reserve')
def add_group_membership(request, character_id):
    character = get_object_or_404(Character, id=character_id, deleted=False)

    if character.pending_deletion():
        return render_error(request, 'Cannot add Group Membership '
                                     'since character"%s" is deleted or '
                                     'pending deletion.' % character)

    initial = {}
    initial['character'] = character.id
    initial['language_code'] = character.language.code

    cancel = urlresolvers.reverse('show_character',
                                  kwargs={'character_id': character_id})
    object_url = urlresolvers.reverse('add_group_membership',
                                      kwargs={'character_id': character_id})
    return add_generic(request,
                       'group_membership',
                       initial=initial,
                       object_url=object_url,
                       object_name='Group Membership for a Character',
                       cancel=cancel)


@permission_required('indexer.can_reserve')
def add_group_member(request, group_id):
    group = get_object_or_404(Group, id=group_id, deleted=False)

    if group.pending_deletion():
        return render_error(request, 'Cannot add Members '
                                     'since group "%s" is deleted or '
                                     'pending deletion.' % group)

    initial = {}
    initial['group'] = group_id
    initial['language_code'] = group.language.code
    cancel = urlresolvers.reverse('show_group',
                                  kwargs={'group_id': group_id})
    object_url = urlresolvers.reverse('add_group_member',
                                      kwargs={'group_id': group_id})
    return add_generic(request,
                       'group_membership',
                       initial=initial,
                       object_url=object_url,
                       object_name='a Member to a Group',
                       cancel=cancel)


@permission_required('indexer.can_reserve')
def add_story(request, issue_revision_id, changeset_id):
    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may add stories.')
    # check if this is a request to add a copy of a sequence
    if 'copy' in request.GET or 'copy_cover' in request.GET:
        issue_revision = changeset.issuerevisions.get(id=issue_revision_id)
        seq = request.GET.get('added_sequence_number')
        initial = _get_initial_add_story_data(request, issue_revision, seq)
        if 'copy_cover' in request.GET:
            cover = True
        else:
            cover = False
        return copy_sequence(request, issue_revision_id,
                             sequence_number=initial['sequence_number'],
                             cover=cover)

    if request.method == 'POST' and 'cancel_return' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': changeset_id}))

    # Process add form if this is a POST.
    try:
        issue_revision = changeset.issuerevisions.get(id=issue_revision_id)
        issue = issue_revision.issue
        if issue_revision.variant_of and \
           issue_revision.active_stories().count():
            return render_error(
              request,
              'You cannot add more than one story to a variant issue.',
              redirect=False)

        initial = {}
        if request.method != 'POST':
            seq = ''
            if 'added_sequence_number' in request.GET:
                seq = request.GET['added_sequence_number']
            if seq == '':
                return render_error(
                  request,
                  'You must supply a sequence number for the new story.',
                  redirect=False)
            else:
                initial = _get_initial_add_story_data(request, issue_revision,
                                                      seq)
        form = get_story_revision_form(
          user=request.user,
          issue_revision=issue_revision)(request.POST or None,
                                         initial=initial)
        credits_formset = StoryRevisionFormSet(request.POST or None)
        characters_formset = StoryCharacterRevisionFormSet(
          request.POST or None)
        groups_formset = StoryGroupRevisionFormSet(
          request.POST or None)

        if not form.is_valid() or not credits_formset.is_valid() or \
           not characters_formset.is_valid() or \
           not groups_formset.is_valid():
            kwargs = {
                'issue_revision_id': issue_revision_id,
                'changeset_id': changeset_id,
            }
            url = urlresolvers.reverse('add_story', kwargs=kwargs)

            if hasattr(form, 'cleaned_data'):
                StoryRevision.extra_forms_errors(
                  request, form, {'credits_formset': credits_formset,
                                  'characters_formset': characters_formset,
                                  'groups_formset': groups_formset
                                  })

            return oi_render(
                request, 'oi/edit/add_frame.html',
                {
                    'object_name': 'Story',
                    'object_url': url,
                    'action_label': 'Save',
                    'form': form,
                    'settings': settings,
                    'credits_formset': credits_formset,
                    'characters_formset': characters_formset,
                    'groups_formset': groups_formset
                })

        revision = form.save(commit=False)
        stories = issue_revision.active_stories()
        _reorder_children(request, issue_revision, stories, 'sequence_number',
                          stories, commit=True, unique=False, skip=revision)

        revision.save_added_revision(changeset=changeset,
                                     issue=issue)
        revision.save()
        form.save_characters(revision)

        if form.cleaned_data['comments']:
            revision.comments.create(commenter=request.user,
                                     changeset=changeset,
                                     text=form.cleaned_data['comments'],
                                     old_state=changeset.state,
                                     new_state=changeset.state)

        extra_forms = {'credits_formset': credits_formset,
                       'characters_formset': characters_formset,
                       'groups_formset': groups_formset}
        revision.process_extra_forms(extra_forms)
        form.save_m2m()
        revision.post_form_save()

        if revision.feature_logo.count():
            # stories for variants in variant-add next to issue have issue
            if revision.issue:
                language = revision.issue.series.language
            else:
                language = revision.my_issue_revision. \
                    other_issue_revision.series.language
            for feature_logo in revision.feature_logo.all():
                if feature_logo.feature.get(language=language) not in \
                  revision.feature_object.all():
                    revision.feature_object.add(feature_logo.feature.
                                                get(language=language))

        if revision.source_class == Story \
           and revision.type.id == STORY_TYPES['about comics']:
            biblio_revision = BiblioEntryRevision(
              storyrevision_ptr=revision)
            biblio_revision.__dict__.update(revision.__dict__)
            biblio_revision.save()
            return HttpResponseRedirect(
              urlresolvers.reverse('edit_revision',
                                   kwargs={'model_name': 'biblio_entry',
                                           'id': biblio_revision.id}))
        if 'create_appearance_order' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'create_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 1}))
        if 'create_importance_order' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'create_character_order_revision',
              kwargs={'story_revision_id': revision.id, 'type_id': 2}))

        return HttpResponseRedirect(urlresolvers.reverse('edit',
                                    kwargs={'id': changeset.id}))

    except ViewTerminationError as vte:
        return vte.response

    except (IssueRevision.DoesNotExist, IssueRevision.MultipleObjectsReturned):
        return render_error(
          request,
          'Could not find issue revision for id ' + issue_revision_id)


def _get_initial_add_story_data(request, issue_revision, seq):
    # First, if we have an integer sequence number, make certain it's
    # not a duplicate as we can't tell if they meant above or below.
    # Since all sequence numbers in the database are integers,
    # if we have a non-int then we know it's not a dupe.
    try:
        seq_num = int(seq)
        if issue_revision.story_set.filter(sequence_number=seq_num)\
                                   .count():
            raise ViewTerminationError(render_error(
              request,
              "New stories must be added with a sequence number that "
              "is not already in use.  You may use a decimal number "
              "to insert a sequence between two existing sequences, "
              "or a negative number to insert before sequence zero.",
              redirect=False))

    except ValueError:
        try:
            float_num = float(seq)
        except ValueError:
            raise ViewTerminationError(render_error(
              request,
              "Sequence number must be a number.", redirect=False))

        # Now convert to the next int above the float.  If this
        # is a duplicate that's OK because we know that the user
        # intended the new sequence to go *before* the existing one.
        # int(float) truncates towards zero, hence adding 1 to positive
        # float values.
        if float_num > 0:
            float_num += 1
        seq_num = int(float_num)

    initial = {'no_editing': True}
    if seq_num == 0 and issue_revision.series.is_comics_publication:
        # Do not default other sequences, because if we do we
        # will get a lot of people leaving the default values
        # by accident.  Only sequence zero is predictable.
        initial['type'] = StoryType.objects.get(name='cover').id
        initial['no_script'] = True

    initial['sequence_number'] = seq_num
    return initial


@permission_required('indexer.can_reserve')
def copy_story_revision(request, issue_revision_id, changeset_id=None,
                        story_revision_id=None):
    if request.method != 'POST':
        changeset = get_object_or_404(Changeset, id=changeset_id)
        issue_revision = changeset.issuerevisions.get()
        if issue_revision.id != int(issue_revision_id):
            raise ViewTerminationError(render_error(
                                       request,
                                       'Error in accessing this routine.',
                                       redirect=False))
    else:
        issue_revision = IssueRevision.objects.get(id=issue_revision_id)
        changeset = issue_revision.changeset
    if request.user != changeset.indexer:
        raise ViewTerminationError(
          render_error(request,
                       'Only the reservation holder may add stories.',
                       redirect=False))
    if request.method != 'POST':
        # pick sequence to copy
        try:
            sequence_number = int(request.GET['copied_sequence_number'])
        except ValueError:
            raise ViewTerminationError(render_error(
                                    request,
                                    "Sequence number must be a number.",
                                    redirect=False))
        try:
            story_revision = changeset.storyrevisions.get(
              sequence_number=sequence_number)
        except StoryRevision.DoesNotExist:
            raise ViewTerminationError(render_error(
              request,
              "Sequence with this number does not exist.",
              redirect=False))
        story = PreviewStory.init(story_revision)
        return oi_render(request, 'oi/edit/confirm_copy_sequence.html',
                         {'issue_revision': issue_revision,
                          'story': story,
                          'story_revision': story_revision
                          })
    else:
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit', kwargs={'id': changeset.id}))
        story_revision = changeset.storyrevisions.get(id=story_revision_id)
        copy_credit_info = request.POST.get('copy_credit_info', False)
        copy_characters = request.POST.get('copy_characters', False)
        omit_details = request.POST.get('omit_story_details', False)
        rev = StoryRevision.clone_revision(story_revision, changeset,
                                           issue_revision=issue_revision,
                                           copy_credit_info=copy_credit_info,
                                           copy_characters=copy_characters,
                                           omit_story_details=omit_details)

        return HttpResponseRedirect(urlresolvers.reverse(
          'edit_revision', kwargs={'id': rev.id, 'model_name': 'story'}))


@permission_required('indexer.can_reserve')
def story_select_compare(request, story_revision_id):
    revision = get_object_or_404(StoryRevision, id=story_revision_id)
    if request.user != revision.changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    cached_stories = get_cached_stories(request)
    cached_covers = get_cached_covers(request)
    other_revisions = revision.changeset.storyrevisions.exclude(id=revision.id)
    return oi_render(
        request, 'oi/edit/select_story_for_copy.html',
        {'revision': revision, 'cached_stories': cached_stories,
         'cached_covers': cached_covers, 'other_revisions': other_revisions})


@permission_required('indexer.can_reserve')
def compare_stories_copy(request, story_revision_id, story_id=None,
                         other_revision_id=None):
    """
    Compare and copy story revision fields from another story or story
    revision.

    This view allows an indexer to compare their current story revision with
    either:
    - An approved story (via story_id)
    - Another story revision (via other_revision_id)

    The indexer can then selectively copy fields from the comparison source
    to their revision.

    Args:
        request: The HTTP request object
        story_revision_id: ID of the current story revision being edited
        story_id: Optional ID of an approved story to compare against
        other_revision_id: Optional ID of another story revision to compare
                           against

    Returns:
        - GET: Renders comparison page with fields that can be copied
        - POST with 'cancel': Redirects to changeset edit page
        - POST with field selections: Copies selected fields and redirects to
          revision edit page

    Raises:
        Http404: If the story revision, story, or other revision is not found

    Permission Required:
        indexer.can_reserve

    Notes:
        - Only the changeset indexer can access this page
        - Handles copying of:
            - Single-value fields
            - Multi-value (m2m) fields
            - Keywords (with special handling)
            - Story credits (with optional qualifier copying)
            - Characters and groups (with language-aware handling)
        - When copying characters/groups between different languages, attempts
          to find appropriate translations
        - Removes existing credits/characters/groups that weren't in the
          source when copying
    """
    revision = get_object_or_404(StoryRevision, id=story_revision_id)
    if request.user != revision.changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    if story_id:
        story = get_object_or_404(Story, id=story_id)
        compare_revision = story.revisions.filter(
          changeset__state=5,
          next_revision=None) | story.revisions.filter(
          changeset__state=5,
          next_revision__changeset__state__lt=5)
        compare_revision = compare_revision.get()
    if other_revision_id:
        compare_revision = get_object_or_404(StoryRevision,
                                             id=other_revision_id)
    if request.method != 'POST':
        revision.compare_changes(compare_revision=compare_revision)
        field_list = revision.field_list()
        field_list.remove('sequence_number')
        return oi_render(
          request, 'oi/edit/compare_and_copy.html',
          {
           'prev_rev': compare_revision,
           'revision': revision,
           'field_list': field_list,
           'is_story': True
          }
        )
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': revision.changeset_id}))

    selected_fields = request.POST.getlist('field_to_copy')
    keep_characters = 'keep_characters' in request.POST
    fields_to_copy = revision._get_single_value_fields().copy()
    fields_to_copy.update(revision._get_meta_fields())
    fields_to_set = revision._get_multi_value_fields()
    for field in selected_fields:
        # the text of the characters is kept like their records
        if field == 'characters' and keep_characters and revision.characters:
            continue
        # single value fields
        if field in fields_to_copy:
            setattr(revision, field, getattr(compare_revision, field))
        # m2m fields
        if field in fields_to_set:
            getattr(revision, field).clear()
            getattr(revision, field).add(*list(getattr(compare_revision,
                                                       field).all()))
        # special handling for keywords due to their different storage
        # in data_objects vs. revision
        if field == 'keywords':
            setattr(revision, field, getattr(compare_revision, field))
    revision.save()

    if 'copy_select_with_qualifiers' in request.POST:
        exclude = {'is_sourced', 'sourced_by'}
    else:
        exclude = {'is_credited', 'credited_as', 'is_signed', 'signed_as',
                   'signature', 'is_sourced', 'sourced_by', 'credit_name'}

    for credit_type in CREDIT_TYPES:
        if credit_type in selected_fields:
            credit_type_id = CREDIT_TYPES[credit_type]
            credits = compare_revision.story_credit_revisions\
                                      .filter(credit_type_id=credit_type_id)\
                                      .exclude(deleted=True)
            existing_credits = revision.story_credit_revisions\
                                       .filter(credit_type_id=credit_type_id)\
                                       .exclude(deleted=True)
            # following is similar to process_extra_forms
            for credit in credits:
                blank_values = credit._get_blank_values()
                q_vals = {}
                # match depends on copy_select_with_qualifiers
                for field in credit._get_single_value_fields():
                    if field in exclude:
                        q_vals[field] = blank_values[field]
                    else:
                        q_vals[field] = getattr(credit, field)
                credit_revision = revision.story_credit_revisions.filter(
                                        Q(**q_vals), deleted=False)
                if credit_revision:
                    existing_credits = existing_credits.exclude(
                      id=credit_revision[0].id)
                else:
                    new_credit = StoryCreditRevision.clone(
                      credit,
                      revision.changeset,
                      fork=True,
                      story_revision=revision,
                      exclude=exclude)
                    existing_credits = existing_credits.exclude(
                      id=new_credit.id)
            for existing_credit in existing_credits:
                if existing_credit.story_credit:
                    existing_credit.deleted = True
                    existing_credit.save()
                else:
                    existing_credit.delete()
    same_language = compare_revision.language == revision.language

    if 'characters' in selected_fields:
        characters = compare_revision.story_character_revisions\
                                     .exclude(deleted=True)
        existing_characters = revision.story_character_revisions\
                                      .exclude(deleted=True)
        kept = frozenset()
        if keep_characters:
            kept = frozenset(existing_characters.values_list(
              'character__character_id', 'universe_id'))
            existing_characters = existing_characters.none()

        for character in characters:
            if kept and (character.character.character_id,
                         character.universe_id) in kept:
                continue
            if same_language:
                q_vals = {}
                for field in character._get_single_value_fields():
                    q_vals[field] = getattr(character, field)
                character_revision = revision.story_character_revisions.filter(
                                        Q(**q_vals), deleted=False)
                if character_revision:
                    existing_characters = existing_characters.exclude(
                      id=character_revision[0].id)
                    character_revision[0].group_name.set(character.group_name
                                                                  .all())
                else:
                    new_character = StoryCharacterRevision.clone(
                      character,
                      revision.changeset,
                      fork=True,
                      story_revision=revision)
                    existing_characters = existing_characters.exclude(
                      id=new_character.id)
            else:
                new_character_revision = \
                  StoryCharacterRevision.copied_translation(character,
                                                            revision, kept)
                if new_character_revision:
                    existing_characters = existing_characters.exclude(
                      id=new_character_revision.id)

        for existing_character in existing_characters:
            if existing_character.story_character:
                existing_character.deleted = True
                existing_character.save()
            else:
                existing_character.delete()

        groups = compare_revision.story_group_revisions\
                                 .exclude(deleted=True)
        existing_groups = revision.story_group_revisions\
                                  .exclude(deleted=True)
        kept = frozenset()
        if keep_characters:
            kept = frozenset(existing_groups.values_list(
              'group_name__group_id', 'universe_id'))
            existing_groups = existing_groups.none()
        for group in groups:
            if kept and (group.group_name.group_id, group.universe_id) in kept:
                continue
            if same_language:
                q_vals = {}
                for field in group._get_single_value_fields():
                    q_vals[field] = getattr(group, field)
                group_revision = revision.story_group_revisions.filter(
                                          Q(**q_vals), deleted=False)
                if group_revision:
                    existing_groups = existing_groups.exclude(
                      id=group_revision[0].id)
                else:
                    new_group = StoryGroupRevision.clone(
                      group, revision.changeset, fork=True,
                      story_revision=revision)
                    existing_groups = existing_groups.exclude(
                      id=new_group.id)
            else:
                language = revision.language

                translations = group.group_name.group.translations(language)
                if translations.count() == 0 and \
                   group.group_name.group.translated_from():
                    translations = group.group_name.group.translated_from()\
                                                   .translations(language)
                if translations.count() == 1 and \
                   (translations.get().id, group.universe_id) not in kept:
                    group.group_name = translations.get().official_name()
                    new_group = StoryGroupRevision.clone(
                      group, revision.changeset, fork=True,
                      story_revision=revision)
                    existing_groups = existing_groups.exclude(
                      id=new_group.id)

        for existing_group in existing_groups:
            if existing_group.story_group:
                existing_group.deleted = True
                existing_group.save()
            else:
                existing_group.delete()

    return HttpResponseRedirect(
        urlresolvers.reverse('edit_revision',
                             kwargs={'model_name': 'story',
                                     'id': revision.id}))


@permission_required('indexer.can_reserve')
def edit_character_order_revision(request, story_revision_id, type_id):
    story_revision = get_object_or_404(StoryRevision, id=story_revision_id)
    changeset = get_object_or_404(Changeset, id=story_revision.changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may edit character orders.')
    type = get_object_or_404(CharacterOrderType, id=type_id)
    if not story_revision.character_order_revisions.filter(type=type).exists():
        return render_error(
          request,
          'A character order of type "%s" does not exist for story "%s".'
          % (type.name, story_revision))
    return HttpResponseRedirect(urlresolvers.reverse(
      'reorder_characters',
      kwargs={'character_order_id':
              story_revision.character_order_revisions.get(type=type).id}))


@permission_required('indexer.can_reserve')
def create_character_order_revision(request, story_revision_id, type_id):
    story_revision = get_object_or_404(StoryRevision, id=story_revision_id)
    changeset = get_object_or_404(Changeset, id=story_revision.changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may create character orders.')
    type = get_object_or_404(CharacterOrderType, id=type_id)
    if story_revision.character_order_revisions.filter(type=type).exists():
        return render_error(
          request,
          'A character order of type "%s" already exists for story "%s".'
          % (type.name, story_revision))
    order_revision = CharacterOrderRevision(
      story_revision=story_revision,
      type=type,
      changeset=changeset)
    order_revision.save()
    return HttpResponseRedirect(urlresolvers.reverse(
      'reorder_characters',
      kwargs={'character_order_id': order_revision.id}))


def _row_sent_unsaved(form, box):
    """
    Whether a row of a form sent back with errors holds another box than
    the saved one, or another choice of Remove: the page then shows it as
    not saved, without the cut-out of the saved box.
    """
    if not form.is_bound:
        return False
    for name in BOX_DRAWN_FIELDS:
        saved = '' if box is None else str(getattr(box, name))
        if str(form[name].value() or '') != saved:
            return True
    return bool(form['DELETE'].value()) != bool(box and box.deleted)


def _save_cover_boxes(formset, boxes, cover, changeset):
    """
    Writes the boxes of a valid formset of mark_cover_characters that
    differ from their revision in boxes, a dict by appearance revision id.

    A box drawn again gets the last upload of the cover as its scan date.
    One left as it was keeps its scan date, so a box on a scan replaced since
    keeps waiting to be drawn again: its proportions are those of the old
    scan.  A removed box added in this changeset is deleted, a cloned one
    is marked as deleted; a row without a box changes nothing.
    """
    with transaction.atomic():
        for form in formset.forms:
            data = form.cleaned_data
            appearance = data.get('appearance')
            if appearance is None:
                continue
            box = boxes.get(appearance.id)
            if data.get('DELETE'):
                if box is None:
                    continue
                if box.cover_character_box is None:
                    box.delete()
                elif not box.deleted:
                    box.deleted = True
                    box.save()
                continue
            if data['top_left_x'] is None:
                continue
            values = {name: data[name] for name in BOX_DRAWN_FIELDS}
            if box is None or any(getattr(box, name) != value
                                  for name, value in values.items()):
                values['scan_date'] = cover.last_upload
            values['deleted'] = False
            if box is None:
                CoverCharacterBoxRevision.objects.create(
                  changeset=changeset, story_character_revision=appearance,
                  cover=cover, **values)
            elif any(getattr(box, name) != value
                     for name, value in values.items()):
                for name, value in values.items():
                    setattr(box, name, value)
                box.save()


@permission_required('indexer.can_reserve')
def mark_cover_characters(request, story_revision_id):
    """
    Marks the characters of a cover sequence on a cover of its issue.

    The covers are those of box_covers that still show the sequence after
    the change (cover_shows_sequence_after); with more than one, the cover
    is chosen with the 'cover' parameter.  Each character appearance of the
    sequence has a row with its box on that cover, drawn on the scan by
    the script of the page, and only changed boxes are written.  A saved
    box on the current scan shows its cut-out, as the character page will
    show it, so the indexer can judge it.
    """
    story_revision = get_object_or_404(StoryRevision, id=story_revision_id)
    changeset = story_revision.changeset
    if request.method == 'POST':
        # The request is atomic: a second submission waits here until the
        # first one is saved, and then reads its boxes, so that no box
        # is added twice.
        changeset = Changeset.objects.select_for_update().get(
          id=changeset.id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may mark characters on a cover.')
    if changeset.state != states.OPEN:
        return render_error(
          request,
          'Characters can only be marked on a cover while the change is '
          'being edited.')
    issue = story_revision.issue
    if story_revision.deleted or issue is None or \
       story_revision.type_id != STORY_TYPES['cover']:
        return render_error(
          request,
          'Characters can only be marked on a cover for a cover sequence of '
          'an existing issue.')
    sequence_url = urlresolvers.reverse(
      'edit_revision', kwargs={'model_name': 'story', 'id': story_revision.id})
    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(sequence_url)

    moves = change_moves(changeset)
    covers = sorted(
      [cover for cover in box_covers(issue).select_related('issue__series')
       if cover_shows_sequence_after(moves, cover, story_revision)],
      key=lambda cover: (cover.issue_id != issue.id, cover.id))
    if not covers:
        return render_error(
          request,
          'There is no cover scan of this issue to mark the characters on.')
    parameters = request.POST if request.method == 'POST' else request.GET
    cover_id = parameters.get('cover', '')
    if cover_id:
        cover = next((choice for choice in covers
                      if str(choice.id) == cover_id), None)
        if cover is None:
            return render_error(
              request,
              'The characters of this sequence cannot be marked on this '
              'cover.')
    else:
        cover = covers[0]

    appearances = story_revision.story_character_revisions.filter(
      deleted=False).select_related('character__character', 'universe')
    boxes = {
      box.story_character_revision_id: box
      for box in CoverCharacterBoxRevision.objects.filter(
        changeset=changeset, cover=cover,
        story_character_revision__in=appearances).select_related('cover')
    }
    initial = []
    for appearance in appearances:
        values = {'appearance': appearance.id}
        box = boxes.get(appearance.id)
        if box is not None:
            values.update({name: getattr(box, name)
                           for name in BOX_DRAWN_FIELDS})
            values['DELETE'] = box.deleted
        initial.append(values)
    formset_kwargs = {
      'initial': initial,
      'prefix': 'box',
      'form_kwargs': {'appearances': appearances, 'cover': cover},
    }
    mark = parameters.get('mark', '')

    if request.method == 'POST':
        formset = CoverCharacterBoxFormSet(request.POST, **formset_kwargs)
        if formset.is_valid():
            _save_cover_boxes(formset, boxes, cover, changeset)
            if 'save_return' in request.POST:
                return HttpResponseRedirect(urlresolvers.reverse(
                  'edit', kwargs={'id': changeset.id}))
            if 'return_sequence' in request.POST:
                return HttpResponseRedirect(sequence_url)
            query = QueryDict(mutable=True)
            query['cover'] = str(cover.id)
            if mark.isdecimal():
                query['mark'] = mark
            return HttpResponseRedirect('%s?%s' % (
              urlresolvers.reverse(
                'mark_cover_characters',
                kwargs={'story_revision_id': story_revision.id}),
              query.urlencode()))
    else:
        formset = CoverCharacterBoxFormSet(**formset_kwargs)

    appearances_by_id = {str(appearance.id): appearance
                         for appearance in appearances}
    rows = []
    for number, form in enumerate(formset.forms, start=1):
        appearance = appearances_by_id.get(str(form['appearance'].value()))
        box = boxes.get(appearance.id) if appearance else None
        if _row_sent_unsaved(form, box):
            drawn = form['top_left_x'].value() and \
                not form['DELETE'].value()
            status = 'drawn, not saved' if drawn else 'removed, not saved'
        elif box is None:
            status = 'not marked'
        elif box.deleted:
            status = 'removed in this change'
        elif box.scan_date != cover.last_upload:
            status = 'Drawn on an older scan: draw it again'
        else:
            status = 'marked'
        # The cut-out of a box on the current scan, as drawn.
        rows.append({'number': number, 'form': form,
                     'appearance': appearance, 'status': status,
                     'is_marked': box is not None and not box.deleted,
                     'cut_out': get_box_tag(
                       box, box_alt_text(appearance.character, cover.issue),
                       BOX_SIZE_SMALL) if status == 'marked' else ''})
    # The row chosen for marking: the one marked last, else the first
    # character without a box.
    numbers = {str(row['number']): row['number'] for row in rows}
    selected = numbers.get(mark) or next(
      (row['number'] for row in rows if not row['is_marked']), 1)

    return oi_render(request, 'oi/edit/mark_cover_characters.html', {
      'story_revision': story_revision,
      'cover': cover,
      'cover_choices': [
        (choice, get_image_tag(choice, 'Cover of %s' % choice.issue,
                               ZOOM_SMALL))
        for choice in covers] if len(covers) > 1 else [],
      'scan_url': get_box_scan_url(cover),
      'scan_date': cover.last_upload.isoformat() if cover.last_upload
      else '',
      'formset': formset,
      'rows': rows,
      'selected': selected,
    })

##############################################################################
# Series Bond Editing
##############################################################################


@permission_required('indexer.can_reserve')
def edit_series_bonds(request, series_id):
    series = get_object_or_404(Series, id=series_id)
    return oi_render(request, 'oi/edit/list_series_bonds.html',
                     {'series': series, })


@permission_required('indexer.can_reserve')
def save_selected_series_bond(request, data, object_type, selected_id):
    if request.method != 'POST':
        return _cant_get(request)
    series_bond_revision = get_object_or_404(
      SeriesBondRevision, id=data['series_bond_revision_id'])
    if object_type == 'series':
        series = get_object_or_404(Series, id=selected_id)
        if data['which_side'] == 'origin':
            series_bond_revision.origin = series
            series_bond_revision.origin_issue = None
        else:
            series_bond_revision.target = series
            series_bond_revision.target_issue = None
    else:
        issue = get_object_or_404(Issue, id=selected_id)
        if data['which_side'] == 'origin':
            series_bond_revision.origin = issue.series
            series_bond_revision.origin_issue = issue
        else:
            series_bond_revision.target = issue.series
            series_bond_revision.target_issue = issue
    series_bond_revision.save()
    return HttpResponseRedirect(urlresolvers.reverse(
      'edit', kwargs={'id': series_bond_revision.changeset.id}))


@permission_required('indexer.can_reserve')
def edit_series_bond(request, id):
    """Go to the selector for a side of a series bond, or flip the bond."""
    if request.method != 'POST':
        return _cant_get(request)
    series_bond_revision = get_object_or_404(SeriesBondRevision, id=id)
    number = ''
    if 'edit_origin' in request.POST:
        which_side = 'origin'
        series = series_bond_revision.origin
        if series_bond_revision.origin_issue:
            number = series_bond_revision.origin_issue.number
    elif 'edit_target' in request.POST:
        which_side = 'target'
        series = series_bond_revision.target
        if series_bond_revision.target_issue:
            number = series_bond_revision.target_issue.number
    elif 'flip_direction' in request.POST:
        series = series_bond_revision.target
        issue = series_bond_revision.target_issue
        series_bond_revision.target = series_bond_revision.origin
        series_bond_revision.target_issue = series_bond_revision.origin_issue
        series_bond_revision.origin = series
        series_bond_revision.origin_issue = issue
        series_bond_revision.save()
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': series_bond_revision.changeset.id}))
    else:
        raise NotImplementedError
    # the form gets no publisher or year: they would narrow the Series menu
    # and trap someone looking for another series
    initial = {'series_auto': series.id,
               'issue_number': number,
               # the row of the older search, filled as before the form
               'series': series.name,
               'publisher': series.publisher.name,
               'year': series.year_began,
               'number': number}
    data = {'series_bond_revision_id': id,
            'initial': initial,
            'series': True,
            'issue': True,
            'heading': 'Select %s of the bond %s' % (
                       which_side, esc(series_bond_revision)),
            'target': 'a series or issue',
            'return': 'save_selected_series_bond',
            'which_side': which_side,
            'cancel': urlresolvers.reverse('edit', kwargs={'id':
                                           series_bond_revision.changeset.id})}
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse(
      'select_object', kwargs={'select_key': select_key}))


def save_added_series_bond(request, data, object_type, selected_id):
    if request.method != 'POST':
        return _cant_get(request)
    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['series_bond'])
    changeset.save()
    series = get_object_or_404(Series, id=data['series_id'])
    if object_type == 'series':
        target = get_object_or_404(Series, id=selected_id)
        series_bond_revision = SeriesBondRevision(target=target)
    else:
        target_issue = get_object_or_404(Issue, id=selected_id)
        series_bond_revision = SeriesBondRevision(target=target_issue.series,
                                                  target_issue=target_issue)
    series_bond_revision.origin = series
    series_bond_revision.changeset = changeset
    series_bond_revision.save()
    return HttpResponseRedirect(urlresolvers.reverse(
      'edit', kwargs={'id': series_bond_revision.changeset.id}))


@permission_required('indexer.can_reserve')
def add_series_bond(request, series_id):
    series = get_object_or_404(Series, id=series_id)
    data = {'series_id': series_id,
            'series': True,
            'issue': True,
            'heading': 'Select other side of the bond for %s' % esc(series),
            'target': 'a series or issue',
            'return': 'save_added_series_bond',
            'cancel': urlresolvers.reverse('show_series',
                                           kwargs={'series_id': series.id})}
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse(
      'select_object', kwargs={'select_key': select_key}))


##############################################################################
# Reprint Link Editing
##############################################################################


def parse_reprint(reprints):
    """ parse a reprint entry for exactly our standard """
    reprint_direction_from = ["from", "da", "di", "de", "uit", "från", "aus"]
    reprint_direction_to = ["in", "i"]
    from_to = reprints.split(' ')[0].lower()
    if from_to in reprint_direction_from + reprint_direction_to:
        try:  # our format: seriesname (publisher, year <series>) #nr
            position = reprints.find(' (')
            series = reprints[len(from_to) + 1:position]
            string = reprints[position + 2:]
            end_bracket = string.find(')')
            position = string[:end_bracket].rfind(', ')
            if position < 0:
                series_pos = string.lower().find('series)')
                if series_pos > 0:
                    position = string[:series_pos].rfind(', ')
            publisher = string[:position].strip()
            position += 2
            string = string[position:]
            year = string[:4]

            # italian and spanish from/in
            if from_to in ['da ', 'in ', 'de ', 'en ']:
                if year.isdecimal() is not True:
                    position = string.find(')')
                    year = string[position-4:position]
            string = string[4:]
            position = string.find(' #')
            if position > 0 and len(string[position+2:]):

                string = string[position + 2:]
                position = string.find(' [')  # check for notes
                if position > 0:
                    date_pos = string.find(' (')  # check for (date)
                    if date_pos > 0 and date_pos < position:
                        position = date_pos
                else:
                    position = string.find(' (')  # check for (date)
                    if position > 0:  # if found ignore later
                        pass
                volume = None
                if string.isdecimal():  # in this case we are fine
                    number = string
                elif string[0].lower() == 'v' and string.find('#') > 0:
                    n_pos = string.find('#')
                    volume = string[1:n_pos]
                    if position > 0:
                        number = string[n_pos+1:position]
                    else:
                        number = string[n_pos+1:]
                else:
                    hyphen = string.find(' -')
                    # following issue title after number
                    if hyphen > 0 and string[:hyphen].isdecimal() and \
                       not string[hyphen+2:].strip()[0].isdecimal():
                        number = string[:hyphen]
                    else:
                        if position > 0:
                            number = string[:position].strip('., ')
                        else:
                            number = string.strip('., ')
                if number == 'nn':
                    number = '[nn]'
                if number == '?':
                    number = None
            else:
                number = None
                volume = None
            return publisher, series, year, number, volume
        except (ValueError, IndexError):
            pass
    return None, None, None, None, None


@permission_required('indexer.can_reserve')
def list_issue_reprints(request, id):
    issue_revision = get_object_or_404(IssueRevision, id=id)
    changeset = issue_revision.changeset
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    try:
        response = oi_render(
          request, 'oi/edit/list_issue_reprints.html',
          {'issue_revision': issue_revision, 'changeset': changeset})
    except NoReverseMatch:
        return render_error(
          request,
          'A reprint notes entry is malformed, most likely for one sequence '
          'it contains linebreaks, which are not supported for this field.')
    response['Cache-Control'] = "no-cache, no-store, "\
                                "max-age=0, must-revalidate"
    return response


@permission_required('indexer.can_reserve')
def reserve_reprint(request, changeset_id, reprint_id):
    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    if 'edit_origin' in request.POST:
        which_side = 'origin'
    elif 'edit_origin_internal' in request.POST:
        which_side = 'origin_internal'
    elif 'edit_target' in request.POST:
        which_side = 'target'
    elif 'edit_target_internal' in request.POST:
        which_side = 'target_internal'
    elif 'flip_direction' in request.POST:
        which_side = 'flip_direction'
    elif 'delete' in request.POST:
        which_side = 'delete'
    elif 'matching_sequence' in request.POST:
        which_side = 'matching_sequence'
    elif 'edit_note_origin' in request.POST:
        which_side = 'edit_note_origin'
    elif 'edit_note_target' in request.POST:
        which_side = 'edit_note_target'
    else:
        return _cant_get(request)
    display_obj = get_object_or_404(DISPLAY_CLASSES['reprint'],
                                    id=reprint_id)
    if which_side == 'matching_sequence':
        refusal = _reprint_sequence_refusal(display_obj, changeset)
        if refusal:
            return render_error(request, refusal, redirect=False)
    revision_lock = _lock_current(display_obj, changeset)
    if not revision_lock:
        return render_error(
          request,
          'Cannot edit "%s" as it is already reserved.' % display_obj)

    revision = ReprintRevision.clone(display_obj, changeset=changeset)

    return HttpResponseRedirect(urlresolvers.reverse(
      'edit_reprint', kwargs={'id': revision.id, 'which_side': which_side}))


def _reprint_select_exclusion(issue_id):
    """Return reprint-specific metadata for the generic object selector."""
    return {
        'exclude_issue_id': issue_id,
        'disabled_choice_title': INTERNAL_REPRINT_SELECT_TITLE,
        'disabled_choice_help': INTERNAL_REPRINT_SELECT_HELP,
    }


@permission_required('indexer.can_reserve')
def edit_reprint(request, id, which_side=None):
    reprint_revision = get_object_or_404(ReprintRevision, id=id)
    changeset = reprint_revision.changeset
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may access this page.')

    if not which_side:
        if 'edit_origin' in request.POST:
            which_side = 'origin'
        elif 'edit_origin_internal' in request.POST:
            which_side = 'origin_internal'
        elif 'edit_target' in request.POST:
            which_side = 'target'
        elif 'edit_target_internal' in request.POST:
            which_side = 'target_internal'
        elif 'flip_direction' in request.POST:
            which_side = 'flip_direction'
        elif 'delete' in request.POST:
            which_side = 'delete'
        elif 'restore' in request.POST:
            which_side = 'restore'
        elif 'remove' in request.POST:
            which_side = 'remove'
        elif 'matching_sequence' in request.POST:
            which_side = 'matching_sequence'
        elif 'edit_note_origin' in request.POST:
            which_side = 'edit_note_origin'
        elif 'edit_note_target' in request.POST:
            which_side = 'edit_note_target'
        else:
            return _cant_get(request)

    changeset_issue = changeset.issuerevisions.get()

    issue = None
    story = None
    story_revision = None
    if which_side.startswith('origin'):
        if reprint_revision.origin:
            select_issue = reprint_revision.origin_issue
            sequence_number = reprint_revision.origin.sequence_number
        elif reprint_revision.origin_issue:
            select_issue = reprint_revision.origin_issue
            sequence_number = None
        elif which_side == 'origin_internal':
            select_issue = reprint_revision.origin_revision.issue
        else:  # for newly added stories problematic otherwise
            raise NotImplementedError
        issue = reprint_revision.target_issue
        if reprint_revision.target:
            story = reprint_revision.target
        else:
            story_revision = reprint_revision.target_revision
    elif which_side.startswith('target'):
        if reprint_revision.target:
            select_issue = reprint_revision.target.issue
            sequence_number = reprint_revision.target.sequence_number
        elif reprint_revision.target_issue:
            select_issue = reprint_revision.target_issue
            sequence_number = None
        elif which_side == 'target_internal':
            select_issue = reprint_revision.target_revision.issue
        else:  # for newly added stories problematic otherwise
            raise NotImplementedError
        issue = reprint_revision.origin_issue
        if reprint_revision.origin:
            story = reprint_revision.origin
        else:
            story_revision = reprint_revision.origin_revision
    elif which_side == 'flip_direction':
        origin = reprint_revision.target
        origin_revision = reprint_revision.target_revision
        origin_issue = reprint_revision.target_issue
        reprint_revision.target = reprint_revision.origin
        reprint_revision.target_revision = reprint_revision.origin_revision
        reprint_revision.target_issue = reprint_revision.origin_issue
        reprint_revision.origin = origin
        reprint_revision.origin_revision = origin_revision
        reprint_revision.origin_issue = origin_issue
        reprint_revision.save()
        return HttpResponseRedirect(urlresolvers.reverse(
          'list_issue_reprints', kwargs={'id': changeset_issue.id}))
    elif which_side == 'delete':
        reprint_revision.deleted = True
        reprint_revision.save()
        return HttpResponseRedirect(urlresolvers.reverse(
          'list_issue_reprints', kwargs={'id': changeset_issue.id}))
    elif which_side == 'restore':
        if reprint_revision.deleted:
            reprint_revision.deleted = False
            reprint_revision.save()
            return HttpResponseRedirect(
                urlresolvers.reverse('list_issue_reprints',
                                     kwargs={'id': changeset_issue.id}))
        else:
            return _cant_get(request)
    elif which_side == 'remove':
        return HttpResponseRedirect(
          urlresolvers.reverse('remove_reprint_revision', kwargs={'id': id}))
    elif which_side == 'matching_sequence':
        if reprint_revision.origin:
            story = reprint_revision.origin
            issue = reprint_revision.target_issue
        else:
            story = reprint_revision.target
            issue = reprint_revision.origin_issue
        if issue != changeset_issue.issue:
            return _cant_get(request)
        return HttpResponseRedirect(
          urlresolvers.reverse('create_matching_sequence',
                               kwargs={'reprint_revision_id': id,
                                       'story_id': story.id,
                                       'issue_id': issue.id}))
        raise ValueError
    elif which_side.startswith('edit_note'):
        if which_side == 'edit_note_origin':
            which_side = 'target'
            if reprint_revision.origin:
                story = reprint_revision.origin
                story_story = True
                story_revision = False
                issue = None
            elif reprint_revision.origin_revision:
                story = PreviewStory.init(reprint_revision.origin_revision)
                story_story = False
                story_revision = True
                issue = None
            else:
                story = None
                story_story = False
                story_revision = False
                issue = reprint_revision.origin_issue
            if reprint_revision.target:
                selected_story = reprint_revision.target
                selected_issue = None
            else:
                selected_story = None
                selected_issue = reprint_revision.target_issue
        else:
            which_side = 'origin'
            if reprint_revision.target:
                story = reprint_revision.target
                story_story = True
                story_revision = False
                issue = None
            elif reprint_revision.target_revision:
                story = PreviewStory.init(reprint_revision.target_revision)
                story_story = False
                story_revision = True
                issue = None
            else:
                story = None
                story_story = False
                story_revision = False
                issue = reprint_revision.target_issue
            if reprint_revision.origin:
                selected_story = reprint_revision.origin
                selected_issue = None
            else:
                selected_story = None
                selected_issue = reprint_revision.origin_issue

        return oi_render(request, 'oi/edit/confirm_reprint.html',
                         {
                          'story': story,
                          'issue': issue,
                          'story_story': story_story,
                          'story_revision': story_revision,
                          'selected_story': selected_story,
                          'selected_issue': selected_issue,
                          'reprint_revision': reprint_revision,
                          'reprint_revision_id': reprint_revision.id,
                          'changeset': changeset,
                          'which_side': which_side
                         })
    else:
        raise NotImplementedError

    if which_side.endswith('internal'):
        issue_revision = select_issue.revisions.get(changeset=changeset)
        return oi_render(
          request, 'oi/edit/select_internal_object.html',
          {'issue_revision': issue_revision, 'changeset': changeset,
           'reprint_revision': reprint_revision,
           'which_side': which_side[:6]})

    # the form gets no sequence number: changing a side needs to see the
    # other sequences
    initial = {'series_auto': select_issue.series_id,
               'issue_number': select_issue.number,
               # the row of the older search, filled as before the form
               'series': select_issue.series.name,
               'publisher': select_issue.series.publisher.name,
               'year': select_issue.series.year_began,
               'number': select_issue.number,
               'sequence_number': sequence_number}
    if story or story_revision:
        if story:
            story_id = story.id
            story_revision_id = None
        else:
            story_id = None
            story_revision_id = story_revision.id
            story = story_revision
        issue_id = None
        heading = 'Select story/issue for the reprint link with %s of %s' \
                  % (esc(story), esc(story.issue))
    else:
        story_id = None
        issue_id = issue.id
        story_revision_id = None
        heading = 'Select story/issue for the reprint link with %s' \
                  % (esc(issue))
    if story_revision:
        exclude_issue_id = story_revision.issue_id
    elif story:
        exclude_issue_id = story.issue_id
    else:
        exclude_issue_id = issue.id
    data = {'story_id': story_id,
            'story_revision_id': story_revision_id,
            'issue_id': issue_id,
            'reprint_revision_id': reprint_revision.id,
            'changeset_id': changeset.id,
            'story': True,
            'issue': True,
            'initial': initial,
            'heading': heading,
            'target': 'a story or issue',
            'return': 'confirm_reprint',
            'which_side': which_side,
            'cancel': urlresolvers.reverse('edit',
                                           kwargs={'id': changeset.id})}
    data.update(_reprint_select_exclusion(exclude_issue_id))
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse(
      'select_object', kwargs={'select_key': select_key}))


def _form_values_of_note(publisher, series, year, number):
    """Return the values of the selector's form if a note names one series."""
    found = Series.objects.filter(name=series, publisher__name=publisher,
                                  deleted=False)
    if str(year).isdecimal():
        found = found.filter(year_began=year)
    ids = list(found.values_list('id', flat=True)[:2])
    if len(ids) != 1:
        return {}
    return {'series_auto': ids[0], 'issue_number': number}


@permission_required('indexer.can_reserve')
def add_reprint(request, changeset_id,
                story_id=None, issue_id=None, reprint_note=''):
    """Go to the selector for the other side of a new reprint link."""
    if story_id:
        story = get_object_or_404(StoryRevision, id=story_id,
                                  changeset__id=changeset_id)
        exclude_issue_id = story.issue_id
    else:
        issue = get_object_or_404(IssueRevision, id=issue_id,
                                  changeset__id=changeset_id)
        exclude_issue_id = issue.issue_id
    # the button of a sequence without notes sends a space
    note = unquote(reprint_note).strip()
    if note:
        publisher, series, year, number, volume = \
            parse_reprint(note.split(';')[0])
        initial = _form_values_of_note(publisher, series, year, number)
        # the row of the older search, filled as before the form, also with
        # a series the form cannot take
        initial.update({'series': series, 'publisher': publisher,
                        'year': year, 'number': number})
    else:
        initial = {}
    if story_id:
        heading = 'Select story/issue for the reprint link with %s of %s' \
                                    % (esc(story), esc(story.issue))
    else:
        heading = 'Select story/issue for the reprint link with %s' \
                                    % (esc(issue))
    data = {'story_revision_id': story_id,
            'issue_revision_id': issue_id,
            'changeset_id': changeset_id,
            'story': True,
            'issue': True,
            'initial': initial,
            'heading': heading,
            # what the form cannot be filled with stays readable
            'note': 'Reprint note: %s' % note if note else '',
            'target': 'a story or issue',
            'return': 'confirm_reprint',
            'cancel': urlresolvers.reverse('edit',
                                           kwargs={'id': changeset_id})}
    data.update(_reprint_select_exclusion(exclude_issue_id))
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse(
      'select_object', kwargs={'select_key': select_key}))


@permission_required('indexer.can_reserve')
def select_internal_object(request, id, changeset_id, which_side,
                           issue_id=None, story_id=None):
    reprint_revision = get_object_or_404(ReprintRevision, id=id)
    if reprint_revision.changeset.id != int(changeset_id):
        return _cant_get(request)
    changeset = reprint_revision.changeset
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    if which_side == 'origin':
        if reprint_revision.target:
            other_story = reprint_revision.target
            other_issue = None
        elif reprint_revision.target_issue:
            other_issue = reprint_revision.target_issue
            other_story = None
        else:
            raise NotImplementedError
    elif which_side == 'target':
        if reprint_revision.origin:
            other_story = reprint_revision.origin
            other_issue = None
        elif reprint_revision.origin_issue:
            other_issue = reprint_revision.origin_issue
            other_story = None
        else:
            raise NotImplementedError
    else:
        return _cant_get(request)

    if issue_id:
        this_issue = get_object_or_404(IssueRevision, id=issue_id)
        this_story = None
    else:
        this_story = get_object_or_404(StoryRevision, id=story_id)
        this_story = PreviewStory.init(this_story)
        this_issue = None

    return oi_render(request, 'oi/edit/confirm_internal.html',
                     {
                      'this_issue': this_issue, 'this_story': this_story,
                      'other_issue': other_issue, 'other_story': other_story,
                      'changeset': changeset,
                      'reprint_revision_id': reprint_revision.id,
                      'reprint_revision': reprint_revision,
                      'which_side': which_side})


def _copy_placement(existing, position, has_cover):
    insertion = len(existing) if position is None else next(
        (i for i, revision in enumerate(existing)
         if revision.sequence_number >= max(0, position)), len(existing))
    cover_indexes = [i for i, revision in enumerate(existing)
                     if revision.type_id == STORY_TYPES['cover']]
    mode = None
    if has_cover:
        mode = 'reprint' if cover_indexes else 'main'
        if cover_indexes:
            # A copied interior cover must never displace the main cover.
            insertion = max(insertion, max(cover_indexes) + 1)
    return {
        'cover_mode': mode,
        'cover_position': 0 if mode == 'main' else insertion,
        'insertion': insertion,
        'state': [[r.id, r.type_id, r.sequence_number] for r in existing]
        if has_cover else None,
    }


def _copy_refusal(issue_revision, stories=()):
    """
    Return why stories cannot be copied into issue_revision, or None.

    A new issue only exists once approved, so only a new variant can take
    a copy, and a variant holds a single cover sequence, and only if its
    cover artwork differs from the base issue.
    """
    if not issue_revision.variant_of:
        if issue_revision.issue is None:
            return 'Sequences cannot be copied into a new issue before it ' \
                   'is approved.'
        return None
    if issue_revision.variant_cover_status != VCS_Codes.ARTWORK_DIFFERENCE:
        return 'A cover sequence can only be copied into a variant if its ' \
               'cover artwork is different from the base issue.'
    cover_types = (STORY_TYPES['cover'],
                   STORY_TYPES['cover reprint (on interior page)'])
    if any(story.type_id not in cover_types for story in stories):
        return 'Only a cover sequence can be copied into a variant issue.'
    if len(stories) > 1 or issue_revision.active_stories():
        return 'You cannot add more than one story to a variant issue.'
    return None


def _single_copy_context(request, issue_revision, story, position,
                         placement=None, changed=False):
    if placement is None:
        placement = _copy_placement(list(issue_revision.active_stories()),
                                    position,
                                    story.type_id == STORY_TYPES['cover'])
    token = signing.dumps({
        'issue_revision_id': issue_revision.id, 'story_id': story.id,
        'position': position, 'placement': placement,
    }, salt='single-cover-copy')
    return {
        'issue_revision': issue_revision, 'story': story,
        'sequence_number': position, **placement,
        'cover_plan': token, 'copy_plan_changed': changed,
        'copy_credit_info': 'copy_credit_info' in request.POST,
        'copy_characters': 'copy_characters' in request.POST,
        'omit_story_details': 'omit_story_details' in request.POST,
    }


def _about_comics_copy_error(request, stories, issue_revision):
    """
    Sequences of type 'about comics' can only be added to series which
    have them, which is otherwise enforced by the sequence types offered
    in the form.
    """
    if not issue_revision.series.has_about_comics and any(
      story.type_id == STORY_TYPES['about comics'] for story in stories):
        return render_error(
          request, 'Sequences of type "about comics" can only be copied to '
                   'a series which has "about comics" sequences.',
          redirect=False)
    return None


@transaction.atomic
def copy_cached_sequences(request, data, select_key):
    """Preview or atomically copy selected covers and stories."""
    issue_revision = get_object_or_404(
        IssueRevision.objects.select_for_update(),
        id=data['issue_revision_id'])
    changeset = Changeset.objects.select_for_update().get(
        id=issue_revision.changeset_id)
    if request.user != changeset.indexer:
        return render_error(
            request, 'Only the reservation holder may copy stories.')
    destination = urlresolvers.reverse('edit', kwargs={'id': changeset.id})
    if changeset.state not in (states.OPEN, states.REVIEWING):
        return render_error(
            request, 'This changeset is no longer open for editing.')

    confirming = 'confirm_bulk_copy' in request.POST
    if confirming:
        try:
            payload = signing.loads(request.POST.get('copy_batch', ''),
                                    salt='copy-cached-sequences', max_age=3600)
        except signing.BadSignature:
            return HttpResponseBadRequest(
                'The copy confirmation expired or is invalid. '
                'Select the objects again.')
        if (payload.get('select_key') != select_key or
                payload.get('issue_revision_id') != issue_revision.id):
            return HttpResponseBadRequest('Invalid copy destination.')
        try:
            operation_id = UUID(payload['operation_id']).hex
        except (KeyError, ValueError, TypeError, AttributeError):
            return HttpResponseBadRequest(
              'The copy confirmation is outdated or invalid. '
              'Select the objects again.')
        batch_key = 'story-copy:%s:%s' % (issue_revision.id, operation_id)
        batch_state = cache.get(batch_key)
        if batch_state == 'done':
            return HttpResponseRedirect(destination)
        if batch_state != 'ready':
            return HttpResponseBadRequest(
              'This copy confirmation has expired or has already been '
              'submitted. Check the issue before starting another copy.')
        kind, selected_ids = payload['kind'], payload['ids']
    else:
        kind = request.POST['copy_selected_cached_objects']
        choices = request.POST.getlist('cached_objects')
        cover_choices = (request.POST.getlist('selected_covers') +
                         request.POST.getlist('selected_cover'))
        if kind not in ('story', 'cover'):
            return HttpResponseBadRequest('Invalid selection category.')
        selected = set()
        for choice in choices:
            try:
                choice_kind, object_id = choice.split('_')
                object_id = int(object_id)
            except ValueError:
                return HttpResponseBadRequest('Invalid cached object.')
            if choice_kind != kind or object_id <= 0:
                return HttpResponseBadRequest('Invalid selection category.')
            selected.add(object_id)
        cached_ids = get_ordered_cached_ids(request, 'cached_%s' % (
            'stories' if kind == 'story' else 'covers'))
        if not selected.issubset(set(cached_ids)):
            return HttpResponseBadRequest(
              'A selected object is no longer cached.')
        story_ids = [pk for pk in cached_ids if pk in selected] \
            if kind == 'story' else []
        covers = set(selected) if kind == 'cover' else set()
        for choice in cover_choices:
            if not choice:
                continue
            try:
                category, pk = choice.split('_')
                pk = int(pk)
            except ValueError:
                return HttpResponseBadRequest('Invalid cover selection.')
            if category != 'cover' or pk <= 0:
                return HttpResponseBadRequest('Invalid cover selection.')
            covers.add(pk)
        cached_covers = get_ordered_cached_ids(request, 'cached_covers')
        if not covers.issubset(set(cached_covers)):
            return HttpResponseBadRequest(
              'A selected cover is no longer cached.')
        cover_ids = [pk for pk in cached_covers if pk in covers]
        if covers.intersection(story_ids):
            return HttpResponseBadRequest(
              'The same object cannot be selected twice.')
        selected_ids = cover_ids + story_ids
        if not selected_ids:
            return HttpResponseBadRequest('Select objects to copy.')
        kind = 'mixed' if cover_ids and story_ids else 'cover' \
            if cover_ids else 'story'
        payload = {'select_key': select_key,
                   'operation_id': uuid4().hex,
                   'issue_revision_id': issue_revision.id,
                   'kind': kind, 'ids': selected_ids, 'cover_ids': cover_ids}
        batch_key = 'story-copy:%s:%s' % (issue_revision.id,
                                          payload['operation_id'])

    cover_ids = payload.get('cover_ids', [])
    if not cover_ids and payload.get('cover_id'):
        cover_ids = [payload['cover_id']]
    if kind == 'cover' and not cover_ids:
        cover_ids = selected_ids[:]
    if (kind not in ('story', 'cover', 'mixed') or
            (kind != 'cover' and not data.get('story')) or
            (cover_ids and not (data.get('story') or data.get('cover')))):
        return HttpResponseBadRequest('This selection cannot be copied here.')
    sources = Story.objects.filter(id__in=selected_ids, deleted=False)
    if confirming:
        sources = sources.select_for_update()
    by_id = {story.id: story for story in sources}
    if len(by_id) != len(selected_ids):
        return HttpResponseBadRequest(
            'A selected object is no longer available. '
            'Select the objects again.')
    stories = [by_id[pk] for pk in selected_ids]
    refusal = _copy_refusal(issue_revision, stories)
    if refusal:
        return render_error(request, refusal)
    error = _about_comics_copy_error(request, stories, issue_revision)
    if error:
        return error
    actual_covers = [s.id for s in stories
                     if s.type_id == STORY_TYPES['cover']]
    if any(pk not in actual_covers for pk in cover_ids):
        return HttpResponseBadRequest('A selected cover is no longer a cover.')
    # A variant issue takes only cover sequences. A cover reprint ticked
    # under Stories reaches this point, so it is refused here.
    if issue_revision.variant_of and len(actual_covers) < len(stories):
        return render_error(request, 'Only a cover sequence can be copied '
                                     'into a variant issue.')
    cover_ids = actual_covers
    payload['cover_ids'] = cover_ids
    existing = list(issue_revision.active_stories())
    placement = _copy_placement(existing, data.get('sequence_number'),
                                bool(cover_ids))
    changed = bool(confirming and cover_ids and
                   payload.get('placement') != placement)
    main_id = payload.get('main_cover_id')
    if 'main_cover' in request.POST:
        try:
            main_id = int(request.POST['main_cover'])
        except ValueError:
            return HttpResponseBadRequest(
              'Choose a selected cover as the main cover.')
        if main_id not in cover_ids:
            return HttpResponseBadRequest(
              'The main cover must be one of the selected covers.')
    if placement['cover_mode'] == 'main' and len(cover_ids) == 1:
        main_id = cover_ids[0]
    if placement['cover_mode'] != 'main':
        main_id = None
    needs_main = placement['cover_mode'] == 'main' and main_id is None
    main_changed = main_id != payload.get('main_cover_id')
    # Preserve cache order for reprints and stories; only the explicitly
    # chosen main cover moves to the front of the copy operation.
    ordered_ids = ([main_id] if main_id else []) + [
        pk for pk in cover_ids if pk != main_id] + [
        s.id for s in stories if s.id not in cover_ids]
    stories = [by_id[pk] for pk in ordered_ids]
    payload['ids'] = ordered_ids
    # Individual choices take precedence over the legacy batch-wide options.
    per_sequence = 'per_sequence_options' in request.POST
    copy_options = {
        story.id: {
            option: (str(story.id) in request.POST.getlist(option + '_ids')
                     if per_sequence else option in request.POST)
            for option in ('copy_credit_info', 'copy_characters',
                           'omit_story_details')
        }
        for story in stories
    }
    if not confirming or changed or needs_main or main_changed:
        if not confirming:
            cache.set(batch_key, 'ready', timeout=3600)
        payload['placement'] = placement
        payload['main_cover_id'] = main_id
        preview_rows = []
        for index, story in enumerate(stories):
            is_main = story.id == main_id
            position = (0 if is_main else placement['insertion'] + index)
            preview_rows.append({
                'story': story, 'position': position,
                **copy_options[story.id],
                'copy_type': ('cover' if is_main else
                              'cover reprint (on interior page)'
                              if story.id in cover_ids
                              else story.type.name),
            })
        return oi_render(request, 'oi/edit/confirm_copy_sequence.html', {
            'bulk_copy': True,
            'issue_revision': issue_revision, 'stories': stories,
            'kind': kind, 'label': 'objects' if cover_ids else 'stories',
            'has_cover': bool(cover_ids), 'needs_main_cover': needs_main,
            'cover_choices': [by_id[pk] for pk in cover_ids],
            'preview_rows': preview_rows,
            **placement, 'copy_plan_changed': changed,
            'copy_credit_info': 'copy_credit_info' in request.POST,
            'copy_characters': 'copy_characters' in request.POST,
            'select_key': select_key,
            'sequence_number': data['sequence_number'],
            'copy_batch': signing.dumps(payload, salt='copy-cached-sequences'),
        })

    # Consume the temporary permission before writing, while holding the
    # destination row lock. Missing/evicted cache entries must never authorize
    # another copy. A failed copy requires a fresh selection.
    if not cache.delete(batch_key):
        return HttpResponseBadRequest(
            'The copy confirmation expired. Select the objects again.')
    insertion = placement['insertion']
    copied = [StoryRevision.copied_revision(
        story, changeset, issue_revision=issue_revision,
        **copy_options[story.id]) for story in stories]
    if placement['cover_mode'] == 'main':
        ordered = [copied[0]] + existing[:insertion] + copied[1:] + \
                  existing[insertion:]
    else:
        ordered = existing[:insertion] + copied + existing[insertion:]
    for sequence, revision in enumerate(ordered):
        if revision.sequence_number != sequence:
            revision.sequence_number = sequence
            revision.save()
    transaction.on_commit(lambda: cache.set(batch_key, 'done', timeout=3600))
    if len(copied) == 1:
        return HttpResponseRedirect(urlresolvers.reverse(
            'edit_revision', kwargs={'model_name': 'story',
                                     'id': copied[0].id}))
    return HttpResponseRedirect(destination)


def _selected_copy_sequence(request, data, object_type, selected_id):
    if request.method != 'POST':
        return _cant_get(request)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': data['changeset_id']}))
    issue_revision = get_object_or_404(IssueRevision,
                                       id=data['issue_revision_id'])
    story = get_object_or_404(Story, id=selected_id)
    refusal = _copy_refusal(issue_revision, [story])
    if refusal:
        return render_error(request, refusal)
    return oi_render(request, 'oi/edit/confirm_copy_sequence.html',
                     _single_copy_context(request, issue_revision, story,
                                          data['sequence_number']))


@permission_required('indexer.can_reserve')
@transaction.atomic
def copy_sequence(request, issue_revision_id, story_id=None,
                  sequence_number=None, cover=False):
    issue_revision = get_object_or_404(
        IssueRevision.objects.select_for_update(), id=issue_revision_id)
    changeset = Changeset.objects.select_for_update().get(
        id=issue_revision.changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')

    if cover:
        story = False
    else:
        story = True

    if request.method != 'POST':
        refusal = _copy_refusal(issue_revision)
        if refusal:
            return render_error(request, refusal)
        heading = 'Select story to copy into %s' % (esc(issue_revision))
        data = {'issue_revision_id': issue_revision_id,
                'changeset_id': issue_revision.changeset_id,
                'story': story,
                'cover': cover,
                'initial': {},
                'heading': mark_safe('<h2>%s</h2>' % heading),
                'target': 'a story',
                'return': '_selected_copy_sequence',
                'selection_view': 'select_multiple_sequences',
                'sequence_number': sequence_number,
                'cancel': urlresolvers.reverse('edit', kwargs={
                            'id': issue_revision.changeset_id})}
        select_key = store_select_data(request, None, data)
        return HttpResponseRedirect(urlresolvers.reverse(
            'select_multiple_sequences', kwargs={'select_key': select_key}))
    else:
        issue_revision = get_object_or_404(IssueRevision, id=issue_revision_id)
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit', kwargs={'id': issue_revision.changeset_id}))
        story = get_object_or_404(Story.objects.select_for_update(),
                                  id=story_id, deleted=False)
        refusal = _copy_refusal(issue_revision, [story])
        if refusal:
            return render_error(request, refusal)
        error = _about_comics_copy_error(request, [story], issue_revision)
        if error:
            return error
        existing = list(issue_revision.active_stories())
        placement = _copy_placement(existing, sequence_number,
                                    story.type_id == STORY_TYPES['cover'])
        if placement['cover_mode'] or request.POST.get('cover_plan'):
            try:
                prior = signing.loads(request.POST.get('cover_plan', ''),
                                      salt='single-cover-copy', max_age=3600)
            except signing.BadSignature:
                prior = {}
            if prior != {'issue_revision_id': issue_revision.id,
                         'story_id': story.id, 'position': sequence_number,
                         'placement': placement}:
                return oi_render(request, 'oi/edit/confirm_copy_sequence.html',
                                 _single_copy_context(
                                     request, issue_revision, story,
                                     sequence_number, placement, changed=True))
        copy_credit_info = request.POST.get('copy_credit_info', False)
        copy_characters = request.POST.get('copy_characters', False)
        omit_details = request.POST.get('omit_story_details', False)
        story_revision = StoryRevision.copied_revision(
          story, issue_revision.changeset, issue_revision=issue_revision,
          copy_credit_info=copy_credit_info, copy_characters=copy_characters,
          omit_story_details=omit_details)
        # sequence number should be determined in add_story
        # but this routine could be called differently as well
        if placement['cover_mode']:
            insertion = (0 if placement['cover_mode'] == 'main'
                         else placement['insertion'])
            ordered = existing[:insertion] + [story_revision] + \
                existing[insertion:]
            for sequence, revision in enumerate(ordered):
                if revision.sequence_number != sequence:
                    revision.sequence_number = sequence
                    revision.save()
        elif sequence_number is not None:
            story_revision.sequence_number = sequence_number
            story_revision.save()
            stories = issue_revision.active_stories()\
                                    .exclude(id=story_revision.id)
            if sequence_number < 0:
                story_revision.sequence_number = 0
                story_revision.save()
            _reorder_children(request, issue_revision, stories,
                              'sequence_number',
                              stories, commit=True, unique=False,
                              skip=story_revision)
        return HttpResponseRedirect(urlresolvers.reverse('edit_revision',
                                    kwargs={'model_name': 'story',
                                            'id': story_revision.id}))


def _matching_sequence_refusal(issue_revision, story):
    """
    Return why a copy of story cannot be added to issue_revision, or None.

    A variant holds a single cover sequence, and only if its cover artwork
    differs from the base issue. Any other issue refuses a type that its
    non-comics series cannot hold.
    """
    if not issue_revision.variant_of:
        return _non_comics_type_refusal(issue_revision, story)
    if issue_revision.variant_cover_status != VCS_Codes.ARTWORK_DIFFERENCE:
        return 'A cover sequence can only be added to a variant if its ' \
               'cover artwork is different from the base issue.'
    if story.type_id not in (STORY_TYPES['cover'],
                             STORY_TYPES['cover reprint (on interior page)']):
        return 'Only a cover sequence can be added to a variant issue.'
    if issue_revision.active_stories().exists():
        return 'You cannot add more than one cover sequence to a variant ' \
               'issue.'
    return None


def _non_comics_type_refusal(issue_revision, story):
    """
    Return why a copy of story cannot be added to issue_revision, or None.

    An issue of a series which is not a comics publication holds only the
    sequence types offered by its sequence form.
    """
    series = issue_revision.series
    if series.is_comics_publication or issue_revision.issue is None:
        return None
    if non_comics_sequence_types(series, issue_revision.issue).filter(
      id=story.type_id).exists():
        return None
    # StoryRevision.copied_revision turns a second cover into a cover reprint
    if story.type_id == STORY_TYPES['cover'] and \
       issue_revision.changeset.storyrevisions.filter(
         issue=issue_revision.issue, type_id=STORY_TYPES['cover'],
         deleted=False).exists():
        return None
    return 'Sequences of type "%s" cannot be added to this issue of a ' \
           'non-comics publication.' % story.type.name


def _reprint_sequence_refusal(reprint, changeset):
    """
    Return why the sequence for a link cannot be added to changeset, or None.

    The link is either a reprint or a reprint revision.
    """
    return _matching_sequence_refusal(changeset.issuerevisions.get(),
                                      reprint.origin or reprint.target)


@permission_required('indexer.can_reserve')
def create_matching_sequence(request, reprint_revision_id, story_id, issue_id,
                             edit=False, qualifier=False):
    story = get_object_or_404(Story, id=story_id)
    issue = get_object_or_404(Issue, id=issue_id)
    reprint_revision = get_object_or_404(ReprintRevision,
                                         id=reprint_revision_id)
    changeset = reprint_revision.changeset
    changeset_issue = changeset.issuerevisions.select_for_update().get()
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may access this page.')
    if issue != changeset_issue.issue:
        return _cant_get(request)
    refusal = _matching_sequence_refusal(changeset_issue, story)
    if refusal:
        return render_error(request, refusal, redirect=False)
    if request.method != 'POST' and not edit:
        if story == reprint_revision.origin:
            direction = 'from'
        else:
            direction = 'in'
        return oi_render(
          request, 'oi/edit/create_matching_sequence.html',
          {'issue': issue, 'story': story,
           'reprint_revision': reprint_revision, 'direction': direction})
    else:
        # we have two ways to get here, without edit it comes from the
        # reprint overview page, which has a confirm page and the
        # selection of what to copy in the POST
        if qualifier:
            copy_credit_info = True
        elif edit:
            copy_credit_info = False
        else:
            copy_credit_info = request.POST.get('copy_credit_info', False)
        if edit:
            copy_characters = True
        else:
            copy_characters = request.POST.get('copy_characters', False)
        error = _about_comics_copy_error(request, [story], changeset_issue)
        if error:
            return error
        story_revision = StoryRevision.copied_revision(
          story, changeset, issue_revision=changeset_issue,
          copy_credit_info=copy_credit_info, copy_characters=copy_characters)
        if reprint_revision.origin:
            reprint_revision.target_revision = story_revision
            reprint_revision.target_issue = None
        else:
            reprint_revision.origin_revision = story_revision
            reprint_revision.origin_issue = None
        reprint_revision.save()
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit_revision',
          kwargs={'model_name': 'story',
                  'id': story_revision.id}))


@permission_required('indexer.can_reserve')
def confirm_reprint(request, data, object_type, selected_id):
    if request.method != 'POST':
        return _cant_get(request)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': data['changeset_id']}))

    if 'story_id' in data and data['story_id']:
        story = get_object_or_404(Story, id=data['story_id'])
        story_revision = False
        story_story = True
        current_issue = None
    elif 'story_revision_id' in data and data['story_revision_id']:
        story_story = False
        story_revision = True
        story_revision = get_object_or_404(StoryRevision,
                                           id=data['story_revision_id'],
                                           changeset__id=data['changeset_id'])
        story = PreviewStory.init(story_revision)
        current_issue = None
    elif 'issue_id' in data and data['issue_id']:
        story_story = False
        story_revision = False
        story = None
        current_issue = get_object_or_404(Issue, id=data['issue_id'])
    elif 'issue_revision_id' in data and data['issue_revision_id']:
        story_story = False
        story_revision = False
        story = None
        current_issue = get_object_or_404(IssueRevision,
                                          id=data['issue_revision_id'])
        current_issue = current_issue.issue
    else:
        raise NotImplementedError

    changeset = get_object_or_404(Changeset, id=data['changeset_id'])

    if object_type == 'story':
        selected_story = get_object_or_404(Story, id=selected_id)
        selected_issue = None
    else:
        selected_story = None
        selected_issue = get_object_or_404(Issue, id=selected_id)

    # A selector opened before deployment may lack this optional UX metadata;
    # save-time model validation remains the authoritative fallback.
    current_issue_id = data.get('exclude_issue_id')
    selected_issue_id = (selected_story.issue_id if selected_story
                         else selected_issue.id)
    try:
        validate_reprint_issue_ids(current_issue_id, selected_issue_id)
    except ValueError as error:
        return render_error(request, str(error), redirect=False)

    if 'reprint_revision_id' in data:
        reprint_revision = get_object_or_404(ReprintRevision,
                                             id=data['reprint_revision_id'])
        reprint_revision_id = data['reprint_revision_id']
    else:
        reprint_revision_id = None
        reprint_revision = None

    if 'which_side' in data:
        which_side = data['which_side']
    elif 'which_side' in request.session:
        which_side = request.session['which_side']
    else:
        which_side = None

    return oi_render(request, 'oi/edit/confirm_reprint.html',
                     {
                      'story': story,
                      'issue': current_issue,
                      'story_story': story_story,
                      'story_revision': story_revision,
                      'selected_story': selected_story,
                      'selected_issue': selected_issue,
                      'reprint_revision': reprint_revision,
                      'reprint_revision_id': reprint_revision_id,
                      'changeset': changeset,
                      'which_side': which_side
                     })


@permission_required('indexer.can_reserve')
def save_reprint(request, reprint_revision_id, changeset_id,
                 story_one_id=None, story_revision_id=None, issue_one_id=None,
                 story_two_id=None, issue_two_id=None):
    if request.method != 'POST':
        return _cant_get(request)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': changeset_id}))
    if story_one_id and (story_revision_id or issue_one_id):
        return _cant_get(request)
    if story_two_id and issue_two_id:
        return _cant_get(request)
    if reprint_revision_id.isdecimal():
        revision = get_object_or_404(ReprintRevision, id=reprint_revision_id)
        if revision.changeset.id != int(changeset_id):
            return _cant_get(request)
    else:
        revision = None

    changeset = get_object_or_404(Changeset, id=changeset_id)

    origin = None
    origin_revision = None
    origin_issue = None
    target = None
    target_revision = None
    target_issue = None
    story_revision = None

    if story_revision_id:
        story_revision = StoryRevision.objects.get(id=story_revision_id)
        if 'reprint_notes' in request.POST:
            story_revision.reprint_notes = request.POST['reprint_notes']
        if story_revision.story:
            story_one_id = story_revision.story.id
            story_revision_id = None

    if request.POST['direction'] == 'from':
        if story_one_id:
            target = Story.objects.get(id=story_one_id)
            target_issue = target.issue
        elif story_revision_id:
            target_revision = story_revision
            target_issue = target_revision.issue
        else:
            target_issue = Issue.objects.get(id=issue_one_id)
        if story_two_id:
            origin = Story.objects.get(id=story_two_id)
        else:
            origin_issue = Issue.objects.get(id=issue_two_id)
    else:
        if story_one_id:
            origin = Story.objects.get(id=story_one_id)
            origin_issue = origin.issue
        elif story_revision_id:
            origin_revision = story_revision
            origin_issue = origin_revision.issue
        else:
            origin_issue = Issue.objects.get(id=issue_one_id)
        if story_two_id:
            target = Story.objects.get(id=story_two_id)
        else:
            target_issue = Issue.objects.get(id=issue_two_id)

    notes = request.POST['reprint_link_notes']
    is_new_revision = revision is None
    if not is_new_revision:
        revision.origin = origin
        revision.origin_revision = origin_revision
        revision.origin_issue = origin_issue
        revision.target = target
        revision.target_revision = target_revision
        revision.target_issue = target_issue
        revision.notes = notes
    else:
        revision = ReprintRevision(origin=origin,
                                   origin_revision=origin_revision,
                                   origin_issue=origin_issue,
                                   target=target,
                                   target_revision=target_revision,
                                   target_issue=target_issue,
                                   notes=notes)

    try:
        revision.validate_reprint_link()
    except ValueError as error:
        return render_error(request, str(error), redirect=False)

    if 'matching_sequence' in request.POST or \
       'matching_sequence_with_qualifiers' in request.POST:
        refusal = _reprint_sequence_refusal(revision, changeset)
        if refusal:
            return render_error(request, refusal, redirect=False)

    if story_revision:
        story_revision.save()

    if is_new_revision:
        revision.save_added_revision(changeset=changeset)
        if request.POST['direction'] == 'from':
            request.session['which_side'] = 'origin'
        else:
            request.session['which_side'] = 'target'
    else:
        revision.save()

    if request.POST['comments'].strip():
        revision.comments.create(commenter=request.user,
                                 changeset=changeset,
                                 text=request.POST['comments'],
                                 old_state=changeset.state,
                                 new_state=changeset.state)
    if 'add_reprint_view' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'list_issue_reprints',
          kwargs={'id': changeset.issuerevisions.get().id}))
    if 'matching_sequence' in request.POST or \
       'matching_sequence_with_qualifiers' in request.POST:
        if revision.origin:
            story = revision.origin
            issue = revision.target_issue
        else:
            story = revision.target
            issue = revision.origin_issue
        if issue != changeset.issuerevisions.get().issue:
            return _cant_get(request)
        if 'matching_sequence_with_qualifiers' in request.POST:
            return HttpResponseRedirect(
              urlresolvers.reverse('create_edit_matching_sequence_qualifier',
                                   kwargs={'reprint_revision_id': revision.id,
                                           'story_id': story.id,
                                           'issue_id': issue.id}))
        else:
            return HttpResponseRedirect(
              urlresolvers.reverse('create_edit_matching_sequence',
                                   kwargs={'reprint_revision_id': revision.id,
                                           'story_id': story.id,
                                           'issue_id': issue.id}))
    else:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': changeset_id}))


@permission_required('indexer.can_reserve')
def remove_reprint_revision(request, id):
    reprint = get_object_or_404(ReprintRevision, id=id)
    if request.user != reprint.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may remove stories.')

    if reprint.source:
        return _cant_get(request)

    if reprint.origin:
        origin = reprint.origin
        origin_issue = None
    elif reprint.origin_revision:
        origin = PreviewStory.init(reprint.origin_revision)
        origin_issue = None
    else:
        origin = None
        origin_issue = reprint.origin_issue
    if reprint.target:
        target = reprint.target
        target_issue = None
    elif reprint.target_revision:
        target = PreviewStory.init(reprint.target_revision)
        target_issue = None
    else:
        target = None
        target_issue = reprint.target_issue

    if request.method != 'POST':
        return oi_render(request, 'oi/edit/confirm_remove_reprint.html',
                         {
                          'origin': origin,
                          'origin_issue': origin_issue,
                          'target': target,
                          'target_issue': target_issue,
                          'reprint': reprint
                         })

    # we fully delete the freshly added link, but first check if a
    # comment is attached.
    if reprint.comments.count():
        comment = reprint.comments.latest('created')
        comment.text += '\nThe ReprintRevision "%s" for which this comment '\
                        'was entered was removed.' % reprint
        comment.revision_id = None
        comment.save()
    elif reprint.changeset.approver:
        # changeset already was submitted once since it has an approver
        # TODO not quite sure if we actually should add this comment
        reprint.changeset.comments.create(
          commenter=reprint.changeset.indexer,
          text='The ReprintRevision "%s" was removed.'
               % reprint,
          old_state=reprint.changeset.state,
          new_state=reprint.changeset.state)
    reprint.delete()
    return HttpResponseRedirect(urlresolvers.reverse(
      'list_issue_reprints',
      kwargs={'id': reprint.changeset.issuerevisions.get().id}))

##############################################################################
# Moving Items
##############################################################################


@permission_required('indexer.can_reserve')
def move_series(request, series_revision_id, publisher_id):
    series_revision = get_object_or_404(SeriesRevision, id=series_revision_id,
                                        deleted=False)
    if request.user != series_revision.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may move series.')

    publisher = Publisher.objects.filter(id=publisher_id, deleted=False)
    if not publisher:
        return render_error(request, 'No publisher with id %s.'
                            % publisher_id, redirect=False)
    publisher = publisher[0]

    if request.method != 'POST':
        header_text = 'Do you want to move %s to <a href="%s">%s</a> ?' % \
          (esc(series_revision.series.full_name()),
           publisher.get_absolute_url(),
           esc(publisher))
        url = urlresolvers.reverse(
          'move_series',
          kwargs={'series_revision_id': series_revision_id,
                  'publisher_id': publisher_id})
        cancel_button = "Cancel"
        confirm_button = "move of series %s to publisher %s" % \
                         (series_revision.series, publisher)
        return oi_render(request, 'oi/edit/confirm.html',
                         {
                              'type': 'Series Move',
                              'header_text': mark_safe(header_text),
                              'url': url,
                              'cancel_button': cancel_button,
                              'confirm_button': confirm_button,
                         })
    else:
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit', kwargs={'id': series_revision.changeset.id}))
        else:
            if series_revision.changeset.issuerevisions.count() == 0:
                try:
                    # All or nothing: a failure takes back the locks and the
                    # revisions of the issues reserved so far.
                    with transaction.atomic():
                        for issue in series_revision.series.active_issues():
                            if not _do_reserve(
                              series_revision.changeset.indexer, issue,
                              'issue', changeset=series_revision.changeset):
                                raise IntegrityError('issue not reservable')
                except IntegrityError:
                    return show_error_with_return(
                      request, 'Error while reserving issues.',
                      series_revision.changeset)
                for issue_revision in series_revision.changeset.issuerevisions\
                                                     .all():
                    for brand in issue_revision.brand_emblem.all():
                        new_brand = publisher.active_brand_emblems()\
                                             .filter(name=brand.name)
                        if brand in new_brand:
                            continue
                        if new_brand.count() == 1:
                            issue_revision.brand_emblem.add(new_brand[0])
                        issue_revision.brand_emblem.remove(brand)
                    if issue_revision.indicia_publisher:
                        new_indicia_publisher = publisher\
                          .active_indicia_publishers()\
                          .filter(name=issue_revision.indicia_publisher.name)
                        if new_indicia_publisher.count() == 1:
                            issue_revision.indicia_publisher = \
                              new_indicia_publisher[0]
                        else:
                            issue_revision.indicia_publisher = None
                            issue_revision.no_indicia_publisher = False
                    issue_revision.save()
            series_revision.publisher = publisher
            series_revision.imprint = None
            series_revision.save()
            return submit(request, series_revision.changeset.id)


def _fields_hidden_by_series(issue_revision, old_series, new_series):
    """
    Fields of the issue with a value, which old_series shows, but which are
    turned off for new_series.
    """
    fields = (('barcode', 'has_barcode', 'barcode'),
              ('isbn', 'has_isbn', 'ISBN'),
              ('rating', 'has_rating', "publisher's age guidelines"))
    return [label for field, flag, label in fields
            if getattr(issue_revision, field) and getattr(old_series, flag)
            and not getattr(new_series, flag)]


def _moved_issues(revision):
    """
    The issue revisions on the compare page of the changeset of revision
    which move their issue to a series that does not show some of its fields,
    as (issue revision, old series, new series, hidden fields).
    """
    revisions = [revision]
    if revision.changeset.change_type == CTYPES['two_issues']:
        revisions.append(revision.other_issue_revision)
    moved_issues = []
    for issue_revision in revisions:
        # an added issue, e.g. a variant, is not moved
        if not issue_revision.issue or issue_revision.added:
            continue
        # after approval, the issue is already in the new series
        prev_rev = issue_revision.previous()
        if prev_rev:
            old_series = prev_rev.series
        else:
            old_series = issue_revision.issue.series
        hidden_fields = _fields_hidden_by_series(issue_revision, old_series,
                                                 issue_revision.series)
        if hidden_fields:
            moved_issues.append((issue_revision, old_series,
                                 issue_revision.series, hidden_fields))
    return moved_issues


@permission_required('indexer.can_reserve')
def move_issue(request, issue_revision_id, series_id):
    """ move issue to series """
    issue_revision = get_object_or_404(IssueRevision, id=issue_revision_id,
                                       deleted=False)
    if request.user != issue_revision.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may move issues.')

    if series_id == 0:
        if 'series_id' in request.GET:
            try:
                series_id = int(request.GET['series_id'])
            except ValueError:
                return render_error(request,
                                    'Series id must be an integer number.',
                                    redirect=False)
        else:
            return render_error(request,
                                'No series id given.',
                                redirect=False)
    series = Series.objects.filter(id=series_id, deleted=False)
    if not series:
        return render_error(request, 'No series with id %s.'
                            % series_id, redirect=False)
    series = series[0]
    if series.is_singleton:
        return render_error(request, 'Issues cannot be moved into a '
                            'singleton series.', redirect=False)

    if request.method != 'POST':
        header_text = "Do you want to move %s to %s ?" % \
          (issue_revision.full_name(), series.full_name())
        url = urlresolvers.reverse(
          'move_issue',
          kwargs={'issue_revision_id': issue_revision_id,
                  'series_id': series_id})
        cancel_button = "Cancel"
        confirm_button = "move of issue %s to series %s" % (
          issue_revision, series)
        hidden_fields = _fields_hidden_by_series(
          issue_revision, issue_revision.series, series)
        if hidden_fields:
            warning = 'The series %s does not show the %s of this issue.' \
                      % (series, ', '.join(hidden_fields))
        else:
            warning = ''
        return oi_render(request, 'oi/edit/confirm.html',
                                  {
                                    'type': 'Issue Move',
                                    'header_text': header_text,
                                    'warning': warning,
                                    'url': url,
                                    'cancel_button': cancel_button,
                                    'confirm_button': confirm_button,
                                  })
    else:
        if 'cancel' not in request.POST:
            if issue_revision.series.publisher != series.publisher:
                for brand in issue_revision.brand_emblem.all():
                    new_brand = series.publisher.active_brand_emblems()\
                                                .filter(name=brand.name)
                    if brand in new_brand:
                        continue
                    if new_brand.count() == 1:
                        issue_revision.brand_emblem.add(new_brand[0])
                    issue_revision.brand_emblem.remove(brand)
                if issue_revision.indicia_publisher:
                    new_indicia_publisher = series.publisher\
                                                  .active_indicia_publishers()\
                        .filter(name=issue_revision.indicia_publisher.name)
                    if new_indicia_publisher.count() == 1:
                        issue_revision.indicia_publisher = \
                            new_indicia_publisher[0]
                    else:
                        issue_revision.indicia_publisher = None
                        issue_revision.no_indicia_publisher = False
            issue_revision.series = series
            issue_revision.save()
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': issue_revision.changeset.id}))


def _story_move_creates_internal_reprint(story, new_issue):
    if not story.story_id or not new_issue.issue_id:
        return False
    return Reprint.objects.filter(
        Q(target_id=story.story_id,
          origin_issue_id=new_issue.issue_id) |
        Q(origin_id=story.story_id,
          target_issue_id=new_issue.issue_id)).exists()


@permission_required('indexer.can_reserve')
def move_story_revision(request, id):
    """ move story revision between two issue revisions """
    story = get_object_or_404(StoryRevision, id=id)
    if request.user != story.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may move stories.')

    if story.changeset.issuerevisions.count() != 2:
        return render_error(
          request, 'Stories can only be moved between two issues.')

    if request.method != 'POST':
        return _cant_get(request)

    new_issue = story.changeset.issuerevisions.exclude(issue=story.issue).get()
    if _story_move_creates_internal_reprint(story, new_issue):
        return render_error(
            request, INTERNAL_REPRINT_ERROR, redirect=False)
    story.issue = new_issue.issue

    # In a two issue changeset (so far) one cannot add/edit reprints, but
    # reprint_revisions might exist from a move of the story before, free them.
    for reprint_revision in story.changeset.reprintrevisions.filter(
      target=story.story):
        _free_revision_lock(reprint_revision.reprint)
        reprint_revision.delete()
    for reprint_revision in story.changeset.reprintrevisions.filter(
      target_revision=story):
        _free_revision_lock(reprint_revision.reprint)
        reprint_revision.delete()
    for reprint_revision in story.changeset.reprintrevisions.filter(
      origin=story.story):
        _free_revision_lock(reprint_revision.reprint)
        reprint_revision.delete()
    for reprint_revision in story.changeset.reprintrevisions.filter(
      origin_revision=story):
        _free_revision_lock(reprint_revision.reprint)
        reprint_revision.delete()

    # Only when moving to a new variant or new issue do we need to handle
    # reprints. No reprint handling when in a change we move a sequence back,
    # which was moved in the change to the other side.
    if story.story and (not new_issue.issue
                        or new_issue.issue != story.story.issue):
        reprints = []
        for reprint in story.story.from_all_reprints.all():
            if _do_reserve(story.changeset.indexer,
                           reprint, 'reprint',
                           changeset=story.changeset):
                reprint_revision = reprint.revisions.get(
                  changeset__id=story.changeset.id)
                if new_issue.issue:
                    reprint_revision.target_issue = new_issue.issue
                    reprint_revision.target_revision = story
                    reprint_revision.target = None
                else:
                    # Keep reprint_revision.target so that the reprints
                    # show in the compare. Needs care in checks in save.
                    reprint_revision.target_issue = None
                    reprint_revision.target_revision = story
                reprint_revision.save()
                reprints.append(reprint_revision)
            else:
                for reprint_revision in reprints:
                    _free_revision_lock(reprint_revision.reprint)
                    reprint_revision.delete()
                return show_error_with_return(
                    request, 'Error while reserving reprints.',
                    story.changeset)
        for reprint in story.story.to_all_reprints.all():
            if _do_reserve(story.changeset.indexer,
                           reprint, 'reprint',
                           changeset=story.changeset):
                reprint_revision = reprint.revisions.get(
                  changeset__id=story.changeset.id)
                if new_issue.issue:
                    reprint_revision.origin_issue = new_issue.issue
                    reprint_revision.origin_revision = story
                    reprint_revision.origin = None
                else:
                    # Keep reprint_revision.origin so that the reprints
                    # show in the compare. Needs care in checks in save.
                    reprint_revision.origin_issue = None
                    reprint_revision.origin_revision = story
                reprint_revision.save()
                reprints.append(reprint_revision)
            else:
                for reprint_revision in reprints:
                    _free_revision_lock(reprint_revision.reprint)
                    reprint_revision.delete()
                return show_error_with_return(
                    request, 'Error while reserving reprints.',
                    story.changeset)

    story.sequence_number = new_issue.next_sequence_number()
    story.save()
    old_issue = story.changeset.issuerevisions.exclude(id=new_issue.id).get()

    _reorder_children(request, old_issue, old_issue.active_stories(),
                      'sequence_number', old_issue.active_stories(),
                      commit=True, unique=False)

    return HttpResponseRedirect(urlresolvers.reverse(
      'edit', kwargs={'id': story.changeset.id}))


@permission_required('indexer.can_reserve')
def move_cover(request, id, cover_id=None):
    """ move cover between two issue revisions """
    changeset = get_object_or_404(Changeset, id=id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may move covers in a changeset.')

    if changeset.issuerevisions.count() != 2:
        return render_error(
          request, 'Covers can only be moved between two issues.')

    if request.method != 'POST':
        covers = []
        for revision in changeset.issuerevisions.all():
            if revision.issue and revision.issue.has_covers():
                for image in get_image_tags_per_issue(
                  revision.issue,
                  "current covers", ZOOM_MEDIUM, as_list=True):
                    image.append(revision)
                    covers.append(image)
        return oi_render(
          request,
          'oi/edit/move_covers.html',
          {
              'changeset': changeset,
              'covers': covers,
              'table_width': UPLOAD_WIDTH
          })

    cover = get_object_or_404(Cover, id=cover_id)
    issue = changeset.issuerevisions.filter(issue=cover.issue)
    if not issue:
        return render_error(
          request, 'Cover does not belong to an issue of this changeset.')

    target = changeset.issuerevisions.exclude(issue=cover.issue).get()
    if target.variant_cover_status == VCS_Codes.NO_DIFFERENCE:
        return render_error(
          request, 'Covers cannot be moved to a variant with the variant '
                   'cover status "No Difference".')

    revision_lock = _lock_current(cover, changeset)
    if not revision_lock:
        return render_error(
          request, 'Cannot move the cover as it is already reserved.')

    # create cover revision
    revision = CoverRevision.objects.clone_revision(cover, changeset=changeset)

    return HttpResponseRedirect(urlresolvers.reverse(
      'edit', kwargs={'id': changeset.id}))


@permission_required('indexer.can_reserve')
def undo_move_cover(request, id, cover_id):
    changeset = get_object_or_404(Changeset, id=id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may undo cover moves in a changeset.')

    if request.method != 'POST':
        return _cant_get(request)
    # TODO FIXME
    cover_revision = get_object_or_404(CoverRevision, id=cover_id,
                                       changeset=changeset)
    _free_revision_lock(cover_revision.cover)
    cover_revision.delete()

    return HttpResponseRedirect(urlresolvers.reverse(
      'edit', kwargs={'id': changeset.id}))

##############################################################################
# Removing Items from a Changeset
##############################################################################


@permission_required('indexer.can_reserve')
def remove_story_revision(request, id):
    story = get_object_or_404(StoryRevision, id=id)
    if request.user != story.changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may remove stories.')

    # if user manually tries to permanently remove a sequence revision
    # that came from a pre-existing sequence, toggle the deleted flag
    # instead
    if story.source:
        return toggle_delete_story_revision(request, id)

    if request.method != 'POST':
        preview_story = PreviewStory.init(story)
        return oi_render(
          request, 'oi/edit/remove_story_revision.html',
          {
            'story': preview_story,
            'issue': story.issue
          })

    # we fully delete the freshly added sequence, but first check if a
    # comment is attached.
    if story.comments.count():
        comment = story.comments.latest('created')
        # might be set anyway. But if we don't set it we would get <span ...
        # in the response and we cannot mark a comment as safe.
        if not story.page_count:
            story.page_count_uncertain = True
        comment.text += '\nThe StoryRevision "%s" for which this comment was'\
                        ' entered was removed.' % show_revision_short(
                          story, markup=False)
        comment.revision_id = None
        comment.save()
    elif story.changeset.approver:
        # changeset already was submitted once since it has an approver
        # TODO not quite sure if we actually should add this comment
        story.changeset.comments.create(
          commenter=story.changeset.indexer,
          text='The StoryRevision "%s" was removed.'
               % show_revision_short(story, markup=False),
          old_state=story.changeset.state,
          new_state=story.changeset.state)
    story.delete()
    return HttpResponseRedirect(urlresolvers.reverse('edit',
                                kwargs={'id': story.changeset.id}))


def _detach_comments(revision):
    """
    Keep the comments of a revision that is about to be deleted.

    They stay on the changeset with a note, while the GenericRelation would
    delete them together with the revision. Returns how many there were.
    """
    comments = list(revision.comments.all())
    for comment in comments:
        comment.text += '\nThe %s "%s" for which this comment was entered ' \
                        'was removed.' % (
                          type(revision).__name__,
                          show_revision_short(revision, markup=False))
        comment.revision_id = None
        comment.save()
    return len(comments)


@permission_required('indexer.can_reserve')
def remove_variant_revision(request, id):
    """
    Remove a variant newly added to the issue edited in a changeset.

    Its sequences go with it and the changeset turns back into a plain
    edit of the base issue.
    """
    revision = get_object_or_404(IssueRevision, id=id)
    changeset = Changeset.objects.select_for_update().get(
      id=revision.changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may remove variants.')
    if changeset.state != states.OPEN:
        return render_error(
          request, 'This changeset is no longer open for editing.')
    if changeset.change_type != CTYPES['variant_add'] \
       or not revision.variant_of or revision.issue:
        return render_error(
          request, 'Only a new variant added to an issue can be removed.')
    if changeset.coverrevisions.exists():
        return render_error(
          request, 'Please undo the cover move before removing the variant.')
    stories = revision.ordered_story_revisions()
    if stories.filter(story__isnull=False).exists():
        return render_error(
          request, 'A sequence was moved to this variant. Please use Move To'
                   ' Other Issue to move it back before removing the variant.')

    if request.method != 'POST':
        names = [show_revision_short(story, markup=False) for story in stories]
        warning = ''
        if names:
            warning = 'These new sequences will be removed with it: %s' \
                      % '; '.join(names)
        return oi_render(
          request, 'oi/edit/confirm.html',
          {
            'type': 'Variant Removal',
            'header_text': 'Do you want to remove the new variant %s ?'
                           % revision.full_name(),
            'warning': warning,
            'url': urlresolvers.reverse('remove_variant_revision',
                                        kwargs={'id': id}),
            'cancel_button': 'Cancel',
            'confirm_button': 'removal of variant %s' % revision,
          })

    edit_url = urlresolvers.reverse('edit', kwargs={'id': changeset.id})
    if 'cancel' in request.POST:
        return HttpResponseRedirect(edit_url)

    for story in stories:
        _detach_comments(story)
    if not _detach_comments(revision) and changeset.approver:
        # changeset already was submitted once since it has an approver
        changeset.comments.create(
          commenter=changeset.indexer,
          text='The IssueRevision "%s" was removed.' % revision,
          old_state=changeset.state,
          new_state=changeset.state)
    # A sequence has no foreign key to its new variant, only issue=None. If
    # left behind, the approval would attach it to the base issue.
    stories.delete()
    revision.delete()
    changeset.change_type = CTYPES['issue']
    changeset.save()

    # Under variant_add the form of the base issue offers a variant name.
    # An issue without variants has none.
    base_revision = changeset.issuerevisions.get()
    if not base_revision.issue.active_variants().exists():
        base_revision.variant_name = ''
        base_revision.save()
    return HttpResponseRedirect(edit_url)


@permission_required('indexer.can_reserve')
def toggle_delete_story_revision(request, id):
    story = get_object_or_404(StoryRevision, id=id)
    if request.user != story.changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may delete or restore stories.')

    story.toggle_deleted()
    return HttpResponseRedirect(urlresolvers.reverse('edit',
                                kwargs={'id': story.changeset.id}))

##############################################################################
# Ongoing Reservations
##############################################################################


@permission_required('indexer.can_reserve')
def ongoing(request, user_id=None):
    """
    Handle the ongoing reservation, process the request and form and
    return with error or success message as appropriate.
    """
    if request.method != 'POST':
        return _cant_get(request)

    if request.user.ongoing_reservations.count() >= \
       request.user.indexer.max_ongoing:
        return render_error(
          request, 'You have reached the maximum number of '
          'ongoing reservations you can hold at this time.  If you are a new '
          'user this number is very low or even zero, but will increase as '
          'your first few changes are approved.',
          redirect=False)

    series = get_object_or_404(Series, id=request.POST['series'])
    if series.deleted or series.pending_deletion():
        return render_error(
          request, 'Cannot reserve issues '
          'since "%s" is deleted or pending deletion.' % series)

    if request.method == 'POST':
        form = OngoingReservationForm(request.POST)
        if form.is_valid():
            reservation = form.save(commit=False)
            reservation.indexer = request.user
            reservation.save()
            return HttpResponseRedirect(urlresolvers.reverse(
              'show_series', kwargs={'series_id': reservation.series.id}))
        else:
            return render_error(
              request, 'Something went wrong while reserving'
              ' the series. Please contact us if this error persists.')


def delete_ongoing(request, series_id):
    if request.method != 'POST':
        return render_error(
          request,
          'You must access this page through the proper form.')
    reservation = get_object_or_404(OngoingReservation, series=series_id)
    if request.user != reservation.indexer:
        return render_error(
          request,
          'Only the reservation holder may delete the reservation.')
    series = reservation.series
    reservation.delete()
    return HttpResponseRedirect(urlresolvers.reverse(
      'show_series', kwargs={'series_id': series.id}))

##############################################################################
# Reordering
##############################################################################


def _process_reorder_form(request, parent, sort_field, child_name,
                          child_class):
    """
    Pull out the order fields and process the child objects in a generic way.
    """

    reorder_map = {}
    reorder_list = []
    sort_code_set = set()
    input_regexp = re.compile(r'%s_(?P<%s_id>\d+)$' % (sort_field, child_name))
    child_group = '%s_id' % child_name

    for input in request.POST:
        m = input_regexp.match(input)
        if m:
            child_id = int(m.group(child_group))
            try:
                sort_code = float(request.POST[input])
            except ValueError:
                raise ViewTerminationError(render_error(
                  request, "%s must be a number", redirect=False))

            if sort_code in sort_code_set:
                raise ViewTerminationError(render_error(
                  request,
                  "Cannot have duplicate %ss: %f" % (sort_field, sort_code),
                  redirect=False))

            sort_code_set.add(sort_code)

            reorder_map[child_id] = sort_code
            reorder_list.append(child_id)

    def _compare_sort_input(a, b):
        diff = reorder_map[a] - reorder_map[b]
        if diff > 0:
            return 1
        if diff < 0:
            return -1
        return 0

    reorder_list.sort(key=lambda b: reorder_map[b])

    # Use in_bulk to ensure the specific issue order
    child_map = child_class.objects.in_bulk(reorder_list)
    return [child_map[child_id] for child_id in reorder_list]


@permission_required('indexer.can_approve')
def reorder_series(request, series_id):
    series = get_object_or_404(Series, id=series_id)
    if request.method != 'POST':
        return oi_render(
          request, 'oi/edit/reorder_series.html',
          {'series': series,
           'issue_list': [(i, None) for i in series.active_issues()]})

    try:
        issues = _process_reorder_form(request, series, 'sort_code',
                                       'issue', Issue)
        return _reorder_series(request, series, issues)
    except ViewTerminationError as vte:
        return vte.response


@permission_required('indexer.can_approve')
def reorder_series_by_key_date(request, series_id):
    if request.method != 'POST':
        return _cant_get(request)
    series = get_object_or_404(Series, id=series_id)

    issues = series.active_issues().order_by('key_date')
    return _reorder_series(request, series, issues)


@permission_required('indexer.can_approve')
def reorder_series_by_issue_number(request, series_id):
    if request.method != 'POST':
        return _cant_get(request)
    series = get_object_or_404(Series, id=series_id)

    reorder_map = {}
    reorder_list = []
    variant_counts = {}

    try:
        for issue in series.active_issues():
            number = int(issue.number)
            if number in reorder_list:
                if issue.variant_of:
                    if number in variant_counts:
                        variant_counts[number] += 1
                    else:
                        variant_counts[number] = 1
                    # there won't be more than 9999 variants...
                    number = float("%d.%04d" % (number,
                                                variant_counts[number]))
                else:
                    return render_error(
                      request,
                      "Cannot sort by issue with duplicate issue numbers: %i"
                      % number,
                      redirect=False)
            reorder_map[number] = issue
            reorder_list.append(number)

        reorder_list.sort()
        issues = [reorder_map[n] for n in reorder_list]
        return _reorder_series(request, series, issues)

    except ValueError:
        return render_error(
          request,
          "Cannot sort by issue numbers because they are not all whole "
          "numbers",
          redirect=False)


def _reorder_series(request, series, issues):
    """
    Internal method for actually changing the sort codes.
    Note that the 'issues' parameter may be either an ordered queryset
    or a plain list of issue objects.
    """

    # Note that _reorder_children actually performs the reordering, so it
    # is necessary even if we do not use the issue_list that it returns.
    # Do not move the call further down in this method.
    try:
        issue_list = _reorder_children(request, series, issues, 'sort_code',
                                       series.issue_set.all(),
                                       'commit' in request.POST,
                                       extras=series.issue_set.filter(
                                         deleted=True))
    except ViewTerminationError as vte:
        return vte.response

    if 'commit' in request.POST:
        set_series_first_last(series)
        return HttpResponseRedirect(urlresolvers.reverse(
          'show_series', kwargs={'series_id': series.id}))

    return oi_render(request, 'oi/edit/reorder_series.html',
                     {'series': series,
                      'issue_list': issue_list})


@permission_required('indexer.can_reserve')
def reorder_stories(request, issue_id, changeset_id):
    changeset = get_object_or_404(Changeset, id=changeset_id)
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may reorder stories.')

    # At this time, only existing issues can have their stories reordered.
    # This is analogous to issues needing to exist before stories can be added.
    issue_revision = changeset.issuerevisions.get(issue=issue_id)
    if request.method != 'POST':
        return oi_render(request, 'oi/edit/reorder_stories.html',
                         {'issue': issue_revision, 'changeset': changeset})

    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': changeset_id}))

    try:
        stories = _process_reorder_form(request, issue_revision,
                                        'sequence_number',
                                        'story', StoryRevision)
        _reorder_children(request, issue_revision, stories,
                          'sequence_number', issue_revision.active_stories(),
                          commit=True, unique=False)

        return HttpResponseRedirect(urlresolvers.reverse(
          'edit', kwargs={'id': changeset_id}))

    except ViewTerminationError as vte:
        return vte.response


@permission_required('indexer.can_reserve')
def reorder_characters(request, character_order_id):
    character_order_revision = get_object_or_404(CharacterOrderRevision,
                                                 id=character_order_id)
    changeset = character_order_revision.changeset
    if request.user != changeset.indexer:
        return render_error(
          request,
          'Only the reservation holder may reorder characters.')

    if request.method != 'POST':
        return oi_render(request, 'oi/edit/reorder_characters.html',
                         {'character_order': character_order_revision})

    if 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit_revision',
          kwargs={'id': character_order_revision.story_revision.id,
                  'model_name': 'story'}))

    try:
        order_code_boundary = request.POST['order_code_boundary']
        request_post = request.POST.copy()
        revision_characters = character_order_revision.character_revisions
        revision_character_ids = set(
            revision_characters.values_list('id', flat=True))
        removed_character_ids = []
        for key in request.POST:
            if key.startswith('order_code_') and key != 'order_code_boundary':
                value = request.POST[key]
                if value and float(value) >= float(order_code_boundary):
                    request_post.pop(key)
                    character_id = int(key.split('_')[-1])
                    if character_id in revision_character_ids:
                        removed_character_ids.append(character_id)
                        revision_character_ids.remove(character_id)
        if removed_character_ids:
            revision_characters.remove(*removed_character_ids)
        request.POST = request_post
        characters = _process_reorder_form(request, character_order_revision,
                                           'order_code',
                                           'character', StoryCharacterRevision)
        order = 0
        through_model = revision_characters.through
        current_through = {
            row.story_character_id: row
            for row in through_model.objects.filter(
                order=character_order_revision)
        }
        changed_through = []
        new_through = []
        for character in characters:
            through_instance = current_through.get(character.id)
            if through_instance is None:
                new_through.append(through_model(
                    order_id=character_order_revision.id,
                    story_character_id=character.id,
                    order_code=order,
                ))
            else:
                through_instance.order_code = order
                changed_through.append(through_instance)
            order += 1
        if changed_through:
            through_model.objects.bulk_update(changed_through, ['order_code'])
        if new_through:
            through_model.objects.bulk_create(new_through)
        if 'commit_and_changeset' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
              'edit', kwargs={'id': changeset.id}))
        return HttpResponseRedirect(urlresolvers.reverse(
          'edit_revision',
          kwargs={'id': character_order_revision.story_revision.id,
                  'model_name': 'story'}))

    except ViewTerminationError as vte:
        return vte.response


def _save_sort_field(child, sort_field):
    """
    Save only sort_field of child, and the time of the change if it keeps
    one: its row was read earlier, so the other columns may be older than
    what another request has committed.
    """
    fields = [sort_field]
    if any(field.name == 'modified'
           for field in child._meta.concrete_fields):
        fields.append('modified')
    child.save(update_fields=fields)


def _reorder_children(request, parent, children, sort_field, child_set,
                      commit, unique=True, skip=None, extras=None):
    """
    Internal function implementing reordering in a generic way.
    Note that "children" may be a list or a query_set, while "child_set"
    must be the query set as accessed through the parent object.
    This may be accessed in a non-standard way, which is why it must be
    passed separately.

    The "skip" parameter is new revision for which a gap should be left.
    If there is already a revision with this sequence number, then the gap
    must go before that revision.  The new revision's sort code should
    be updated if necessary for it to fit into the gap properly.
    """

    # TODO:  Ideally we would have a mixin class, reorderable, that would
    #        implement this, and all reorderables could be assumed to have
    #        a sort_code field and a get_children method instead of all of
    #        this getattr/setattr madness.  This is something we should look
    #        into once the more urgent features are complete.  Our design
    #        is far too procedural in this area.

    if unique:
        # There's a "unique together" constraint on series_id and sort_code in
        # the issue table, which is great for avoiding nonsensical sort_code
        # situations that we had in the old system, but annoying when updating
        # the codes.  Get around it by shifting the numbers down to starting
        # at one if they'll fit, or up above the current range if not.  Given
        # that the numbers were all set to consecutive ranges when we migrated
        # to this system, and this code always produces consecutive ranges, the
        # chances that we won't have room at one end or the other are very
        # slight.

        # Use child_set because children may be a list, not a query set.
        min = child_set.aggregate(Min(sort_field))['%s__min' % sort_field]
        max = child_set.aggregate(Max(sort_field))['%s__max' % sort_field]
        num_children = child_set.count()

        if num_children < min:
            current_code = 1
        elif num_children <= sys.maxsize - max:
            current_code = max + 1
        else:
            # This should be extremely rare, so let's not bother to
            # code our way out.
            raise ViewTerminationError(render_error(
              request,
              "Can't find room for rearranged sort codes, please contact "
              "an admin",
              redirect=False))
    else:
        # If there's no uniqueness constraints, always sort starting with zero.
        current_code = 0

    child_list = []
    found_skip = False
    for child in children:
        if skip is not None:
            skip_code = getattr(skip, sort_field)
            if not found_skip and current_code >= skip_code:
                found_skip = True
                setattr(skip, sort_field, current_code)
                current_code += 1
        if commit:
            setattr(child, sort_field, current_code)
            _save_sort_field(child, sort_field)
        else:
            child_list.append((child, current_code))
        current_code += 1

    # special case if there were no children and therefore for loop did nothing
    if not children and skip is not None:
        setattr(skip, sort_field, current_code)

    if commit and extras:
        for child in extras:
            setattr(child, sort_field, current_code)
            _save_sort_field(child, sort_field)
            current_code += 1

    return child_list


##############################################################################
# Queue Views
##############################################################################


@permission_required('indexer.can_reserve')
def show_queue(request, queue_name):
    kwargs = {}
    if 'editing' == queue_name:
        kwargs['indexer'] = request.user
        kwargs['state__in'] = states.ACTIVE
    elif 'pending' == queue_name:
        kwargs['state__in'] = (states.PENDING, states.DISCUSSED,
                               states.REVIEWING)
    elif 'reviews' == queue_name:
        kwargs['approver'] = request.user
        kwargs['state__in'] = (states.OPEN, states.DISCUSSED,
                               states.REVIEWING)
    elif 'covers' == queue_name:
        return show_cover_queue(request)
    elif 'approved' == queue_name:
        return show_approved(request)
    elif 'commented' == queue_name:
        return show_commented(request)
    elif 'editor_log' == queue_name:
        return show_editor_log(request)

    changes = Changeset.objects.filter(**kwargs).select_related(
      'indexer__indexer', 'approver__indexer')

    awards = changes.filter(change_type=CTYPES['award'])
    creators = changes.filter(change_type=CTYPES['creator'])
    creator_art_influences = changes.filter(
      change_type=CTYPES['creator_art_influence'])
    received_awards = changes.filter(change_type=CTYPES['received_award'])
    creator_memberships = changes.filter(
      change_type=CTYPES['creator_membership'])
    creator_non_comic_works = changes.filter(
      change_type=CTYPES['creator_non_comic_work'])
    creator_relations = changes.filter(change_type=CTYPES['creator_relation'])
    creator_schools = changes.filter(change_type=CTYPES['creator_school'])
    creator_signatures = changes.filter(
      change_type=CTYPES['creator_signature'])
    creator_degres = changes.filter(change_type=CTYPES['creator_degree'])
    publishers = changes.filter(
      change_type=CTYPES['publisher']) \
        .prefetch_related('publisherrevisions__previous_revision',
                          'publisherrevisions__country')
    indicia_publishers = changes.filter(
      change_type=CTYPES['indicia_publisher'])
    brand_groups = changes.filter(change_type=CTYPES['brand_group'])
    brands = changes.filter(change_type=CTYPES['brand'])
    brand_uses = changes.filter(change_type=CTYPES['brand_use'])
    printers = changes.filter(change_type=CTYPES['printer']) \
                      .prefetch_related('printerrevisions__previous_revision',
                                        'printerrevisions__country')
    indicia_printers = changes.filter(change_type=CTYPES['indicia_printer'])
    series = changes.filter(change_type=CTYPES['series'])\
                    .prefetch_related('seriesrevisions__series')
    series_bonds = changes.filter(change_type=CTYPES['series_bond'])
    issue_adds = changes.filter(change_type=CTYPES['issue_add']) \
                        .prefetch_related('issuerevisions__issue',
                                          'issuerevisions__series')
    issues = changes.filter(change_type__in=[CTYPES['issue'],
                                             CTYPES['variant_add'],
                                             CTYPES['two_issues']])\
                    .prefetch_related('issuerevisions__issue',
                                      'issuerevisions__variant_of',
                                      'issuerevisions__series',
                                      'issuerevisions__previous_revision')
    issue_bulks = changes.filter(change_type=CTYPES['issue_bulk'])
    covers = changes.filter(change_type=CTYPES['cover'])\
                    .prefetch_related('coverrevisions__previous_revision',
                                      'coverrevisions__cover')
    story_arcs = changes.filter(change_type=CTYPES['story_arc'])
    story_arc_relations = changes.filter(
      change_type=CTYPES['story_arc_relation'])
    features = changes.filter(change_type=CTYPES['feature'])
    feature_logos = changes.filter(change_type=CTYPES['feature_logo'])
    feature_relations = changes.filter(change_type=CTYPES['feature_relation'])
    universes = changes.filter(change_type=CTYPES['universe'])
    characters = changes.filter(change_type=CTYPES['character'])
    character_relations = changes.filter(
      change_type=CTYPES['character_relation'])
    groups = changes.filter(change_type=CTYPES['group'])
    group_relations = changes.filter(change_type=CTYPES['group_relation'])
    group_memberships = changes.filter(change_type=CTYPES['group_membership'])
    images = changes.filter(change_type=CTYPES['image'])
    countries = dict(Country.objects.values_list('id', 'code'))
    country_names = dict(Country.objects.values_list('id', 'name'))
    response = oi_render(
      request,
      'oi/queues/%s.html' % queue_name,
      {
        'queue_name': queue_name,
        'indexer': request.user,
        'states': states,
        'countries': countries,
        'country_names': country_names,
        'queue_empty': not changes.exists(),
        'data': [
          {
            'object_name': 'Awards',
            'object_type': 'award',
            'changesets': awards.order_by('modified', 'id')
          },
          {
            'object_name': 'Creators',
            'object_type': 'creator',
            'changesets': creators.order_by('modified', 'id')
                                  .annotate(
              country=Max('creatorrevisions__birth_country__id'))
          },
          {
            'object_name': 'Creator Signatures',
            'object_type': 'creator_signature',
            'changesets': creator_signatures.order_by('modified', 'id')
                                            .annotate(
              country=Max(
                'creatorsignaturerevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Publishers',
            'object_type': 'publisher',
            'changesets': publishers.order_by('modified', 'id')
                                    .annotate(
              country=Max('publisherrevisions__country__id')),
          },
          {
            'object_name': 'Indicia / Colophon Publishers',
            'object_type': 'indicia_publisher',
            'changesets': indicia_publishers.order_by('modified', 'id')
                                            .annotate(
              country=Max('indiciapublisherrevisions__country__id')),
          },
          {
            'object_name': 'Brand Groups',
            'object_type': 'brand_groups',
            'changesets': brand_groups.order_by('modified', 'id')
                                      .annotate(
              country=Max('brandgrouprevisions__parent__country__id')),
          },
          {
            'object_name': 'Brand Emblems',
            'object_type': 'brands',
            'changesets': brands.order_by('modified', 'id')
                                .annotate(
              country=Max('brandrevisions__group__parent__country__id')),
          },
          {
            'object_name': 'Brand Uses',
            'object_type': 'brand_uses',
            'changesets': brand_uses.order_by('modified', 'id')
                                    .annotate(
              country=Max('branduserevisions__publisher__country__id')),
          },
          {
            'object_name': 'Printers',
            'object_type': 'printer',
            'changesets': printers.order_by('modified', 'id')
                                  .annotate(
              country=Max('printerrevisions__country__id')),
          },
          {
            'object_name': 'Indicia Printers',
            'object_type': 'indicia_printer',
            'changesets': indicia_printers.order_by('modified', 'id')
                                          .annotate(
              country=Max('indiciaprinterrevisions__country__id')),
          },
          {
            'object_name': 'Series',
            'object_type': 'series',
            'changesets': series.order_by('modified', 'id')
                                .annotate(country=Max(
                                          'seriesrevisions__country__id')),
          },
          {
            'object_name': 'Features',
            'object_type': 'feature',
            'changesets': features.order_by('modified', 'id')
          },
          {
            'object_name': 'Feature Logos',
            'object_type': 'feature_logo',
            'changesets': feature_logos.order_by('modified', 'id')
          },
          {
            'object_name': 'Story Arcs',
            'object_type': 'story_arc',
            'changesets': story_arcs.order_by('modified', 'id')
          },
          {
            'object_name': 'Universes',
            'object_type': 'universe',
            'changesets': universes.order_by('modified', 'id')
          },
          {
            'object_name': 'Characters',
            'object_type': 'character',
            'changesets': characters.order_by('modified', 'id')
          },
          {
            'object_name': 'Groups',
            'object_type': 'group',
            'changesets': groups.order_by('modified', 'id')
          },
          {
            'object_name': 'Issue Skeletons',
            'object_type': 'issue',
            'changesets': issue_adds.order_by('modified', 'id')
                                    .annotate(
              country=Max('issuerevisions__series__country__id')),
          },
          {
            'object_name': 'Issue Bulk Changes',
            'object_type': 'issue',
            'changesets': issue_bulks.order_by('state', 'modified', 'id')
                                     .annotate(
              country=Max('issuerevisions__series__country__id')),
          },
          {
            'object_name': 'Issues',
            'object_type': 'issue',
            'changesets': issues.order_by('state', 'modified', 'id')
                                .annotate(
              country=Max('issuerevisions__series__country__id')),
          },
          {
            'object_name': 'Received Awards',
            'object_type': 'received_award',
            'changesets': received_awards.order_by('modified', 'id')
          },
          {
            'object_name': 'Creator Art Influences',
            'object_type': 'creator_art_influence',
            'changesets': creator_art_influences.order_by('modified',
                                                          'id')
                                                .annotate(
              country=Max(
                'creatorartinfluencerevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Creator Degrees',
            'object_type': 'creator_degree',
            'changesets': creator_degres.order_by('modified', 'id')
                                        .annotate(
              country=Max(
                'creatordegreerevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Creator Memberships',
            'object_type': 'creator_membership',
            'changesets': creator_memberships.order_by('modified', 'id')
                                             .annotate(
              country=Max(
                'creatormembershiprevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Creator Non Comic Works',
            'object_type': 'creator_non_comic_work',
            'changesets': creator_non_comic_works.order_by('modified', 'id')
                                                 .annotate(
              country=Max(
                'creatornoncomicworkrevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Creator Relations',
            'object_type': 'creator_relation',
            'changesets': creator_relations.order_by('modified', 'id')
                                           .annotate(
              country=Max(
                'creatorrelationrevisions__from_creator__birth_country__id'))
          },
          {
            'object_name': 'Creator Schools',
            'object_type': 'creator_school',
            'changesets': creator_schools.order_by('modified', 'id')
                                         .annotate(
              country=Max(
                'creatorschoolrevisions__creator__birth_country__id'))
          },
          {
            'object_name': 'Series Bonds',
            'object_type': 'series_bond',
            'changesets': series_bonds.order_by('modified', 'id')
                                      .annotate(
              country=Max('seriesbondrevisions__origin__country__id')),
          },
          {
            'object_name': 'Feature Relations',
            'object_type': 'feature_relation',
            'changesets': feature_relations.order_by('modified', 'id')
          },
          {
            'object_name': 'Story Arc Relations',
            'object_type': 'story_arc_relation',
            'changesets': story_arc_relations.order_by('modified', 'id')
          },
          {
            'object_name': 'Character Relations',
            'object_type': 'character_relation',
            'changesets': character_relations.order_by('modified', 'id')
          },
          {
            'object_name': 'Group Relations',
            'object_type': 'group_relation',
            'changesets': group_relations.order_by('modified', 'id')
          },
          {
            'object_name': 'Group Memberships',
            'object_type': 'group_membership',
            'changesets': group_memberships.order_by('modified', 'id')
          },
          {
            'object_name': 'Covers',
            'object_type': 'cover',
            'changesets': covers.order_by('state', 'modified', 'id')
                                .annotate(
              country=Max('coverrevisions__issue__series__country__id')),
          },
          {
            'object_name': 'Images',
            'object_type': 'image',
            'changesets': images.order_by('state', 'modified', 'id'),
          },
        ],
      }
    )
    response['Cache-Control'] = "no-cache, no-store, max-age=0," \
                                " must-revalidate"
    return response


class ChangesetTypeFilter(FilterSet):
    choices = [[v, k] for k, v in CTYPES.items() if k not in ['unknown',]]
    change_type = MultipleChoiceFilter(choices=choices,
                                       label='Change Type')

    class Meta:
        model = Changeset
        fields = ['change_type',]


class EditorLogFilter(ChangesetTypeFilter):
    indexer = ChoiceFilter(label='Indexer', empty_label='All indexers')

    def __init__(self, *args, editor, **kwargs):
        """
        Offer the indexers of the changes in the log, with the current
        mentees of the editor in a group of their own on top.
        """
        super().__init__(*args, **kwargs)
        users = User.objects.filter(id__in=self.queryset.values('indexer'))\
                            .select_related('indexer')\
                            .order_by('last_name', 'first_name')
        mentees, others = [], []
        for user in users:
            mentee = user.indexer.is_new and \
                user.indexer.mentor_id == editor.id
            (mentees if mentee else others).append((user.id,
                                                    str(user.indexer)))
        choices = others
        if mentees:
            choices = [('Your mentees', mentees), ('Other indexers', others)]
        self.filters['indexer'].extra['choices'] = choices


@login_required
def show_approved(request):

    changes = Changeset.objects.order_by('-modified')\
                       .filter(state=(states.APPROVED), indexer=request.user)

    filter = ChangesetTypeFilter(request.GET, changes)
    changes = filter.qs

    request_get = request.GET.copy()
    request_get.pop('page', None)
    request_get.pop('submit', None)
    query_string = request_get.urlencode()

    return paginate_response(
      request,
      changes,
      'oi/queues/approved.html',
      {'CTYPES': CTYPES, 'EDITING': True, 'queue_name': 'approved',
       'filter_form': filter.form,
       'query_string': query_string},
      per_page=50)


@login_required
def show_commented(request):
    commented = ChangesetComment.objects.exclude(text__in=['', 'Editing'])\
                                        .filter(changeset__migrated=False,
                                                commenter=request.user)

    deny = ChangesetComment.objects.exclude(text='')\
                                   .filter(changeset__indexer=request.user,
                                           commenter=F('changeset__approver'))

    comments = list(commented.values_list('id', flat=True)) + \
        list(deny.values_list('id', flat=True))

    changes = Changeset.objects.filter(comments__id__in=comments)\
                               .annotate(last_remark=Max('comments__created'))\
                               .distinct().order_by('-last_remark')\
                               .select_related('approver__indexer',
                                               'indexer__indexer')
    filter = EditorLogFilter(request.GET, changes, editor=request.user)
    changes = filter.qs

    request_get = request.GET.copy()
    request_get.pop('page', None)
    request_get.pop('submit', None)
    query_string = request_get.urlencode()

    return paginate_response(
      request,
      changes,
      'oi/queues/commented.html',
      {'CTYPES': CTYPES, 'EDITING': True, 'queue_name': 'commented',
       'filter_form': filter.form, 'query_string': query_string},
      per_page=50)


@login_required
def show_editor_log(request):
    changed_states = set(states.CLOSED+states.ACTIVE)
    changed_states.remove(states.REVIEWING)
    changes = Changeset.objects.order_by('-modified')\
                       .filter(comments__old_state=states.REVIEWING,
                               comments__new_state__in=changed_states,
                               comments__commenter=request.user)\
                       .exclude(indexer=request.user).distinct()
    filter = EditorLogFilter(request.GET, changes, editor=request.user)
    changes = filter.qs

    # TODO: check again with django 5
    request_get = request.GET.copy()
    request_get.pop('page', None)
    request_get.pop('submit', None)
    query_string = request_get.urlencode()

    return paginate_response(
      request,
      changes,
      'oi/queues/editor_log.html',
      {'CTYPES': CTYPES, 'EDITING': True, 'queue_name': 'editor_log',
       'filter_form': filter.form, 'query_string': query_string},
      per_page=50)


@login_required
def show_cover_queue(request):
    covers = Changeset.objects.filter(
      state__in=(states.PENDING, states.DISCUSSED, states.REVIEWING),
      change_type=CTYPES['cover']).select_related('indexer__indexer',
                                                  'approver__indexer')

    # TODO: Figure out optimal table width and/or make it user controllable.
    table_width = 5

    return paginate_response(
      request,
      covers,
      'oi/queues/covers.html',
      {'table_width': table_width, 'EDITING': True, 'queue_name': 'covers'},
      per_page=50,
      callback_key='tags',
      callback=get_preview_image_tags_per_page)


def compare(request, id):
    changeset = get_object_or_404(Changeset.objects
                                  .prefetch_related('comments__commenter'),
                                  id=id)

    if changeset.inline():
        revision = changeset.inline_revision()
    elif changeset.change_type in [CTYPES['issue'], CTYPES['issue_add'],
                                   CTYPES['issue_bulk'], CTYPES['variant_add'],
                                   CTYPES['two_issues']]:
        revision = changeset.issuerevisions.all()[0]
    elif changeset.change_type == CTYPES['series_bond']:
        revision = changeset.seriesbondrevisions.all()[0]
    else:
        # never reached at the moment
        raise NotImplementedError

    model_name = revision.source_name
    if model_name == 'cover':
        return cover_compare(request, changeset, revision)
    if model_name == 'image':
        return image_compare(request, changeset, revision)

    revision.compare_changes()

    if model_name == 'creator_signature':
        if changeset.imagerevisions.exists():
            return image_compare(request, changeset,
                                 changeset.imagerevisions.get(), revision)
    if model_name == 'feature_logo':
        if changeset.imagerevisions.exists():
            return image_compare(request, changeset,
                                 changeset.imagerevisions.get(), revision)
    if model_name == 'brand':
        if changeset.imagerevisions.exists():
            return image_compare(request, changeset,
                                 changeset.imagerevisions.get(), revision)
    if changeset.change_type == CTYPES['issue_add'] \
       and not (changeset.issuerevisions.count() == 1 and
                changeset.issuerevisions.get().variant_of is not None):
        template = 'oi/edit/compare_issue_skeletons.html'
    elif changeset.change_type == CTYPES['issue_bulk']:
        template = 'oi/edit/compare_bulk_issue.html'
    else:
        template = 'oi/edit/compare.html'

    prev_rev = revision.previous()
    post_rev = revision.posterior()
    field_list = revision.field_list()
    sourced_fields = None
    group_sourced_fields = None
    moved_issues = None
    revisions_before = []
    revisions_after = []
    # eliminate fields that shouldn't appear in the compare
    if model_name == 'series':
        if not revision.imprint and \
          (prev_rev is None or prev_rev.imprint is None):
            field_list.remove('imprint')
        if not revision.format and (prev_rev is None
                                    or not prev_rev.format):
            field_list.remove('format')
        if not (revision.publication_notes or prev_rev and
                prev_rev.publication_notes):
            field_list.remove('publication_notes')
    elif model_name in ['indicia_publisher']:
        field_list.remove('parent')
    elif model_name == 'issue':
        moved_issues = _moved_issues(revision)
        if changeset.change_type == CTYPES['issue_bulk'] or \
           changeset.change_type == CTYPES['issue_add'] and \
           changeset.issuerevisions.count() > 1:
            field_list.remove('number')
            field_list.remove('notes')
            field_list.remove('year_on_sale')
            field_list.remove('month_on_sale')
            field_list.remove('day_on_sale')
            field_list.remove('on_sale_date_uncertain')
            if changeset.change_type == CTYPES['issue_bulk']:
                field_list.remove('title')
                field_list.remove('isbn')
                field_list.remove('barcode')
            else:
                field_list.remove('after')
                field_list.remove('publication_date')
                field_list.remove('key_date')
    elif changeset.change_type == CTYPES['creator']:
        sourced_fields = _get_creator_sourced_fields()
        sourced_fields['birth_date'] = 'birth_date'
        sourced_fields['death_date'] = 'death_date'
        group_sourced_fields = {'birth_city_uncertain': 'birth_place',
                                'death_city_uncertain': 'death_place'}
        creator_name_revisions = changeset.creatornamedetailrevisions.all()
        for creator_name_revision in creator_name_revisions:
            revisions_before.append(creator_name_revision)
    elif changeset.change_type == CTYPES['creator_membership']:
        sourced_fields = {'': 'membership_year_ended_uncertain'}
    elif changeset.change_type == CTYPES['received_award']:
        sourced_fields = {'': 'award_year_uncertain'}
    elif changeset.change_type in [CTYPES['creator_art_influence'],
                                   CTYPES['creator_degree'],
                                   CTYPES['creator_non_comic_work'],
                                   CTYPES['creator_relation'],
                                   CTYPES['creator_school'],
                                   CTYPES['creator_signature']]:
        sourced_fields = {'': 'notes'}
    elif changeset.change_type == CTYPES['character']:
        character_name_revisions = changeset.characternamedetailrevisions.all()
        for character_name_revision in character_name_revisions:
            revisions_before.append(character_name_revision)
    elif changeset.change_type == CTYPES['group']:
        group_name_revisions = changeset.groupnamedetailrevisions.all()
        for group_name_revision in group_name_revisions:
            revisions_before.append(group_name_revision)
    elif changeset.change_type == CTYPES['feature']:
        feature_name_revisions = changeset.featurenamedetailrevisions.all()
        for feature_name_revision in feature_name_revisions:
            revisions_before.append(feature_name_revision)
    for revision_before in revisions_before:
        revision_before.compare_changes()
    for revision_after in revisions_after:
        revision_after.compare_changes()

    response = oi_render(request, template,
                         {'changeset': changeset,
                          'revision': revision,
                          'revisions_before': revisions_before,
                          'revisions_after': revisions_after,
                          'prev_rev': prev_rev,
                          'post_rev': post_rev,
                          'changeset_type': model_name.replace('_', ' '),
                          'model_name': model_name,
                          'states': states,
                          'field_list': field_list,
                          'sourced_fields': sourced_fields,
                          'group_sourced_fields': group_sourced_fields,
                          'moved_issues': moved_issues,
                          'source_fields': ['source_description',
                                            'source_type'],
                          'CTYPES': CTYPES},
                         )
    response['Cache-Control'] = "no-cache, no-store, max-age=0," \
                                " must-revalidate"
    return response


def get_cover_width(name):
    try:
        source_name = glob.glob(name)[0]
    except ValueError:
        if settings.BETA:
            return "'none given'"
        else:
            raise
    im = pyImage.open(source_name)
    cover_width = im.size[0]
    return cover_width


@login_required
def cover_compare(request, changeset, revision):
    '''
    Compare page for covers.
    - show uploaded cover
    - for replacement show former cover
    - for other active uploads show other existing and active covers
    '''
    if revision.deleted or revision.cover and revision.cover.deleted is True:
        cover_tag = get_image_tag(revision.cover, "deleted cover", ZOOM_LARGE)
    else:
        cover_tag = get_preview_image_tag(revision, "uploaded cover",
                                          ZOOM_LARGE, request=request)
    kwargs = {'changeset': changeset,
              'revision': revision,
              'cover_tag': cover_tag,
              'table_width': 5,
              'states': states,
              'settings': settings}
    if revision.is_wraparound:
        kwargs['cover_front_tag'] = get_preview_image_tag(
          revision, "uploaded cover", ZOOM_MEDIUM, request=request)
    if revision.is_replacement:
        # change this to use cover.previous() once we are using
        # cover.reserved = True for cover replacements and
        # cleared out cover uploads from editing limbo
        # possible problem scenario:
        # replacement a) is retracted/sent back
        # replacement b) is submitted and approved
        # replacement a) is submitted and approved
        # then the order would be wrong
        old_cover = CoverRevision.objects.filter(
          cover=revision.cover,
          created__lt=revision.created,
          changeset__change_type=CTYPES['cover'],
          changeset__state=states.APPROVED).order_by('-created')[0]
        kwargs['old_cover'] = old_cover
        kwargs['old_cover_tag'] = get_preview_image_tag(
          old_cover, "replaced cover", ZOOM_LARGE, request=request)
        if old_cover.is_wraparound:
            kwargs['old_cover_front_tag'] = get_preview_image_tag(
              old_cover, "replaced cover", ZOOM_MEDIUM, request=request)

        if old_cover.created <= settings.NEW_SITE_COVER_CREATION_DATE:
            # uploaded file too old, not stored, we have width 400
            kwargs['old_cover_width'] = 400
        else:
            kwargs['old_cover_width'] = get_cover_width("%s/uploads/%d_%s*" % (
              old_cover.cover.base_dir(),
              old_cover.cover.id,
              old_cover.changeset.created.strftime('%Y%m%d_%H%M%S')))

    if revision.deleted:
        kwargs['old_cover'] = CoverRevision.objects.filter(
          cover=revision.cover, created__lt=revision.created,
          changeset__state=states.APPROVED).order_by('-created')[0]

    if revision.changeset.state in states.ACTIVE:
        if revision.issue.has_covers() or revision.issue.variant_covers() or \
          (revision.issue.variant_of and
           revision.issue.variant_of.has_covers()):
            # no issuerevision, so no variant upload,
            # but covers exist for issue
            if revision.issue.has_covers() and not \
              revision.changeset.issuerevisions.count():
                kwargs['additional'] = True
            current_covers = []
            current_cover_set = revision.issue.active_covers() | \
                revision.issue.variant_covers()
            if revision.is_replacement or revision.deleted:
                current_cover_set = current_cover_set.exclude(
                  id=revision.cover.id)
            for cover in current_cover_set:
                current_covers.append([cover, get_image_tag(cover,
                                       "current cover", ZOOM_MEDIUM)])
            kwargs['current_covers'] = current_covers
        cover_revisions = CoverRevision.objects.filter(
          issue=revision.issue) | CoverRevision.objects.filter(
          issue=revision.issue.variant_of) | CoverRevision.objects.filter(
          issue__in=revision.issue.variant_set.all())
        cover_revisions = cover_revisions.exclude(
          id=revision.id).filter(cover=None)\
                         .filter(changeset__state__in=states.ACTIVE) \
                         .order_by('created')
        if len(cover_revisions):
            pending_covers = []
            for cover in cover_revisions:
                pending_covers.append([cover, get_preview_image_tag(cover,
                                       "pending cover", ZOOM_MEDIUM)])
            kwargs['pending_covers'] = pending_covers
        kwargs['pending_variant_adds'] = Changeset.objects.filter(
          issuerevisions__variant_of=revision.issue,
          state__in=[states.PENDING, states.REVIEWING],
          change_type__in=[CTYPES['issue_add'],
                           CTYPES['variant_add']])
        # TODO This doesn't include the case of a variant with a
        # deleted cover scan.
        kwargs['variants_without_covers'] = revision.issue.variant_set\
                                                    .filter(cover=None)

        if revision.deleted is False:
            kwargs['cover_width'] = get_cover_width(revision.base_dir() +
                                                    str(revision.id) + '*')
    else:
        if revision.created <= settings.NEW_SITE_COVER_CREATION_DATE:
            # uploaded file too old, not stored, we have width 400
            kwargs['cover_width'] = 400
        elif revision.deleted is False:
            if revision.changeset.state == states.DISCARDED:
                kwargs['cover_width'] = get_cover_width(revision.base_dir() +
                                                        str(revision.id) + '*')
            else:
                kwargs['cover_width'] = get_cover_width("%s/uploads/%d_%s*" % (
                  revision.cover.base_dir(),
                  revision.cover.id,
                  revision.changeset.created.strftime('%Y%m%d_%H%M%S')))

    response = oi_render(request, 'oi/edit/compare_cover.html', kwargs)
    response['Cache-Control'] = "no-cache, no-store, max-age=0," \
                                " must-revalidate"
    return response


def image_compare(request, changeset, revision, extra_revision=None):
    '''
    Compare page for images.
    - show uploaded image
    - for replacement show former image
    '''
    # for non-portraits, request.user should be authenticated
    # for portraits we always show the changeset for source and attribution
    if not request.user.is_authenticated and revision.type.id != 4:
        return redirect(f"{settings.LOGIN_URL}?next={request.path}")
    image_tag = get_preview_generic_image_tag(revision, "uploaded image")
    kwargs = {'changeset': changeset,
              'revision': revision,
              'extra_revision': extra_revision,
              'image_tag': image_tag,
              'states': states,
              'settings': settings}
    if extra_revision:
        kwargs['prev_rev'] = extra_revision.previous()
        kwargs['post_rev'] = extra_revision.posterior()
        kwargs['field_list'] = extra_revision.field_list()
        if changeset.change_type == CTYPES['creator_signature']:
            sourced_fields = {'': 'notes'}
            kwargs['sourced_fields'] = sourced_fields
            kwargs['source_fields'] = ['source_description', 'source_type']

    if changeset.state != states.APPROVED and revision.type.unique \
       and not extra_revision:
        if Image.objects.filter(
          content_type=ContentType.objects.get_for_model(revision.object),
          object_id=revision.object.id, type=revision.type, deleted=False)\
          .count():
            kwargs['double_upload'] = '%s has an %s. Additional images ' \
              'cannot be uploaded, only replacements are possible.' \
              % (revision.object, revision.type.description)

    if revision.is_replacement:
        replaced_image = revision.previous()
        kwargs['replaced_image'] = replaced_image
        kwargs['replaced_image_tag'] = get_preview_generic_image_tag(
                                        replaced_image, "replaced image")
        if changeset.state != states.APPROVED:
            kwargs['replaced_image_marked'] = revision.image.marked
            kwargs['replaced_image_file'] = revision.image.image_file
        else:
            kwargs['replaced_image_file'] = replaced_image.image_file

    response = oi_render(request, 'oi/edit/compare_image.html', kwargs)
    response['Cache-Control'] = "no-cache, no-store, max-age=0," \
                                " must-revalidate"
    return response


@login_required
def preview(request, id, model_name):
    revision = get_object_or_404(REVISION_CLASSES[model_name], id=id)

    if model_name in ['publisher', 'indicia_publisher', 'brand_group',
                      'brand', 'printer', 'indicia_printer', 'series',
                      'issue', 'award', 'creator', 'character',
                      'universe',
                      'received_award', 'creator_art_influence',
                      'creator_degree', 'creator_membership',
                      'creator_non_comic_work', 'creator_school']:
        # TODO the model specific settings very likely should be methods
        #      on the revision
        if model_name == 'brand':
            # fake for brand emblems the group_set
            if revision.source:
                model_object = PreviewBrand(revision.source)
                for field in revision._get_irregular_fields():
                    setattr(model_object, field,
                            getattr(revision.source, field))
            else:
                model_object = PreviewBrand()
            model_object._group = revision.group
        elif model_name == 'issue':
            # TODO add and use PreviewIssue.init
            if revision.source:
                model_object = PreviewIssue(revision.source)
                model_object.sort_code = revision.source.sort_code
            else:
                model_object = PreviewIssue()
                model_object.after = revision.after
            model_object.issuerevisions = revision.changeset.issuerevisions
            model_object.storyrevisions = revision.changeset.storyrevisions
            model_object.series = revision.series
            model_object.revision = revision
            model_object.on_sale_date = on_sale_date_as_string(revision)
            model_object.valid_isbn = validated_isbn(revision.isbn)
            # on preview show all story types
            request.GET = request.GET.copy()
            request.GET['issue_detail'] = 2
        elif model_name == 'character':
            model_object = PreviewCharacter()
            model_object.revision = revision
        elif model_name == 'creator':
            model_object = PreviewCreator()
            model_object.revision = revision
        elif model_name == 'received_award':
            model_object = PreviewReceivedAward()
            model_object.revision = revision
        elif model_name == 'creator_art_influence':
            model_object = PreviewCreatorArtInfluence()
            model_object.revision = revision
        elif model_name == 'creator_degree':
            model_object = PreviewCreatorDegree()
            model_object.revision = revision
        elif model_name == 'creator_membership':
            model_object = PreviewCreatorMembership()
            model_object.revision = revision
        elif model_name == 'creator_non_comic_work':
            model_object = PreviewCreatorNonComicWork()
            model_object.revision = revision
        elif model_name == 'creator_school':
            model_object = PreviewCreatorSchool()
            model_object.revision = revision
        else:
            if revision.source:
                model_object = revision.source
            else:
                model_object = revision.source_class()
        if not revision.source:
            # this of course depends on there being no valid data with id 0
            model_object.id = 0
        else:
            model_object.id = revision.source.id
        revision._copy_fields_to(model_object)
        # keywords are a TextField for the revision, but a M2M-relation
        # for the model, overwrite for preview.
        # TODO should all have keywords ?
        if model_name not in ['award', 'creator', 'received_award',
                              'creator_art_influence', 'creator_degree',
                              'creator_membership', 'creator_non_comic_work',
                              'creator_school', 'universe']:
            model_object.keywords = revision.keywords
            if revision.keywords:
                model_object.has_keywords = True
            else:
                model_object.has_keywords = False
        return globals()['show_%s' % (model_name)](request, model_object, True)
    return render_error(request,
                        'No preview for "%s" revisions.' % model_name)

##############################################################################
# Mentoring
##############################################################################


@permission_required('indexer.can_contact')
def contacting(request):
    users = User.objects.filter(indexer__opt_in_email=True) \
                           .filter(is_active=True) \
                           .order_by('-date_joined') \
                           .select_related('indexer__country')

    return oi_render(
      request, 'oi/queues/contacting.html',
      {
        'users': users,
      })


@permission_required('indexer.can_mentor')
def mentoring(request):
    max_show_new = 50
    new_indexers = User.objects.filter(indexer__mentor=None) \
                       .filter(indexer__is_new=True) \
                       .filter(is_active=True) \
                       .order_by('-date_joined') \
                       .select_related('indexer__country')[:max_show_new]
    my_mentees = User.objects.filter(indexer__mentor=request.user) \
                             .filter(indexer__is_new=True) \
                             .select_related('indexer__country')
    mentees = User.objects.exclude(indexer__mentor=None) \
                          .filter(indexer__is_new=True) \
                          .exclude(indexer__mentor=request.user) \
                          .order_by('date_joined') \
                          .select_related('indexer__mentor__indexer',
                                          'indexer__country')

    return oi_render(
      request, 'oi/queues/mentoring.html',
      {
        'new_indexers': new_indexers,
        'my_mentees': my_mentees,
        'mentees': mentees,
        'max_show_new': max_show_new,
        'queue_name': 'mentoring',
      })


@permission_required('indexer.can_reserve')
def add_award(request):
    return add_generic(request, 'award')


@permission_required('indexer.can_reserve')
def add_creator_award(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add Award for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'GET':
        award_form = ReceivedAwardRevisionForm()

    elif request.method == 'POST':
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
                    'show_creator', kwargs={'creator_id': creator_id}))

        award_form = ReceivedAwardRevisionForm(
                request.POST or None,
                request.FILES or None,
        )
        if award_form.is_valid():
            changeset = Changeset(indexer=request.user, state=states.OPEN,
                                  change_type=CTYPES['received_award'])
            changeset.save()
            revision = award_form.save(commit=False)
            revision.save_added_revision(
              changeset=changeset,
              recipient=creator,
              award=award_form.cleaned_data['award'])
            revision.save()

            process_data_source(award_form, '', changeset,
                                sourced_revision=revision)

            return submit(request, changeset.id)

    context = {'form': award_form,
               'object_name': 'Award of a Creator',
               'object_url': urlresolvers.reverse('add_creator_award',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_received_award(request, award_id, model_name, id):
    award = get_object_or_404(Award, id=award_id)

    if award.pending_deletion():
        return render_error(request, 'Cannot add to Award "%s" since the '
                                     'record is pending deletion.' % award)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse('show_award',
                                    kwargs={'award_id': award_id}))

    form = get_received_award_revision_form(user=request.user)(request.POST
                                                               or None)

    if model_name == 'story':
        selected_object = get_object_or_404(Story, id=id)
    elif model_name == 'issue':
        selected_object = get_object_or_404(Issue, id=id)
    elif model_name == 'series':
        selected_object = get_object_or_404(Series, id=id)
    else:
        raise NotImplementedError

    if form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['received_award'])
        changeset.save()
        revision = form.save(commit=False)
        revision.save_added_revision(changeset=changeset,
                                     recipient=selected_object,
                                     award=award)
        revision.save()

        process_data_source(form, '', changeset,
                            sourced_revision=revision)

        return submit(request, changeset.id)

    extra_adding_info = 'the Award: %s for %s: %s' % (award,
                                                      model_name.capitalize(),
                                                      selected_object)

    return oi_render(
      request,
      'oi/edit/add_frame.html',
      {'action_label': 'Submit new received award',
       'form': form,
       'extra_adding_info': extra_adding_info,
       'object_url': urlresolvers.reverse('add_received_award',
                                          kwargs={'award_id': award.id,
                                                  'model_name': model_name,
                                                  'id': selected_object.id}),
       })


@permission_required('indexer.can_reserve')
def process_award_recipient(request, data, object_type, selected_id):
    if request.method != 'POST':
        return _cant_get(request)
    if 'cancel' in request.POST:
        return HttpResponseRedirect(
          urlresolvers.reverse('show_award',
                               kwargs={'id': data['award_id']}))

    return HttpResponseRedirect(
      urlresolvers.reverse('add_received_award',
                           kwargs={'award_id': data['award_id'],
                                   'model_name': object_type,
                                   'id': selected_id}))


@permission_required('indexer.can_reserve')
def select_award_recipient(request, award_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    award = get_object_or_404(Award, id=award_id)
    heading = 'Select recipient for an %s award' % (esc(award))

    data = {'award_id': award_id,
            'story': True,
            'issue': True,
            'series': True,
            'heading': heading,
            'target': 'a story, issue, or series',
            'return': 'process_award_recipient',
            'cancel': urlresolvers.reverse('show_award',
                                           kwargs={'award_id': award_id})}
    select_key = store_select_data(request, None, data)
    return HttpResponseRedirect(urlresolvers.reverse('select_object',
                                kwargs={'select_key': select_key}))


@permission_required('indexer.can_reserve')
def add_creator(request):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(reverse('add'))

    creator_form = get_creator_revision_form(user=request.user)(request.POST
                                                                or None)
    form_class = get_date_revision_form(user=request.user,
                                        date_help_links=CREATOR_HELP_LINKS)
    birth_date_form = form_class(request.POST or None, prefix='birth_date')
    death_date_form = form_class(request.POST or None, prefix='death_date')

    creator_names_formset = CreatorRevisionFormSet(request.POST or None)
    external_link_formset = ExternalLinkRevisionFormSet(request.POST or None)

    if not creator_form.is_valid() or not creator_names_formset.is_valid()\
       or not birth_date_form.is_valid() or not death_date_form.is_valid()\
       or not external_link_formset.is_valid():
        birth_date_form.fields['date'].label = 'Birth date'
        death_date_form.fields['date'].label = 'Death date'

        context = {'form': creator_form,
                   'creator_names_formset': creator_names_formset,
                   'birth_date_form': birth_date_form,
                   'death_date_form': death_date_form,
                   'external_link_formset': external_link_formset,
                   'object_name': 'Creator',
                   'object_url': urlresolvers.reverse('add_creator'),
                   'action_label': 'Submit new',
                   'mode': 'new',
                   'settings': settings}
        return oi_render(request, 'oi/edit/add_frame.html', context)

    changeset = Changeset(indexer=request.user, state=states.OPEN,
                          change_type=CTYPES['creator'])
    changeset.save()
    revision = creator_form.save(commit=False)
    revision.save_added_revision(changeset=changeset)
    revision.gcd_official_name = "Dummy"
    extra_forms = {'creator_names_formset': creator_names_formset,
                   'birth_date_form': birth_date_form,
                   'death_date_form': death_date_form,
                   'external_link_formset': external_link_formset
                   }
    revision.process_extra_forms(extra_forms)

    for field in _get_creator_sourced_fields():
        process_data_source(creator_form, field, revision.changeset,
                            sourced_revision=revision)
    return submit(request, changeset.id)


@permission_required('indexer.can_reserve')
def add_creator_signature(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add a Signature for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
            'show_creator', kwargs={'creator_id': creator_id}))

    signature_form = CreatorSignatureRevisionForm(request.POST or None,
                                                  request.FILES or None)

    if signature_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['creator_signature'])
        changeset.save()

        revision = signature_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, creator=creator)
        revision.save()
        if revision.image_revision:
            revision.image_revision.changeset = changeset
            revision.image_revision.object_id = revision.id
            revision.image_revision.content_type = ContentType\
                                   .objects.get_for_model(revision)
            revision.image_revision.save()

        process_data_source(signature_form, '', changeset,
                            sourced_revision=revision)
        return submit(request, changeset.id)

    context = {'form': signature_form,
               'object_name': 'Signature of a Creator',
               'object_url': urlresolvers.reverse('add_creator_signature',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_relation(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add Relation for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
                'show_creator', kwargs={'creator_id': creator_id}))

    initial = {}
    initial['from_creator'] = CreatorNameDetail.objects.get(
      creator__id=creator.id, is_official_name=True, deleted=False).id

    relation_form = CreatorRelationRevisionForm(request.POST or None,
                                                initial=initial)

    if relation_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['creator_relation'])
        changeset.save()

        revision = relation_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, creator=creator)
        relation_form.save_m2m()
        revision.save()

        process_data_source(relation_form, '', changeset,
                            sourced_revision=revision)

        return submit(request, changeset.id)

    context = {'form': relation_form,
               'object_name': 'Relation with Creator',
               'object_url': urlresolvers.reverse('add_creator_relation',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_school(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add School for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
                'show_creator', kwargs={'creator_id': creator_id}))

    school_form = CreatorSchoolRevisionForm(request.POST or None)

    if school_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['creator_school'])
        changeset.save()

        revision = school_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, creator=creator)
        revision.save()

        process_data_source(school_form, '', changeset,
                            sourced_revision=revision)

        return submit(request, changeset.id)

    context = {'form': school_form,
               'object_name': 'School of a Creator',
               'object_url': urlresolvers.reverse('add_creator_school',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_degree(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add School Degree for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'POST' and 'cancel' in request.POST:
        return HttpResponseRedirect(urlresolvers.reverse(
                'show_creator', kwargs={'creator_id': creator_id}))

    degree_form = CreatorDegreeRevisionForm(request.POST or None)

    if degree_form.is_valid():
        changeset = Changeset(indexer=request.user, state=states.OPEN,
                              change_type=CTYPES['creator_degree'])
        changeset.save()

        revision = degree_form.save(commit=False)
        revision.save_added_revision(changeset=changeset, creator=creator)
        revision.save()

        process_data_source(degree_form, '', changeset,
                            sourced_revision=revision)

        return submit(request, changeset.id)

    context = {'form': degree_form,
               'object_name': 'School Degree of a Creator',
               'object_url': urlresolvers.reverse('add_creator_degree',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_membership(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add Membership '
                                     'creators since "%s" is deleted or '
                                     'pending deletion.' % creator)

    if request.method == 'GET':
        membership_form = CreatorMembershipRevisionForm()

    elif request.method == 'POST':
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
                    'show_creator', kwargs={'creator_id': creator_id}))

        membership_form = CreatorMembershipRevisionForm(
                request.POST or None,
                request.FILES or None,
        )
        if membership_form.is_valid():
            changeset = Changeset(indexer=request.user, state=states.OPEN,
                                  change_type=CTYPES['creator_membership'])
            changeset.save()

            revision = membership_form.save(commit=False)

            revision.save_added_revision(changeset=changeset, creator=creator)
            revision.save()

            process_data_source(membership_form, '', changeset,
                                sourced_revision=revision)

            return submit(request, changeset.id)

    context = {'form': membership_form,
               'object_name': 'Membership of a Creator',
               'object_url': urlresolvers.reverse('add_creator_membership',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_art_influence(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    if creator.pending_deletion():
        return render_error(request, 'Cannot add Art Influence for '
                                     'creator "%s" since the record is '
                                     'pending deletion.' % creator)

    if request.method == 'GET':
        artinfluence_form = CreatorArtInfluenceRevisionForm()

    elif request.method == 'POST':
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
                    'show_creator', kwargs={'creator_id': creator_id}))

        artinfluence_form = CreatorArtInfluenceRevisionForm(
                request.POST or None,
                request.FILES or None,
        )
        if artinfluence_form.is_valid():
            changeset = Changeset(indexer=request.user, state=states.OPEN,
                                  change_type=CTYPES['creator_art_influence'])
            changeset.save()

            revision = artinfluence_form.save(commit=False)

            revision.save_added_revision(changeset=changeset, creator=creator)
            revision.save()

            process_data_source(artinfluence_form, '', changeset,
                                sourced_revision=revision)
            return submit(request, changeset.id)

    context = {'form': artinfluence_form,
               'object_name': 'Art Influence of a Creator',
               'object_url': urlresolvers.reverse('add_creator_art_influence',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def add_creator_non_comic_work(request, creator_id):
    if not request.user.indexer.can_reserve_another():
        return render_error(request, REACHED_CHANGE_LIMIT)

    creator = get_object_or_404(Creator, id=creator_id, deleted=False)

    creator = Creator.objects.get(id=creator_id)
    if creator.deleted or creator.pending_deletion():
        return render_error(request, 'Cannot add NonComicWork '
                                     'creators since "%s" is deleted or '
                                     'pending deletion.' % creator)

    if request.method == 'GET':
        noncomicwork_form = CreatorNonComicWorkRevisionForm()

    elif request.method == 'POST':
        if 'cancel' in request.POST:
            return HttpResponseRedirect(urlresolvers.reverse(
                    'show_creator',
                    kwargs={'creator_id': creator_id}))

        noncomicwork_form = CreatorNonComicWorkRevisionForm(
                request.POST or None,
                request.FILES or None,
        )
        if noncomicwork_form.is_valid():
            changeset = Changeset(indexer=request.user, state=states.OPEN,
                                  change_type=CTYPES['creator_non_comic_work'])
            changeset.save()

            revision = noncomicwork_form.save(commit=False)

            revision.save_added_revision(changeset=changeset, creator=creator)
            revision.save()

            process_data_source(noncomicwork_form, '', changeset,
                                sourced_revision=revision)
            return submit(request, changeset.id)

    context = {'form': noncomicwork_form,
               'object_name': 'Non Comic Work of a Creator',
               'object_url': urlresolvers.reverse('add_creator_non_comic_work',
                                                  kwargs={'creator_id':
                                                          creator_id}),
               'action_label': 'Submit new',
               'settings': settings}
    return oi_render(request, 'oi/edit/add_frame.html', context)


@permission_required('indexer.can_reserve')
def migrate_story_revision(request, id):
    story = get_object_or_404(StoryRevision, id=id)
    if request.user != story.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may migrate stories.')

    if request.method != 'POST':
        return _cant_get(request)

    if story.old_credits():
        story.migrate_credits()

    if story.feature:
        story.migrate_feature()

    return HttpResponseRedirect(
      urlresolvers.reverse('edit_revision', kwargs={'model_name': 'story',
                                                    'id': story.id}))


@permission_required('indexer.can_reserve')
def migrate_issue_revision(request, id):
    issue = get_object_or_404(IssueRevision, id=id)
    if request.user != issue.changeset.indexer:
        return render_error(
          request, 'Only the reservation holder may migrate issues.')

    if request.method != 'POST':
        return _cant_get(request)

    if issue.editing:
        issue.migrate_credits()

    return HttpResponseRedirect(
      urlresolvers.reverse('edit_revision', kwargs={'model_name': 'issue',
                                                    'id': issue.id}))
