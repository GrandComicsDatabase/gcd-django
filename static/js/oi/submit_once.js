// A form is sent one time: its button is off from the first click until the
// page changes or the browser comes back to it, and a second click sends
// nothing. The button shows the text "busy", if there is one, while it is off.
function submitOnce(button, busy) {
    var label = button.textContent;
    button.form.addEventListener('submit', function (event) {
        if (button.disabled) {
            event.preventDefault();
            return;
        }
        button.disabled = true;
        button.textContent = busy || label;
    });
    window.addEventListener('pageshow', function () {
        button.disabled = false;
        button.textContent = label;
    });
}
