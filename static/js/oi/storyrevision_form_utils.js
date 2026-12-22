document.addEventListener('dal-element-initialized', function(event) {
    const field = event.detail.element;
    if (field.name !== 'appearing_characters') {
        return;
    }

    // Below the minimum length Select2 skips its AJAX adapter, including
    // cancellation. Don't let an older search replace the prompt.
    const picker = django.jQuery(field).data('select2');
    if (!picker || !picker.dataAdapter) {
        return;
    }
    function cancelSearch() {
        const adapter = picker.dataAdapter;
        clearTimeout(adapter._queryTimeout);
        if (adapter._request && typeof adapter._request.abort === 'function') {
            adapter._request.abort();
        }
    }
    picker.on('results:message', function(params) {
        if (params.message === 'inputTooShort') {
            cancelSearch();
        }
    });
    picker.on('close', cancelSearch);
});

$(function() {
    // Running character count for synopsis
    $('#id_synopsis')
        .after('<br><span id="id_synopsis_length"></span>')
        .bind('input', function () {
            var len = $(this).val().length;
            var legend = $('#id_synopsis_length');
            legend.text('Characters: ' + len + ' / ' + limitSynopsisLength);
            if (len > limitSynopsisLength) {
                legend.addClass('text-red-400 font-bold');
            } else {
                legend.removeClass('text-red-400 font-bold');
            }
        }).trigger('input');
});

$(document).on('change', 'input[type=checkbox]', function () {
    var id = $(this).attr('id'),
        match = id.match(/story_credit_revisions-(\d+)-(is_signed|is_credited|is_sourced)/)

    if (match) {
        if (match[2] == 'is_sourced'){
            var inputRow = $('#id_story_credit_revisions-' + match[1] + '-sourced_by')
                        .parent().parent();
            if ($(this).is(':checked')) {
                inputRow.show()
            } else {
                inputRow.hide()
            }
            return;
        }
        var inputRow = $('#id_story_credit_revisions-' + match[1] +
            (match[2] == 'is_signed'? '-signed_as': '-credited_as'))
                    .parent().parent();
        if ($(this).is(':checked')) {
            inputRow.show()
        } else {
            inputRow.hide()
        }
        if (match[2] == 'is_signed') {
            var inputRow = $('#id_story_credit_revisions-' + match[1] + '-signature')
                        .parent().parent();
            if ($(this).is(':checked')) {
                inputRow.show()
            } else {
                inputRow.hide()
            }
        }
    }
})

$(document).on('change', 'input[type=checkbox]', function () {
    var id = $(this).attr('id'),
        match = id.match(/story_character_revisions-(\d+)-(additional_information)/)

    if (match) {
        if (match[2] == 'additional_information'){
            var fields = ['role', 'group_name', 'universe', 'group_universe', 'is_flashback', 'is_origin', 'is_death', 'notes'];
            for (var i=0; i<fields.length; i++){
                var inputRow = $('#id_story_character_revisions-' + match[1] + '-' + fields[i])
                            .parent().parent();
                if ($(this).is(':checked')) {
                    inputRow.show()
                } else {
                    inputRow.hide()
                }
            }
        }
    }
    else {
        var id = $(this).attr('id'),
        match = id.match(/appearing_characters_additional_information/)
        position = '#id_appearing_characters_'
        if (!match){
            match = id.match(/group_members_additional_information/)
            position = '#id_group_members_'
        }
        if (match) {
            var fields = ['role', 'flashback', 'origin', 'death', 'notes'];
            for (var i=0; i<fields.length; i++){
                var inputRow = $(position + fields[i])
                            .parent().parent();
                if ($(this).is(':checked')) {
                    inputRow.show()
                } else {
                    inputRow.hide()
                }
            }
        }
    }
})

$('input[type=checkbox]').change()

$(document).ready(function() {
    const featureSelect = document.getElementById('id_feature_name');
    const genresContainer = document.getElementById('feature-genres');
    if (!featureSelect || !genresContainer) {
      return;
    }

    // Select2 triggers a jQuery change event on the underlying <select>.
    $(featureSelect).on('change', function(e) {
      // Clear previous results
      genresContainer.innerHTML = '';
      const selectedOptions = Array.from(featureSelect.selectedOptions);

      selectedOptions.forEach(option => {
        if (option.value) {
          const featureId = option.value;
          const url = `/feature/${featureId}/genres/`;

          // Use htmx to make the request and update the genresContainer
          // Create a temporary element to make an htmx request
          const tempDiv = document.createElement('div');
          tempDiv.setAttribute('hx-get', url);
          tempDiv.setAttribute('hx-trigger', 'load');
          tempDiv.setAttribute('hx-swap', 'outerHTML');

          // Append to the container and process it with htmx
          if (genresContainer.innerHTML !== '') {
            genresContainer.appendChild(document.createTextNode(' - '));
          }
          genresContainer.appendChild(tempDiv);
          htmx.process(tempDiv);
        }
      });
    });
    // Fetch genres for pre-selected features. The pre-selected values are
    // rendered as selected <option>s.
    $(featureSelect).trigger('change');
});

// Hide the rows of the fields that do not apply to the sequence type, except
// while one of their fields holds a value, so that old values can be removed.
$(function() {
    var type = $('#id_type'),
        hiddenRows = type.data('hidden-rows');
    if (!hiddenRows) {
        return;
    }
    var form = type.closest('form'),
        valueInputs = 'input[type=text], input[type=checkbox]:checked, ' +
                      'select, textarea';

    // a name is a form field, a formset prefix or the data-field of a row
    function rows(name) {
        var formsetRows = form.find('.formset_row-' + name);
        if (formsetRows.length) {
            return formsetRows.add(
                formsetRows.last().nextAll('.dynamic-form-add').first());
        }
        return form.find('[name="' + name + '"]').closest('tr')
            .add(form.find('tr[data-field="' + name + '"]'));
    }

    function hasValue(name) {
        return rows(name).filter(function() {
            // not removed with "Remove Above"
            return $(this).find('input[id$="-DELETE"]').val() !== 'on';
        }).find(valueInputs).filter(function() {
            var value = $(this).val();
            return value !== null && value.length > 0;
        }).length > 0;
    }

    // only the rows hidden here are shown again, rows hidden by other parts
    // of the form stay hidden
    var hiddenForType = $();
    function showRows() {
        hiddenForType.show();
        hiddenForType = $();
        $.each(hiddenRows[type.val()] || [], function(i, group) {
            if (!group[1].some(hasValue)) {
                $.each(group[0], function(j, name) {
                    var shown = rows(name).filter(function() {
                        return this.style.display !== 'none';
                    });
                    hiddenForType = hiddenForType.add(shown.hide());
                });
            }
        });
    }

    type.on('change', showRows);
    showRows();
});
