"""
This module is just a place to define constants related to index status.
"""
from django.utils.translation import gettext_lazy

"""
Used in old_state field when a reservation is created.
"""
UNRESERVED = 99

"""
Marks an artificial reservation that needs to be replaced when the
Log* tables are migrated.
"""
BASELINE = 0

"""
The reservation is open and the indexer is working on it.
"""
OPEN = 1

"""
The reservation has been submitted for approval, but is not being examined.
"""
PENDING = 2

"""
The reservation is being discussed between indexer, approver and others.
"""
DISCUSSED = 3

"""
The change is being examined for approval.
"""
REVIEWING = 4

"""
Approval has been granted.
"""
APPROVED = 5

"""
Approval was not granted, no further work will be done.
"""
DISCARDED = 6

# The name of each state on the pages, in the language of the page.
DISPLAY_NAME = {
    UNRESERVED: gettext_lazy('Available'),
    BASELINE: gettext_lazy('Baseline'),
    OPEN: gettext_lazy('Editing'),
    PENDING: gettext_lazy('Pending Review'),
    DISCUSSED: gettext_lazy('In Discussion'),
    REVIEWING: gettext_lazy('Under Review'),
    APPROVED: gettext_lazy('Approved'),
    DISCARDED: gettext_lazy('Discarded'),
}

ACTIVE = (OPEN, PENDING, DISCUSSED, REVIEWING)

CLOSED = (APPROVED, DISCARDED)
