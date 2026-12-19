from django import template
from django.core.exceptions import ObjectDoesNotExist
from django.utils.safestring import mark_safe
from django.utils.html import conditional_escape as esc

register = template.Library()

def order_by(queryset, args):
    args = [x.strip() for x in args.split(',')]
    return queryset.order_by(*args)


def show_rank(option, user):
    """
    Return the rank that `user` gave to `option`, for the ballot page. It
    reads the votes of the option with all(), so that the votes the page
    reads for all its options in one query need no query per option.
    """
    for vote in option.votes.all():
        if vote.voter_id == user.id:
            return vote.rank
    raise ObjectDoesNotExist('%s has no vote of %s' % (option, user))

register.filter(order_by)
register.filter(show_rank)