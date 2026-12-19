# -*- coding: utf-8 -*-


import os
import os.path
import stat
import errno
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render

from apps.api_v2.utils.downloads import DownloadError, download_config
from apps.indexer.views import render_error
from apps.stats.download_access import (
    browser_transfer, has_grant, record_consent,
)
from apps.stats.models import Download
from apps.stats.forms import DownloadForm
from apps.gcd.models import Creator, Publisher, Series
from apps.indexer.models import Indexer
from apps.stddata.models import Country


def _automation(request, config):
    post = request.POST
    grant = (post.getlist('automation') == ['grant'] and
             post.getlist('accept_automation') == ['on'])
    revoke = post.getlist('automation') == ['revoke']
    allowed = {'automation', 'terms_version', 'csrfmiddlewaretoken',
               'accept_automation'}
    if (not config or post.keys() - allowed or
            post.getlist('terms_version') != [config['terms_version']] or
            not (grant or revoke)):
        return HttpResponseBadRequest(
            'Please reload the download page and review the current terms.')
    try:
        record_consent(request.user, config['terms_version'],
                       post['automation'])
    except DownloadError as error:
        return HttpResponse(error.detail, status=error.status)
    return redirect('stats:download')


def _send_dump(path):
    response = FileResponse(open(path, 'rb'), content_type='application/zip')
    response['Content-Disposition'] = 'attachment; filename=current.zip'
    return response


@login_required
def download(request):
    config = download_config()
    if request.method == 'POST':
        controls = {'automation', 'terms_version', 'accept_automation'}
        if controls & request.POST.keys():
            return _automation(request, config)
        form = DownloadForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data

            # Note that the submit input is never present in the cleaned data.
            file = settings.MYSQL_DUMP
            if ('name-value' in request.POST):
                file = settings.NAME_VALUE_DUMP
            if ('sqlite' in request.POST):
                file = settings.SQLITE_DUMP
            path = os.path.join(settings.MEDIA_ROOT, settings.DUMP_DIR, file)

            desc = {'file': file, 'accepted license': True}
            if cd.get('purpose'):
                desc['purpose'] = cd['purpose']
            if cd.get('usage'):
                desc['usage'] = cd['usage']

            if config and file == settings.SQLITE_DUMP:
                try:
                    return browser_transfer(
                        request.user, desc, lambda: _send_dump(path))
                except DownloadError as error:
                    response = HttpResponse(error.detail, status=error.status)
                    if error.retry_after:
                        response['Retry-After'] = str(error.retry_after)
                    return response

            delta = settings.DOWNLOAD_DELTA
            recently = datetime.now() - timedelta(minutes=delta)
            if Download.objects.filter(user=request.user,
                                       description__contains=file,
                                       timestamp__gt=recently).count():
                return render_error(
                    request,
                    ("You have started a download of this file within the "
                     "last %d minutes.  Please check your download window.  "
                     "If you need to start a new download, please wait at "
                     "least %d minutes in order to avoid consuming excess "
                     "bandwidth.") % (delta, delta))

            record = Download(user=request.user, description=repr(desc))
            record.save()
            return _send_dump(path)
    else:
        form = DownloadForm()

    m_path = os.path.join(settings.MEDIA_ROOT, settings.DUMP_DIR,
                          settings.MYSQL_DUMP)
    nv_path = os.path.join(settings.MEDIA_ROOT, settings.DUMP_DIR,
                           settings.NAME_VALUE_DUMP)
    sqlite_path = os.path.join(settings.MEDIA_ROOT, settings.DUMP_DIR,
                               settings.SQLITE_DUMP)

    # Use a list of tuples because we want the MySQL dump (our primary format)
    # to be first.  Each tuple holds the name, the date and the size in bytes
    # of a dump.
    dumps = []
    for dump_info in (('MySQL', m_path), ('Name-Value', nv_path), ('SQLite', sqlite_path), ):
        try:
            dump_stat = os.stat(dump_info[1])
            dumps.append(
                (dump_info[0],
                 datetime.fromtimestamp(
                    dump_stat[stat.ST_MTIME],
                    timezone.utc).replace(tzinfo=None),
                 dump_stat[stat.ST_SIZE]))
        except OSError as ose:
            if ose.errno == errno.ENOENT:
                dumps.append((dump_info[0], 'never', None))
            else:
                raise

    context = {'method': request.method, 'dumps': dumps, 'form': form}
    if config:
        version = config['terms_version']
        context['terms_version'] = version
        context['automation_enabled'] = has_grant(request.user, version)
    return render(request, 'stats/download.html', context)


def countries_in_use(request):
    """
    Show list of countries with name and flag.
    Main use is to find missing names and flags.
    """

    if request.user.is_authenticated and \
       request.user.groups.filter(name='admin'):
        countries_from_series = set(
                Series.objects.exclude(deleted=True).
                values_list('country', flat=True))
        countries_from_indexers = set(
                Indexer.objects.filter(user__is_active=True).
                values_list('country', flat=True))
        countries_from_publishers = set(
                Publisher.objects.exclude(deleted=True).
                values_list('country', flat=True))
        countries_from_creators = set(
                country for tuple in
                Creator.objects.exclude(deleted=True).
                values_list('birth_country', 'death_country')
                for country in tuple)
        used_ids = list(countries_from_indexers |
                        countries_from_series |
                        countries_from_publishers |
                        countries_from_creators)
        used_countries = Country.objects.filter(id__in=used_ids)

        return render(request, 'gcd/admin/countries.html',
                      {'countries': used_countries})
    else:
        return render(request, 'indexer/error.html',
                      {'error_text':
                       'You are not allowed to access this page.'})
