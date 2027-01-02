# Haystack signal processor that updates the search index in the background,
# using RQ.
#
# Based on haystack-rqueue (https://github.com/mandx/haystack-rqueue), via
# the GCD fork https://github.com/GrandComicsDatabase/haystack-rqueue, which
# is distributed under the following license:
#
# Copyright (c) 2012 Armando Pérez.
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
#     1. Redistributions of source code must retain the above copyright
#        notice, this list of conditions and the following disclaimer.
#
#     2. Redistributions in binary form must reproduce the above copyright
#        notice, this list of conditions and the following disclaimer in the
#        documentation and/or other materials provided with the distribution.
#
#     3. Neither the name of queued_search nor the names of its contributors
#        may be used to endorse or promote products derived from this
#        software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
#
# Modifications for the GCD are licensed under the GPL v3, like the rest of
# this repository. The main change: jobs are queued only once the
# transaction that saved or deleted the object has been committed.

from functools import partial

from django.apps import apps
from django.conf import settings
from django.db import connection, transaction
from django.db.models import signals
from django.dispatch import Signal

from django_rq import get_queue
from haystack import connections
from haystack.constants import DEFAULT_ALIAS
from haystack.exceptions import NotHandled
from haystack.signals import BaseSignalProcessor
from haystack.utils import get_identifier


QUEUE_NAME = getattr(settings, 'HAYSTACK_RQUEUE_QUEUE_NAME', 'default')

# Objects per job when index_update_linked reindexes the documents of many
# objects: one job for all of them would pass the RQ timeout for a big
# series or publisher. Haystack's own setting for update_index.
BATCH_SIZE = getattr(settings, 'HAYSTACK_BATCH_SIZE', 1000)

# Sent by Revision.commit_to_display (apps/oi/models.py) with
# instance=<Series or Publisher> when an approved change alters data that
# the search documents of other objects copy, such as the series name in
# the title of its issues. RQueueSignalProcessor then reindexes them.
linked_data_changed = Signal()

# For each model whose data other documents copy: the indexed models that
# copy it, with the lookup from each to the changed object
# (apps/gcd/search_indexes.py and templates/search/indexes/gcd/).
LINKED_DOCUMENTS = {
    'gcd.series': [
        ('gcd.issue', 'series'),
        ('gcd.story', 'issue__series'),
    ],
    'gcd.publisher': [
        ('gcd.series', 'publisher'),
        ('gcd.issue', 'series__publisher'),
        ('gcd.story', 'issue__series__publisher'),
        ('gcd.indiciapublisher', 'parent'),
        ('gcd.brandgroup', 'parent'),
        ('gcd.brand', 'group__parent'),
    ],
}


def split_obj_identifier(obj_identifier):
    """
    Break down the identifier representing the instance.

    Converts 'gcd.issue.23' into ('gcd', 'issue', '23').
    """
    bits = obj_identifier.split('.')

    if len(bits) < 3:
        return (None, None)

    # A pk could contain dots.
    pk = '.'.join(bits[2:])
    object_path = '.'.join(bits[0:2])
    return (object_path, pk)


def _get_index(object_path):
    """
    The search index and the model of a model path like 'gcd.issue', or
    (None, None) for an unknown model or one without a search index.
    """
    try:
        model_class = apps.get_model(object_path)
    except LookupError:
        return None, None

    try:
        index = connections[DEFAULT_ALIAS].get_unified_index()\
                                          .get_index(model_class)
    except NotHandled:
        return None, None

    return index, model_class


def _get_index_and_model(object_id):
    object_path, pk = split_obj_identifier(object_id)
    if not object_path:
        return None, None, None

    index, model_class = _get_index(object_path)
    if index is None:
        return None, None, None

    return index, model_class, pk


def index_update_obj(object_id):
    """RQ job: (re-)index the object with the given identifier."""
    # Always start with a fresh database connection, an inherited one may
    # have timed out ("MySQL server has gone away").
    connection.close()

    index, model_class, pk = _get_index_and_model(object_id)
    if index is None:
        return

    try:
        obj = model_class._default_manager.get(pk=pk)
    except model_class.DoesNotExist:
        return

    # Goes through the index's prepare(), which removes deleted objects
    # from the search index.
    index.get_backend(DEFAULT_ALIAS).update(index, [obj])


def index_update_linked(object_id):
    """
    RQ job: reindex the documents that copy data of the object with the
    given identifier (LINKED_DOCUMENTS), such as the issues and stories of
    a renamed series.

    It only collects their ids and queues them in jobs of BATCH_SIZE
    objects for index_update_objs: a big publisher has hundreds of
    thousands of stories, too many for one job. Queued directly, as this
    runs in the worker, after the commit of the change.
    """
    connection.close()

    object_path, pk = split_obj_identifier(object_id)
    for model_path, lookup in LINKED_DOCUMENTS.get(object_path, ()):
        index, model_class = _get_index(model_path)
        if index is None:
            continue
        # index_queryset() leaves out deleted objects, which are not in
        # the search index; distinct() as a brand can be in several
        # groups of the publisher.
        ids = list(index.index_queryset()
                        .filter(**{lookup: pk})
                        .order_by('id')
                        .values_list('id', flat=True)
                        .distinct())
        for start in range(0, len(ids), BATCH_SIZE):
            get_queue(QUEUE_NAME).enqueue(index_update_objs, model_path,
                                          ids[start:start + BATCH_SIZE])


def index_update_objs(model_path, ids):
    """
    RQ job: reindex the objects of the model path (like 'gcd.issue') with
    the given ids, queued by index_update_linked.
    """
    connection.close()

    index, model_class = _get_index(model_path)
    if index is None:
        return

    # As in index_update_obj, prepare() removes an object deleted since
    # index_update_linked from the search index.
    index.get_backend(DEFAULT_ALIAS).update(
        index, model_class._default_manager.filter(pk__in=ids))


def index_delete_obj(object_id):
    """RQ job: remove the object with the given identifier from the index."""
    index, model_class, pk = _get_index_and_model(object_id)
    if index is None:
        return

    index.remove_object(object_id, using=DEFAULT_ALIAS)


def _enqueue(func, object_id):
    get_queue(QUEUE_NAME).enqueue(func, object_id)


def enqueue_on_commit(func, instance):
    """
    Queue the job once the current transaction is committed.

    Queued earlier, the worker could run before the commit, and so index
    the old data or not find a new object at all. If the transaction is
    rolled back, nothing is queued.
    """
    transaction.on_commit(partial(_enqueue, func, get_identifier(instance)))


class RQueueSignalProcessor(BaseSignalProcessor):
    """
    A ``BaseSignalProcessor`` that handles updates and deletes in the
    background, using RQ.
    """

    def _get_dispatch_uid(self, model_class):
        return '{processor_class}@{processor_instance}-{model_class}'.format(
            processor_class=self.__class__.__name__,
            processor_instance=id(self),
            model_class=model_class.__name__,
        )

    def setup(self):
        # Haystack creates the signal processor in its AppConfig.ready(),
        # when the models are ready.
        for using in self.connections.connections_info.keys():
            unified_index = self.connections[using].get_unified_index()
            for model_class in unified_index.get_indexed_models():
                dispatch_uid = self._get_dispatch_uid(model_class)
                signals.post_save.connect(
                    self.enqueue_save, sender=model_class,
                    dispatch_uid=dispatch_uid + '-save')
                signals.post_delete.connect(
                    self.enqueue_delete, sender=model_class,
                    dispatch_uid=dispatch_uid + '-delete')
        linked_data_changed.connect(self.enqueue_linked,
                                    dispatch_uid=self._linked_dispatch_uid())

    def _linked_dispatch_uid(self):
        """The dispatch_uid of this processor on linked_data_changed."""
        return '{processor_class}@{processor_instance}-linked'.format(
            processor_class=self.__class__.__name__,
            processor_instance=id(self),
        )

    def teardown(self):
        for using in self.connections.connections_info.keys():
            unified_index = self.connections[using].get_unified_index()
            for model_class in unified_index.get_indexed_models():
                dispatch_uid = self._get_dispatch_uid(model_class)
                signals.post_save.disconnect(
                    sender=model_class, dispatch_uid=dispatch_uid + '-save')
                signals.post_delete.disconnect(
                    sender=model_class,
                    dispatch_uid=dispatch_uid + '-delete')
        linked_data_changed.disconnect(
            dispatch_uid=self._linked_dispatch_uid())

    def enqueue_save(self, instance, **kwargs):
        enqueue_on_commit(index_update_obj, instance)

    def enqueue_delete(self, instance, **kwargs):
        enqueue_on_commit(index_delete_obj, instance)

    def enqueue_linked(self, instance, **kwargs):
        """Receive linked_data_changed: reindex what copies the data."""
        enqueue_on_commit(index_update_linked, instance)
