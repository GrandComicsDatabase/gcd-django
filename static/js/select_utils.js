$(function () {
    // The checkboxes of the selection, not those of a filter form
    var choices = 'input:checkbox[name="object_choice"]';

    // Handle "Select all" button
    $('#select_all').click(function (e) {
        e.preventDefault();
        $(this).hide();
        $('#select_none').show();
        $(choices).prop('checked', true);
    });

    // Handle "Select none" button
    $('#select_none').show().click(function (e) {
        e.preventDefault();
        $(this).hide();
        $('#select_all').show();
        $(choices).prop('checked', false);
    }).siblings('span').hide();

    // Toggle ranges by clicking on begin, shift-clicking on end
    var lastClickedCheckbox;
    $(choices).click(function (e) {
        var target = $(e.target);
        if (e.shiftKey && lastClickedCheckbox) {
            var checkboxes = $(choices);
            var begin = checkboxes.index(lastClickedCheckbox);
            var end = checkboxes.index(target);
            // swap begin and and if clicked in reverse order
            if (end < begin) {
                var tmp = end;
                end = begin;
                begin = tmp;
            }
            checkboxes.slice(begin + 1, end).each(function () {
                this.checked = !this.checked;
            });
        }
        lastClickedCheckbox = target;
    });

    // Send the checked choices as one field: the site refuses a form with
    // too many fields (DATA_UPLOAD_MAX_NUMBER_FIELDS)
    $(choices).closest('form').on('formdata', function (e) {
        var data = e.originalEvent.formData;
        data.set('object_choices', data.getAll('object_choice').join(' '));
        data.delete('object_choice');
    });
});
