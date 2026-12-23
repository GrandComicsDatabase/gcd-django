"""
This module is just a place to define constants related to index status.
"""
from django.utils.translation import pgettext_lazy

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

"""
The name of each state in the language of the page; the context keeps
them apart from the same words elsewhere, such as Editing in the menu.
"""
DISPLAY_NAME = {
    UNRESERVED: pgettext_lazy('change state', 'Available'),
    BASELINE: pgettext_lazy('change state', 'Baseline'),
    OPEN: pgettext_lazy('change state', 'Editing'),
    PENDING: pgettext_lazy('change state', 'Pending Review'),
    DISCUSSED: pgettext_lazy('change state', 'In Discussion'),
    REVIEWING: pgettext_lazy('change state', 'Under Review'),
    APPROVED: pgettext_lazy('change state', 'Approved'),
    DISCARDED: pgettext_lazy('change state', 'Discarded'),
}

ACTIVE = (OPEN, PENDING, DISCUSSED, REVIEWING)

CLOSED = (APPROVED, DISCARDED)
