document.addEventListener('dal-element-initialized', function(event) {
    const field = event.detail.element;
    if (!field.dataset.minimumInputLength) {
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
