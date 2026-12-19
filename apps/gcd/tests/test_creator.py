# -*- coding: utf-8 -*-

from types import SimpleNamespace

import mock

from apps.gcd.models.creator import (
    Creator, CreatorNameDetail, NAME_TYPES, NameType)


def _house_name_credit(matching_name):
    creator = Creator(gcd_official_name='Credited Creator',
                      disambiguation='')
    house_name = CreatorNameDetail(
        name='House Alias',
        creator=creator,
        type=NameType(id=NAME_TYPES['house']),
        is_official_name=False)
    credit = SimpleNamespace(
        is_credited=True,
        credited_as='',
        uncertain=False,
        creator=house_name,
        is_sourced=False,
        credit_name='')

    # the names of the creator behind the house name, as
    # relations_for_credit loads them with the relation
    names = [SimpleNamespace(name='Official House Name',
                             is_official_name=True)]
    if matching_name:
        names.append(matching_name)
    relation = SimpleNamespace(
        to_creator=SimpleNamespace(active_name_list=names))

    return house_name, credit, relation


def test_display_credit_shows_matching_house_name():
    matching_name = SimpleNamespace(name='House Alias',
                                    is_official_name=False)
    house_name, credit, relation = _house_name_credit(matching_name)

    with mock.patch.object(CreatorNameDetail, '_active_relation',
                           return_value=relation) as active_relation:
        credit_text = house_name.display_credit(credit, url=False)

    assert credit_text == \
        'Credited Creator (under house name House Alias)'
    active_relation.assert_called_once_with()


def test_display_credit_keeps_official_house_name_without_match():
    house_name, credit, relation = _house_name_credit(None)

    with mock.patch.object(CreatorNameDetail, '_active_relation',
                           return_value=relation) as active_relation:
        credit_text = house_name.display_credit(credit, url=False)

    assert credit_text == \
        'Credited Creator (under house name Official House Name)'
    active_relation.assert_called_once_with()
