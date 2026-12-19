# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Public fields from a verified SQLite release, never its private receipts."""

from urllib.parse import urlencode

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

SQLITE_URL = '/api/v2/downloads/sqlite/'


class DownloadFormatSerializer(serializers.Serializer):
    """Describe one published format on the www instance."""

    format = serializers.CharField()
    metadata_url = serializers.CharField()


class DownloadIndexSerializer(serializers.Serializer):
    """List published formats without exposing the storage directory."""

    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = DownloadFormatSerializer(many=True)


class TermsSerializer(serializers.Serializer):
    """Identify the current agreement and its web page."""

    version = serializers.CharField()
    url = serializers.CharField()


class SQLiteDeltaSerializer(serializers.Serializer):
    """One unexpired patch in chronological order."""

    delta_id = serializers.CharField()
    from_release_id = serializers.CharField()
    to_release_id = serializers.CharField()
    base_content_sha256 = serializers.CharField()
    target_content_sha256 = serializers.CharField()
    published_at = serializers.CharField()
    expires_at = serializers.CharField()
    size_bytes = serializers.IntegerField()
    sha256 = serializers.CharField()
    download_url = serializers.SerializerMethodField()

    def get_download_url(self, link) -> str:
        """Bind every patch to the enclosing current release."""
        query = urlencode(
            {
                'release_id': self.context['release_id'],
                'delta_id': link['delta_id'],
            }
        )
        return f'{SQLITE_URL}delta/?{query}'


class SQLiteReleaseSerializer(serializers.Serializer):
    """Expose immutable identities and relative same-origin links only."""

    format = serializers.CharField(read_only=True, default='sqlite')
    release_id = serializers.CharField()
    contract_version = serializers.CharField()
    snapshot_at = serializers.CharField()
    published_at = serializers.CharField()
    schema_sha256 = serializers.CharField()
    content_sha256 = serializers.CharField()
    fingerprint_version = serializers.IntegerField()
    size_bytes = serializers.IntegerField()
    sha256 = serializers.CharField()
    member = serializers.SerializerMethodField()
    terms = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    delta_version = serializers.IntegerField()
    retention_weeks = serializers.IntegerField(read_only=True, default=8)
    deltas = serializers.SerializerMethodField()

    def get_member(self, release) -> str:
        """Name the full archive's single database member."""
        return f'{release["snapshot"]}.db'

    @extend_schema_field(TermsSerializer)
    def get_terms(self, release):
        """Identify the terms, without assuming acceptance."""
        return {'version': release['terms_version'], 'url': '/download/'}

    def get_download_url(self, release) -> str:
        """Select the exact advertised full archive."""
        query = urlencode({'release_id': release['release_id']})
        return f'{SQLITE_URL}download/?{query}'

    @extend_schema_field(SQLiteDeltaSerializer(many=True))
    def get_deltas(self, release):
        """Do not pass the storage or accounting fields through."""
        return SQLiteDeltaSerializer(
            release['deltas'],
            many=True,
            context={'release_id': release['release_id']},
        ).data
