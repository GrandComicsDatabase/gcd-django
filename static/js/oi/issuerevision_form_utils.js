$.fn.textWidth = function(text, font) {
    if (!$.fn.textWidth.fakeEl) $.fn.textWidth.fakeEl = $('<span>').hide().appendTo(document.body);
    $.fn.textWidth.fakeEl.text(text || this.text()).css('font', font || this.css('font'));
    return $.fn.textWidth.fakeEl.width();
};
$.fn.optionAndImageWidth = function(){
    var val = $(this).attr('image-width');
    if (val != undefined){
        val = parseInt(val, 10);
        val = val + $(this).textWidth();
        return val;
    }
    return $(this).textWidth();
};
$.fn.addToOptionWidth = function(){
    // we add a value to an outerWidth, so that is the base
    var max_length = $(this).outerWidth();
    $('option', $(this)).each(function(){
        max_length = Math.max(max_length, $(this).optionAndImageWidth());
    });
    return Math.max(max_length - $(this).outerWidth(), 30);
}

// Put a space between digits and letters: "21augusti", "1월".
function spaceDigits(str) {
    return str.replace(/\d(?=\p{L})|[\p{L}\p{M}](?=\d)/gu, '$& ');
}

// Return a name without capitals, accents and marks: "Août" and "aout" are
// one name. The Cyrillic ј is often typed as the Latin j; a capital I is
// the Turkish ı too.
function plainName(str) {
    return spaceDigits(str.toLowerCase().normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '').replace(/ј/g, 'j').replace(/ı/g, 'i'))
        .replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim();
}

// Return the month of each name. The names are those of the server: twelve
// months for every series, then twelve of the language of the series, which
// win, divided by '|', the names of a month by ','. The twelve names that
// the editor typed, divided by ',', win over both. A month typed as a
// number is no name: it may be the day. A name typed for more than one
// month, as a season, tells no month.
function monthTable(names, typed) {
    var months = {};
    function add(name, i) {
        if (/\p{L}/u.test(name)) months[plainName(name)] = i % 12 + 1;
    }
    names.split('|').forEach(function (month, i) {
        month.split(',').forEach(function (name) { add(name, i); });
    });
    typed = (typed || '').split(',').map(plainName);
    if (typed.length == 12) {
        typed.forEach(function (name, i) {
            if (typed.indexOf(name) == typed.lastIndexOf(name)) add(name, i);
        });
    }
    return months;
}

// Write '#1' to '#12' in place of the whole names of the table. The names of
// the languages in the catalog have at most five words.
function markMonths(str, months) {
    var parts = spaceDigits(str.replace(/#/g, ' number '))
        .split(/([^\p{L}\p{M}\p{N}]+)/u);
    for (var i = 0; i < parts.length; i += 2) {
        for (var length = 9; length > 0; length -= 2) {
            var name = plainName(parts.slice(i, i + length).join(''));
            if (months[name]) {
                parts.splice(i, length, '#' + months[name]);
                break;
            }
        }
    }
    return parts.join('');
}

var jpDate =
    /(平成|昭和|大正|明治)?\s*(\d{1,4})年\s*(?:(1[0-2]|0?[1-9])月\s*(?:(\d\d?)日)?)?/;

// Try to parse a Japanese date in the form [reign]YYYY年[MM月[DD日]]
function parseJpDate(str) {
    var match = str.match(jpDate);
    var date = { year: 0, month: 0, day: 0 };
    var reignOffset = {
        '平成': 1988, // Heisei 1989–present
        '昭和': 1925, // Shōwa  1926–1989
        '大正': 1911, // Taishō 1912–1926
        '明治': 1867, // Meiji  1868–1912
    };

    if (match) {
        if (match[2]) {
            // year found
            date.year = parseInt(match[2], 10);
            if (match[1]) {
                // reign found (traditional date)
                date.year += reignOffset[match[1]];
            }
            if (match[3] && match[3] >= 1 && match[3] <= 12) {
                // month found
                date.month = Number(match[3]);
                if (match[4]) {
                    // day found
                    date.day = Number(match[4]);
                }
            }
        }
    }
    return date;
}

// Zero-pad integers up to four digits long
function pad(n, len) {
    var s = n.toString();
    if (s.length < len) {
        return ('0000' + s).slice(-len);
    } else {
        return s;
    }
}

function formatKeyDate(year, month, day) {
    return pad(year, 4) + '-' + pad(month, 2) + '-' + pad(day, 2);
}

// Build a keydate from the publication and on-sale dates
function keyDate(pubDate, onSaleDate) {
    var year = 0, month = 0, day = 0, unsure = pubDate.unsure,
        usedPubDate = false, usedOnSaleDate = false;

    if (onSaleDate.year.length == 3) {
        onSaleDate.year += '0';
    }

    onSaleDate.year = onSaleDate.year.replace('?', '0');
    onSaleDate.month = onSaleDate.month.replace('?', '0');
    onSaleDate.day = onSaleDate.day.replace('?', '0');

    // A text that is no date tells nothing: it has its own error.
    if (!/^(\d{4})?$/.test(onSaleDate.year) ||
            !/^(0?\d|1[0-2])?$/.test(onSaleDate.month) ||
            !/^([0-2]?\d|3[01])?$/.test(onSaleDate.day)) {
        onSaleDate = { year: '', month: '', day: '' };
    }

    // Winter is December or January by when the issue came out: late or
    // early in the year, in the first or second one of "Winter 1940-1941".
    if (pubDate.month == WINTER) {
        var next = pubDate.nextYear, sale = Number(onSaleDate.month);
        if (onSaleDate.year == pubDate.year && (next || sale > 8)) {
            pubDate.month = 12;
        } else if (next ? onSaleDate.year == next :
                onSaleDate.year == pubDate.year && sale > 0 && sale < 4) {
            pubDate.month = 1;
            pubDate.year = next || pubDate.year;
        } else {
            pubDate.month = 0;
            unsure = true;
        }
        usedOnSaleDate = true;
    }

    if (pubDate.year) {
        year = pubDate.year;
        usedPubDate = true;
    } else if (onSaleDate.year) {
        year = onSaleDate.year;
        usedOnSaleDate = true;
    }

    if (year) {
        if (pubDate.month) {
            month = pubDate.month;
            usedPubDate = true;
            if (!pubDate.year) {
                unsure = true; // Got month from pubDate and year from onSaleDate
            }
        } else if ((year == onSaleDate.year || !onSaleDate.year) && onSaleDate.month) {
            month = onSaleDate.month;
            usedOnSaleDate = true;
            if (!onSaleDate.year) {
                unsure = true; // Got month from onSaleDate and year from pubDate
            }
        }
    }

    if (month) {
        if (pubDate.day) {
            day = pubDate.day;
            usedPubDate = true;
        } else if (month == onSaleDate.month && onSaleDate.day &&
                   (year == onSaleDate.year || !onSaleDate.year)) {
            day = onSaleDate.day;
            usedOnSaleDate = true;
        }
    }

    if (unsure && year) {
        return { string: '',
                 indicator: ' Possible keydate: ' + formatKeyDate(year, month, day) + ' - please verify and copy in field manually' };
    }

    // Return a formatted key date if at least the year was found
    if (year) {
        var indicator = ' Auto-set from ';
        if (usedPubDate && usedOnSaleDate) {
            indicator += 'publication and on-sale dates';
        } else if (usedPubDate) {
            indicator += 'publication date';
        } else if (usedOnSaleDate) {
            indicator += 'on-sale date';
        }

        return { string: formatKeyDate(year, month, day),
                 indicator: indicator };
    } else {
        return { string: '' };
    }
}

// The words of a date that do not change its key date.
var dateWords =
    /^(early|mid|late|circa|ca|s|of|de|del|st|nd|rd|th|er|e|a|o|º|년|일)$/;

// Winter and Holiday count as a month 13, until keyDate() makes them
// January or December.
var WINTER = 13;
var winterWords = new RegExp('^(winter|holiday|vinter|vinteren|vintern|' +
    'hiver|invierno|inverno|talvi|зима)$');

// The number of a week, as in "uke 47 1970", and a quarter, as in "First
// Quarter 1956", are no month and no day; "c. 1979" is circa.
var noMonthNoDay = new RegExp(
    '(?:uke|uge|vecka|week)\\s*\\d{1,2}(?:\\/\\d{1,2})?(?!\\d)|' +
    '(?<![\\p{L}\\d])(?:[1-4][^\\d\\s]{0,5}|i{1,3}|iv|first|second|third|' +
    'fourth|premi?er|deuxième|troisième|quatrième|primo|secondo|terzo|' +
    'quarto)\\s+(?:quarter|trimestre|trim\\.)(?!\\p{L})|' +
    '\\bc\\.(?=\\s*\\d{4})', 'giu');

// The order of days, months and years in one date, and in a text of one or
// more dates: "5 May 1990", "May 5-12 1990", "December 1989-January 1990".
var oneDate = '(?:Y+(?:M+|MD+|D+M)?(?!Y)|(?:M+|(?:D+M+)+D*|(?:MD+)+)Y)';
var datesOnly = new RegExp('^(' + oneDate + ')' + oneDate + '*$');

// Try to parse a publication date string and return the year, month and day
// of its first date; months is a monthTable(). A text is unsure when not
// every word and number is understood: no form writes its key date.
function parsePubDate(pubDate, months) {
    // The date from a bracket on counts, not the one before it, as in
    // "1954 [September 1955]" and "January [February] 1963": a year alone
    // only after a date that is understood. A range stays a range.
    var parts = pubDate.match(
        /^(.*\d{4}[^-–[\]]*|[^-–[\]]+)\[(?!\s*[-–])(.*)/);
    if (parts) {
        var before = parsePubDate(parts[1], months),
            inside = parsePubDate(parts[2], months);
        if (inside.year && (inside.month ||
                !before.unsure && before.month != WINTER)) {
            return inside;
        }
        // a second month or day that has no place, as in "March 5 [6], 1990"
        var unplaced = before.month && inside.month ||
            before.day && inside.day;
    }

    var date = parseJpDate(pubDate), kinds = '', values = [];

    var text = pubDate.replace(jpDate, ' ').replace(noMonthNoDay, ' ');

    // Check whether each word is a year, a day or a month
    markMonths(text, months).toLowerCase().split(/[^\p{L}\p{M}\p{N}#]+/u)
        .forEach(function (x) {
            if (!x || dateWords.test(x)) return;
            kinds += /^(1[7-9]|20)\d\d$/.test(x) ? 'Y' :
                /^(0?[1-9]|[12]\d|3[01])$/.test(x) ? 'D' :
                x[0] == '#' || winterWords.test(x) ? 'M' : '?';
            values.push(winterWords.test(x) ? WINTER :
                Number(x.replace('#', '')));
        });
    if (date.year) { // Japanese
        date.unsure = kinds != '';
    } else {
        var dates = kinds.match(datesOnly), first = dates ? dates[1] : kinds;
        date.year = values[first.indexOf('Y')] || 0;
        date.month = values[first.indexOf('M')] || 0;
        date.day = values[first.indexOf('D')] || 0;
        // the second year, as in "Winter 1940-1941"
        date.nextYear = values.indexOf(date.year + 1) == first.length &&
            date.year + 1;
        // "November-January 1953" does not tell the year of November
        date.unsure = !dates && /\S/.test(text) || /Y$/.test(first) &&
            !date.nextYear && date.month > values[first.lastIndexOf('M')];
    }
    // a day that the month does not have
    date.unsure = date.unsure || !!unplaced ||
        date.day > new Date(date.year, date.month, 0).getDate();
    return date;
}

// Return the key date of a row in the list of new issues, '' for a date
// that is unsure. The words that the rule wrote have the key date of the
// rule, with a month that the rule does not know, as in "Summer 1990".
function rowKeyDate(pub, onSale, rulePub, ruleKey, months) {
    var key = ruleKey.split('-').map(Number), sale = onSale.trim().split('-');
    var pubDate = parsePubDate(pub, months),
        ruleDate = { year: key[0], month: key[1], day: key[2] },
        untouched = pub && plainName(pub) == plainName(rulePub);
    function read(date) {
        return keyDate(date, { year: sale[0], month: sale[1] || '',
                               day: sale[2] || '' }).string;
    }
    if (untouched && (key[1] || pubDate.year != key[0])) {
        return read(ruleDate);
    }
    return read(pubDate) || (untouched ? read(ruleDate) : '');
}

function isvalidISBN13(a, len){
    if (len){
        e = len*2 -1;
    }
    else{
        e = 25;
    }
    for(var b=/\d/g,c=0,d;
        d=b.exec(a);
        e-=2)
    c+=e%4*d;
    return!(~e|c%10)
}

function isvalidISBN10(a){
  for (var b=/\d/g,i=0, sum=0; i < 9; i++) {
    sum += ((10-i) * b.exec(a));
  };
  var check = a[9];
  if (a[9] === 'X'){
      check = 10;
  }
  sum += parseInt(check);
  return ((sum % 11) == 0);
}

function validISBN(val){
    val = val.replace(/[ -]/g,'');
    var len = val.length;
    if (len === 13){
        return isvalidISBN13(val);
    }
    else if (len === 10) {
        return isvalidISBN10(val);
    }
    return false;
}

function validISBNs(vals){
    var valid = true;
    vals = vals.split(';');
    for (i=0; i<vals.length; i++){
        valid = valid && validISBN(vals[i]);
    }
    return valid;
}

function showISBNStatus(isbnField){
    if (!showISBNStatus.indicator){
        showISBNStatus.indicator = $('<span>').appendTo(document.body);
        showISBNStatus.indicator.insertAfter(isbnField);
    }
    showISBNStatus.indicator.text("");
    if (isbnField.val() != undefined && isbnField.val() != ''){
        if (validISBNs(isbnField.val())) {
            showISBNStatus.indicator.text(" valid ISBN ");
        }
        else{
            showISBNStatus.indicator.text(" invalid ISBN ");
        }
    }
}

function validBarcode(val){
    val = val.replace(/[ -]/g,'');
    var len = val.length;
    if (len > 16){
        val = val.slice(0,len-5);
    }
    else if (len > 13) {
        val = val.slice(0,len-2);
    }
    len = val.length;
    if ($.inArray(len, [13, 12, 8]) != -1){
        return isvalidISBN13(val, len);
    }
    return false;
}

function validBarcodes(vals){
    var valid = true;
    vals = vals.split(';');
    for (i=0; i<vals.length; i++){
        valid = valid && validBarcode(vals[i]);
    }
    return valid;
}

function showBarcodeStatus(barcodeField){
    if (!showBarcodeStatus.indicator){
        showBarcodeStatus.indicator = $('<span>').appendTo(document.body);
        showBarcodeStatus.indicator.insertAfter(barcodeField);
    }
    showBarcodeStatus.indicator.text("");
    if (barcodeField.val() != undefined && barcodeField.val() != ''){
        if (validBarcodes(barcodeField.val())) {
            showBarcodeStatus.indicator.text(" valid UPC/EAN ");
        }
        else{
            showBarcodeStatus.indicator.text(" invalid UPC/EAN or non-standard ");
        }
    }
}

$(function() {
    var keyDateField = $('#id_key_date');
    var keyDateIndicator = $('<span>').hide().appendTo(document.body);
    keyDateIndicator.text(' Default value ');
    keyDateIndicator.insertAfter(keyDateField);

    // Prevent updates to key date field if it's been edited and is not empty
    keyDateField.change(function () {
        if (keyDateField.val() == '') {
            keyDateEdited = false;
            keyDateIndicator.show();
        } else {
            keyDateEdited = true;
            keyDateIndicator.hide();
        }
    });

    // the forms for multiple issues have no publication date
    var pubDateMonths = monthTable(
        $('#id_publication_date').attr('data-month-names') || '');

    // The key date of the dates in the boxes. The on-sale date has one box
    // to paste it, and three.
    function keyDateOfBoxes() {
        var pasted = ($('#id_on_sale_date').val() || '').trim().split('-');
        return keyDate(
            parsePubDate($('#id_publication_date').val() || '', pubDateMonths),
            { year: pasted[0] || $('#id_year_on_sale').val() || '',
              month: pasted[1] || $('#id_month_on_sale').val() || '',
              day: pasted[2] || $('#id_day_on_sale').val() || '' });
    }

    // True if the user edited the key date, to prevent auto-update; on a
    // page with errors, if the box has another date than the script writes.
    // The month 13 is always the editor's.
    var keyDateBefore = keyDateField.attr('data-saved') || '';
    var pubDateField = $('#id_publication_date');
    var keyDateEdited = /-13-/.test(keyDateField.val()) ||
        ['', keyDateBefore, keyDateOfBoxes().string]
            .indexOf(keyDateField.val()) < 0;

    // update keydate field from publication date and on-sale date
    $('#id_publication_date, #id_on_sale_date, #id_year_on_sale, ' +
      '#id_month_on_sale, #id_day_on_sale').bind('input', function () {
        if (!keyDateEdited) {
            var keyDateInfo = keyDateOfBoxes();
            // without a sure key date, the one that is saved with this
            // publication date; another text needs another key date
            var savedText = (pubDateField.val() || '') ==
                (pubDateField.attr('data-saved') || '');
            keyDateIndicator.text(keyDateInfo.indicator || '').show();
            keyDateField.val(keyDateInfo.string ||
                (savedText ? keyDateBefore : ''));
        }
    });

    // A second click on "Submit new Issues" adds no second change: the
    // button is off until the page changes or the browser comes back to it.
    var manyIssues = $('#id_number_of_issues').closest('form'),
        addIssues = manyIssues.find('[name="add"]');
    manyIssues.on('submit', function () {
        addIssues.prop('disabled', true);
    });
    $(window).on('pageshow', function () {
        addIssues.prop('disabled', false);
    });

    var isbnField = $('#id_isbn');
    showISBNStatus(isbnField);
    isbnField.bind('input', function () {
        showISBNStatus(isbnField);
    });

    var barcodeField = $('#id_barcode');
    showBarcodeStatus(barcodeField);
    barcodeField.bind('input', function () {
        showBarcodeStatus(barcodeField);
    });

    // Disable form submission with Enter for barcode field
    barcodeField.keypress(function (e) {
        if (e.which == 13) {
            return false;
        }
    });

    var editingField = $('#id_editing');
    editingField.bind('input', function () {
        var migrate_button = $("[name='save_migrate']");
        migrate_button.removeAttr("disabled");
        migrate_button.removeClass('btn-blue-disabled px-2 py-1');
        migrate_button.addClass('btn-blue-editing');
    });

    // In the list of new issues, the key date of a row follows its other
    // two dates until it is typed. The last part of by_rule tells the
    // server which of the two it is.
    var namesBox = $('#id_date_month_names');
    var rowKeyDates = $('input[type=text][name^="dates-"][name$="-key_date"]');
    rowKeyDates.each(function () {
        var key = $(this), row = this.name.slice(0, -'key_date'.length);
        var box = function (name) { return $('[name="' + row + name + '"]'); };
        var pub = box('publication_date'), onSale = box('on_sale_date');
        var parts = box('by_rule').val().split('|');
        var marks = parts.pop().split(' ');
        var ruleKey = parts[parts.length - 2];
        var rulePub = parts.slice(0, -2).join('|');
        function follow() {
            var months = monthTable(namesBox.attr('data-month-names') || '',
                                    namesBox.val());
            return rowKeyDate(pub.val(), onSale.val(), rulePub, ruleKey,
                              months);
        }
        // What the box has when nobody typed in it. After a step back in
        // the browser the boxes are as they were left, but not by_rule.
        var untyped = key.val() != this.defaultValue ? follow() :
            marks.indexOf('filled') >= 0 ? key.val() : ruleKey;
        var typed = marks.indexOf('key_date') >= 0 || key.val() != untyped;
        marks = marks.filter(function (mark) {
            return mark && mark != 'key_date' && mark != 'filled';
        });
        function fill() {
            if (!typed) {
                key.val(follow());
            }
            var ending = marks.concat(typed ? 'key_date' : 'filled');
            box('by_rule').val(parts.concat(ending.join(' ')).join('|'));
        }
        key.change(function () { typed = key.val() != ''; fill(); });
        pub.add(onSale).bind('input', fill);
        fill();
    });
});

$(document).on('change', 'input[type=checkbox]', function () {
    var id = $(this).attr('id'),
        match = id.match(/issue_credit_revisions-(\d+)-(is_credited|is_sourced)/)

    if (match) {
        if (match[2] == 'is_sourced'){
            var inputRow = $('#id_issue_credit_revisions-' + match[1] + '-sourced_by')
                        .parent().parent();
            if ($(this).is(':checked')) {
                inputRow.show()
            } else {
                inputRow.hide()
            }
            return;
        }
        var inputRow = $('#id_issue_credit_revisions-' + match[1] + '-credited_as')
                         .parent().parent();
        if ($(this).is(':checked')) {
            inputRow.show()
        } else {
            inputRow.hide()
        }
    }
    else if (id == 'id_indicia_printer_not_printed') {
        var inputRow = $('#id_indicia_printer_sourced_by').parent().parent();
        if ($(this).is(':checked')) {
            inputRow.show()
        } else {
            inputRow.hide()
        }
    }
})

$('input[type=checkbox]').change()
