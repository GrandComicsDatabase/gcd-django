"""
Due to uncertainty about how to best structure things and the size of the app,
the models and views were split into multiple individual files instead of
the traditional models.py and views.py files.
"""

# Make imports work as if we just had a single "models.py" file.

from .publisher import Publisher, IndiciaPublisher, Brand, BrandGroup, \
                       BrandUse, Printer, IndiciaPrinter
from .series import Series, SeriesPublicationType
from .issue import Issue, IssueCredit, CodeNumberType, PublisherCodeNumber, \
                   INDEXED, VARIANT_COVER_STATUS, VCS_Codes
from .story import StoryType, Story, CreditType, StoryCredit, BiblioEntry,\
                   StoryCharacter, CharacterRole, StoryGroup, StoryArc, \
                   StoryArcRelationType, StoryArcRelation, \
                   CharacterOrderType, CharacterOrder, \
                   STORY_TYPES, OLD_TYPES, NON_OPTIONAL_TYPES, CREDIT_TYPES, \
                   DEPRECATED_TYPES, CORE_TYPES, AD_TYPES
from .feature import (Feature, FeatureLogo, FeatureType, FeatureRelation,
                      FeatureRelationType, FeatureNameDetail)
from .character import (Character, CharacterNameDetail, CharacterRelationType,
                        CharacterRelation, Group, GroupNameDetail,
                        GroupRelation, GroupRelationType, GroupMembership,
                        GroupMembershipType, Universe, Multiverse,
                        TopicQuestion, TopicType, Topic, TopicNameDetail)
from .cover import Cover
from .reprint import Reprint
from .seriesbond import SeriesBondType, SeriesBond, BOND_TRACKING, \
                        SUBNUMBER_TRACKING, MERGE_TRACKING, REBOOT_TRACKING
from .image import ImageType, Image
from .creator import CreatorArtInfluence, Creator, CreatorDegree, \
                    CreatorNameDetail, CreatorSignature, CreatorSchool,\
                    Degree, CreatorMembership, CreatorRelation, NameType, \
                    CreatorNonComicWork, NonComicWorkType, NonComicWorkRole, \
                    NonComicWorkYear, RelationType, School, MembershipType
from .award import Award, ReceivedAward
from .datasource import DataSource, SourceType, ExternalSite, ExternalLink


def _display_uncertain(value, flag):
    return '%s?' % value if flag else value
