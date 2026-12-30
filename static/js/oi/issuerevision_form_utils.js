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
    /(平成|昭和|大正|明治)?\s*(\d{1,4})年\s*(?:(\d{1,2})月\s*(?:(\d{1,2})日)?)?/;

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
                date.month = match[3];
                if (match[4]) {
                    // day found
                    date.day = match[4];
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
    /^(early|mid|late|circa|ca|s|of|de|del|st|nd|rd|th|er|o|º|년|일)$/;

// The order of days, months and years in one date, and in a text of one or
// more dates: "5 May 1990", "May 5-12 1990", "December 1989-January 1990".
var oneDate = '(?:Y+(?:M+|MD+|D+M)?(?!Y)|(?:M+|(?:D+M+)+D*|(?:MD+)+)Y)';
var datesOnly = new RegExp('^(' + oneDate + ')' + oneDate + '*$');

// Try to parse a publication date string and return the year, month and day
// of its first date; months is a monthTable(). A text is unsure when not
// every word and number is understood: no form writes its key date.
function parsePubDate(pubDate, months) {
    // An unofficial date in brackets counts, not the official one before it.
    var unofficial = pubDate.match(/\d{4}[^-–[\]]*\[(.*\d{4}.*)/),
        text = unofficial ? unofficial[1] : pubDate,
        date = parseJpDate(text), kinds = '', values = [];

    // Check for Japanese date
    if (date.year) {
        date.unsure = /[\p{L}\p{N}]/u.test(text.replace(jpDate, ''));
        return date;
    }

    // The number of a week, as in "uke 47 1970", is no month and no day.
    text = text.replace(
        /(uke|uge|vecka|week)\s*\d{1,2}(\/\d{1,2})?(?!\d)/gi, ' ');

    // Check whether each word is a year, a day or a month
    markMonths(text, months).toLowerCase().split(/[^\p{L}\p{M}\p{N}#]+/u)
        .forEach(function (x) {
            if (!x || dateWords.test(x)) return;
            kinds += /^(18|19|20)\d\d$/.test(x) ? 'Y' :
                /^(0?[1-9]|[12]\d|3[01])$/.test(x) ? 'D' :
                x[0] == '#' ? 'M' : '?';
            values.push(Number(x.replace('#', '')));
        });
    var dates = kinds.match(datesOnly), first = dates ? dates[1] : kinds;
    date.year = values[first.indexOf('Y')] || 0;
    date.month = values[first.indexOf('M')] || 0;
    date.day = values[first.indexOf('D')] || 0;
    date.unsure = !dates && /\S/.test(text);
    return date;
}

// Return the key date of a row in the list of new issues, '' for a date
// that is unsure. The words that the rule wrote have the key date of the
// rule, with a month that the rule does not know, as in "Summer 1990".
function rowKeyDate(pub, onSale, rulePub, ruleKey, months) {
    var key = ruleKey.split('-').map(Number);
    var pubDate = parsePubDate(pub, months);
    if (pub && plainName(pub) == plainName(rulePub) &&
            (key[1] || pubDate.unsure || pubDate.year != key[0])) {
        pubDate = { year: key[0], month: key[1], day: key[2] };
    }
    var sale = onSale.trim().split('-');
    return keyDate(pubDate, { year: sale[0], month: sale[1] || '',
                              day: sale[2] || '' }).string;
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
    var pubDate, onSaleDate;

    // Set to true if user edits the key date field to prevent auto-update
    var keyDateEdited = false;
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

    function updateKeyDate () {
        if (!keyDateEdited) {
            var keyDateInfo = keyDate(pubDate, onSaleDate);
            // without a sure key date, the one that the form came with
            keyDateIndicator.text(keyDateInfo.indicator || '').show();
            keyDateField.val(keyDateInfo.string ||
                             keyDateField.prop('defaultValue'));
        }
    }

    // set initial date fields
    // the forms for multiple issues have no publication date
    var pubDateMonths = monthTable(
        $('#id_publication_date').attr('data-month-names') || '');
    pubDate = parsePubDate($('#id_publication_date').val() || '',
                           pubDateMonths);
    onSaleDate = {
        year: $('#id_year_on_sale').val(),
        month: $('#id_month_on_sale').val(),
        day: $('#id_day_on_sale').val(),
    };

    // update keydate fields from publication date
    $('#id_publication_date').bind('input', function () {
        pubDate = parsePubDate($(this).val(), pubDateMonths);
        updateKeyDate();
    });

    // update keydate fields from on-sale date
    $('#id_on_sale_date').bind('input', function () {
        var parts = $(this).val().split(/-/g);

        if (parts[0]) {
            onSaleDate.year = parts[0];
        }
        if (parts[1]) {
            onSaleDate.month = parts[1];
        }
        if (parts[2]) {
            onSaleDate.day = parts[2];
        }
        updateKeyDate();
    });

    $('#id_year_on_sale').bind('input', function () {
        onSaleDate.year = $(this).val();
        updateKeyDate();
    });

    $('#id_month_on_sale').bind('input', function () {
        onSaleDate.month = $(this).val();
        updateKeyDate();
    });

    $('#id_day_on_sale').bind('input', function () {
        onSaleDate.day = $(this).val();
        updateKeyDate();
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
