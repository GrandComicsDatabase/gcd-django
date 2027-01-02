"""Django's formats of traditional Chinese, under the code of the site."""
from django.conf.locale.zh_Hant.formats import *  # noqa: F401,F403

# The month without its leading zero: 1月2日.
MONTH_DAY_FORMAT = 'n月j日'

# The digits grouped by three: 4,645,514.
THOUSAND_SEPARATOR = ','
NUMBER_GROUPING = 3
