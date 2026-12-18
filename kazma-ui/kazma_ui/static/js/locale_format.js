/**
 * Dates, times and numbers in the page's language (2026-09-28).
 *
 * Pages formatted times with the browser's own locale (toLocaleString())
 * and wrote "msgs", "ago" and "am" by hand, so an Arabic page read
 * "web · 2 msgs · 2h ago" and "9/3/2026, 5:15:32 PM". Every page formats
 * through here instead, in the language the page was rendered in
 * (<html lang>). Arabic keeps Latin digits, like every other number the
 * interface shows.
 *
 * Loaded by base.html on every page, before page scripts: window.KazmaFormat.
 */
(function (root) {
  'use strict';

  var STEPS = [
    ['year', 31536000], ['month', 2592000], ['week', 604800],
    ['day', 86400], ['hour', 3600], ['minute', 60],
  ];

  function lang() {
    var doc = root.document;
    var l = (doc && doc.documentElement && doc.documentElement.lang) || 'en';
    return String(l).toLowerCase().split('-')[0] || 'en';
  }

  function locale() {
    return lang() === 'ar' ? 'ar-u-nu-latn' : lang();
  }

  /* A Date from a Date, an ISO string, or epoch seconds / milliseconds. */
  function toDate(value) {
    if (value === null || value === undefined || value === '') return null;
    var d;
    if (value instanceof Date) d = value;
    else if (typeof value === 'number') d = new Date(value < 1e12 ? value * 1000 : value);
    else d = new Date(value);
    return isNaN(d.getTime()) ? null : d;
  }

  function dateTime(value, options) {
    var d = toDate(value);
    if (!d) return '';
    try {
      return new Intl.DateTimeFormat(locale(), options || { dateStyle: 'medium', timeStyle: 'short' }).format(d);
    } catch (e) {
      return d.toISOString();
    }
  }

  function date(value) { return dateTime(value, { dateStyle: 'medium' }); }

  function time(value) { return dateTime(value, { timeStyle: 'short' }); }

  /* A stored week ("2026-W23") or month ("2026-06"), as a civil date.
   * The instant a server stored is that server's zone, so formatting it
   * named a June written in Kuwait "May" in a UTC browser. These read the
   * key itself, in UTC, and never that instant. */
  function isoWeekMonday(year, week) {
    if (week < 1 || week > 53 || year < 1 || year > 9999) return null;
    var jan4 = Date.UTC(year, 0, 4);
    var dow = new Date(jan4).getUTCDay();
    var iso = dow === 0 ? 7 : dow;
    var monday = jan4 - (iso - 1) * 86400000 + (week - 1) * 7 * 86400000;
    var thursday = new Date(monday + 3 * 86400000);
    if (thursday.getUTCFullYear() !== year) return null;
    return new Date(monday);
  }

  function formatUtc(d, options) {
    try {
      var opts = {};
      for (var k in options) opts[k] = options[k];
      opts.timeZone = 'UTC';
      return new Intl.DateTimeFormat(locale(), opts).format(d);
    } catch (e) {
      return '';
    }
  }

  function weekOfKey(key) {
    var m = /^(\d{4})-W(\d{2})$/.exec(String(key || ''));
    if (!m) return '';
    var monday = isoWeekMonday(Number(m[1]), Number(m[2]));
    return monday ? formatUtc(monday, { dateStyle: 'medium' }) : '';
  }

  /* edge 'end': the Sunday of an ISO week, so a project's last week is the
   * month that week ends in (its Monday can be the month before). */
  function monthOfKey(key, edge) {
    var text = String(key || '');
    var month = /^(\d{4})-(\d{2})$/.exec(text);
    if (month) {
      var mo = Number(month[2]);
      if (mo < 1 || mo > 12) return '';
      return formatUtc(new Date(Date.UTC(Number(month[1]), mo - 1, 1)), { month: 'long', year: 'numeric' });
    }
    var week = /^(\d{4})-W(\d{2})$/.exec(text);
    if (!week) return '';
    var monday = isoWeekMonday(Number(week[1]), Number(week[2]));
    if (!monday) return '';
    var point = edge === 'end' ? new Date(monday.getTime() + 6 * 86400000) : monday;
    return formatUtc(point, { month: 'long', year: 'numeric' });
  }

  /* A project's label. Week keys win. With none, the months are the stored
   * stretch read at midday on the server (span_months), not the instant
   * re-read in the browser's zone. */
  function projectMonths(spanKeys, spanMonths) {
    var keys = spanKeys || [];
    var from = monthOfKey(keys[0]);
    var to = monthOfKey(keys[1], 'end');
    if (from && to) return { from: from, to: to };
    var months = spanMonths || [];
    return { from: monthOfKey(months[0]), to: monthOfKey(months[1]) };
  }

  /* "2 hours ago" / "in 3 days" / "yesterday", in the page's language. */
  function relative(value, now) {
    var d = toDate(value);
    if (!d) return '';
    var secs = (d.getTime() - (now === undefined ? Date.now() : now)) / 1000;
    try {
      var rtf = new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' });
      for (var i = 0; i < STEPS.length; i++) {
        if (Math.abs(secs) >= STEPS[i][1]) return rtf.format(Math.round(secs / STEPS[i][1]), STEPS[i][0]);
      }
      return rtf.format(Math.round(secs), 'second');
    } catch (e) {
      return dateTime(d);
    }
  }

  function number(n, options) {
    try {
      return new Intl.NumberFormat(locale(), options).format(n);
    } catch (e) {
      return String(n);
    }
  }

  /* 1.2K / 3.4M (and their Arabic forms). */
  function compact(n) {
    return number(n, { notation: 'compact', maximumFractionDigits: 1 });
  }

  /* A file's size in the page's language: "1.2 MB" in English, and in
   * Arabic the locale's own unit word after the number, "1.2 ميغابايت"
   * (Latin digits), so the line reads right to left whole -- a Latin "MB"
   * beside Arabic text flipped around its number. Kilo is 1024, as a file
   * manager counts. */
  var SIZE_UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'];
  var SIZE_SYMBOLS = ['B', 'KB', 'MB', 'GB', 'TB'];
  function fileSize(bytes) {
    var n = Math.max(0, Number(bytes) || 0);
    var i = 0;
    while (n >= 1024 && i < SIZE_UNITS.length - 1) { n /= 1024; i += 1; }
    var digits = i === 0 || n >= 10 ? 0 : 1;
    if (lang() === 'ar') {
      try {
        return new Intl.NumberFormat(locale(), {
          style: 'unit', unit: SIZE_UNITS[i], unitDisplay: 'long', maximumFractionDigits: digits,
        }).format(n);
      } catch (e) { /* an engine without unit formatting: the symbol */ }
    }
    return number(n, { maximumFractionDigits: digits }) + ' ' + SIZE_SYMBOLS[i];
  }

  /* CLDR plural category, the rule i18n.t_plural uses: six forms in Arabic
   * (zero, one, two, few 3-10, many 11-99, other), one/other elsewhere. */
  function pluralCategory(n) {
    var x = Math.abs(Number(n) || 0);
    if (lang() !== 'ar') return x === 1 ? 'one' : 'other';
    if (x === 0) return 'zero';
    if (x === 1) return 'one';
    if (x === 2) return 'two';
    var mod100 = Math.floor(x) % 100;
    if (mod100 >= 3 && mod100 <= 10) return 'few';
    if (mod100 >= 11 && mod100 <= 99) return 'many';
    return 'other';
  }

  /* A count with its noun from the catalog's forms (plural_forms(key) in a
   * template): "4539 مقطعاً", "2 chunks". A hand-built "n + ' ' + noun"
   * read "4539 مقطع" on the Knowledge page (2026-09-28). */
  function count(forms, n, fallback) {
    forms = forms || {};
    var s = forms[pluralCategory(n)] || forms.other || fallback || '{n}';
    return String(s).replace(/\{n\}/g, String(n));
  }

  root.KazmaFormat = {
    lang: lang,
    locale: locale,
    dateTime: dateTime,
    date: date,
    time: time,
    weekOfKey: weekOfKey,
    monthOfKey: monthOfKey,
    projectMonths: projectMonths,
    relative: relative,
    number: number,
    compact: compact,
    fileSize: fileSize,
    pluralCategory: pluralCategory,
    count: count,
  };
})(typeof window !== 'undefined' ? window : globalThis);
