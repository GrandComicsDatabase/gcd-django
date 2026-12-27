/* The page count of a sequence row as a number, or null when it is missing
   or not a positive number (the Range column and the totals of calculate()
   show it as unknown). */
function pageCount(row) {
  const pages = Number(row.pages);
  return !row.pages || !Number.isFinite(pages) || pages <= 0 ? null : pages;
}

/* The Range column of the sequences of an issue not marked to delete, in
   their order: the physical pages each one takes. pages: their page
   counts, null where unknown ('? pages' on the first such row, no range
   after it); wrap: the first row is a cover of two or more pages
   (wraparound or gatefold), shown from page 1 to last, the last page of
   the issue, and taking one page before the next sequence. Each other row
   starts on the page where the total before it ends, so fractional
   sequences share a page: "2" for one page, "5–98" for a span. */
function pageRanges(pages, wrap, last) {
  // done: thousandths of a page taken by the rows before, as the totals
  // of calculate() count them.
  let done = 0, unknown = false;
  return pages.map((count, index) => {
    if (count === null || unknown) {
      const range = unknown ? '—' : '? pages';
      unknown = true;
      return range;
    }
    if (wrap && index === 0) {
      done += 1000;
      return `[1, ${last}] · ${count > 2 ? 'gatefold' : 'wraparound'}`;
    }
    const start = Math.floor(done / 1000) + 1;
    done += Math.round(count * 1000);
    const end = Math.max(start, Math.ceil(done / 1000));
    return start === end ? `${start}` : `${start}–${end}`;
  });
}

/* The Range column of an issue, used by calculate() for its Range cells.
   rows: the rows of the issue in the order shown, each with pages and
   deleted; cover: the cover row when it is the first row not marked to
   delete (it wraps around the issue), else undefined;
   declared: the issue page count or null. Returns the range of each row
   not marked to delete, in their order. */
function sequenceRanges(rows, cover, declared) {
  return pageRanges(rows.filter(row => !row.deleted).map(pageCount),
                    !!cover && Number(cover.pages) >= 2,
                    declared === null ? 'last' : Math.ceil(Number(declared)));
}

/* Inline sequence edits are kept in this browser (localStorage) and sent to
   the server only by Save, Ctrl+S, an action of the page or hiding the tab. */

// The rows in the order given, numbered again from 0.
function numbered(rows) {
  return rows.map((row, index) => Object.assign(row, {sequence: index}));
}

/* The number of a typed text, a comma counting as the point, or null
   for text that is not a number ("3.0" is 3). Used by placeSequence,
   addedSequenceNumber and + Quick Add Sequence. */
function readNumber(typed) {
  const text = String(typed).trim().replace(',', '.');
  return /^-?(\d+\.?\d*|\.\d+)$/.test(text) ? Number(text) : null;
}

/* The rows of an issue after the number typed in the field of one row.
   A whole number N puts the row at number N; a decimal or a negative
   puts it among the other rows by their numbers, as on the classic
   reorder page (1.5 between 1 and 2, -1 first); a comma counts as the
   point; text that is not a number leaves the order. The rows come in
   their order, each with its sequence number, and go back numbered from
   0. */
function placeSequence(rows, row, typed) {
  const number = readNumber(typed);
  if (number === null) return numbered(rows);
  const others = rows.filter(other => other !== row);
  const after = others.findIndex(other => other.sequence > number);
  const at = Number.isInteger(number)
    ? Math.min(Math.max(number, 0), others.length)
    : after < 0 ? others.length : after;
  others.splice(at, 0, row);
  return numbered(others);
}

/* The value the add form sends to add_story as added_sequence_number
   for the text typed in At Number. add_story reads a whole number as
   itself (refused if a row holds it) and a decimal x as int(x + 1) for
   x > 0, int(x) otherwise. The form leaves only after a save, which
   numbers the rows from 0 in the order shown, so the place p that
   placeSequence gives a new row appended to rows goes as p - 0.5 (read
   as p); place 0 as -1, before the first row, a cover too; with no
   rows -0.5 (read as 0, the cover's number). rows: the rows of the
   form's issue not marked to delete, in their order. Text that is not
   a number, or none, goes as typed, for the server's message. */
function addedSequenceNumber(rows, typed) {
  if (readNumber(typed) === null) return String(typed);
  if (!rows.length) return -0.5;
  // Copies, so that the rows of the page keep their numbers.
  const added = {};
  const placed = rows.map(row => ({sequence: row.sequence}));
  const place = placeSequence(placed.concat(added), added, typed)
    .indexOf(added);
  return place === 0 ? -1 : place - 0.5;
}

// The rows after the up (step -1) or down (step 1) button of one row:
// it moves by one place, the first row not up nor the last down.
function stepSequence(rows, row, step) {
  return placeSequence(rows, row, String(rows.indexOf(row) + step));
}

/* Whether the up (step -1) or down (step 1) button of a row works, used
   by calculate() to turn the buttons off. index is the place of the row
   among the count rows not marked to delete: the first row cannot go up
   and the last cannot go down; a cover moves like any other row. */
function canStep(index, count, step) {
  return step < 0 ? index > 0 : index < count - 1;
}

/* All rows of an issue after the rows not marked to delete took their
   new order, used by the number field and the up and down buttons.
   rows: all rows in their order; placed: the rows not marked to delete
   in the new order. A row marked to delete keeps its index. */
function withDeletedInPlace(rows, placed) {
  let next = 0;
  return rows.map(row => (row.deleted ? row : placed[next++]));
}

// Whether a title has a character other than white space; the "[ ]"
// toggle of a row and its unofficial title mark need one, as the full
// editor strips the title before its rule. False for null and undefined.
function hasTitle(title) {
  return typeof title === 'string' && title.trim() !== '';
}
// The values of a row that the server saves and that tell an unsaved edit
// of it: compared between the page and its last saved state.
function savedFields(row) {
  return [row.id, row.title, Number(row.type),
    row.pages === '' ? '' : Number(row.pages), row.feature_text,
    (row.selected_features || []).map(item => Number(item.id)),
    !!row.title_inferred];
}
(() => {
  'use strict';
  const root = document.getElementById('sequence-workbench');
  if (!root) return;
  const state = JSON.parse(document.getElementById('sequence-workbench-data').textContent);
  const error = root.querySelector('[data-error]');
  const notice = root.querySelector('[data-notice]');
  const saveButton = document.querySelector('[data-save-sequences]');
  const saveStatus = document.querySelector('[data-save-status]');
  const draftKey = 'sequence-draft:' + root.dataset.saveUrl;
  // stored: whether the unsaved edits are also in localStorage; discarding:
  // leaving for the discard confirmation, which needs no save.
  let dirty = false, saving = null, stored = true, discarding = false;
  const message = text => { error.textContent = text; error.classList.toggle('hidden', !text); };
  const inform = text => { notice.textContent = text; notice.classList.toggle('hidden', !text); };
  function showStatus(text) {
    if (saveStatus) saveStatus.textContent = text ?? (!dirty ? '' : stored ? 'Unsaved edits kept in this browser' : 'Unsaved edits');
    if (saveButton) { saveButton.disabled = !dirty || !!saving; saveButton.classList.toggle('opacity-50', saveButton.disabled); }
  }
  function storeDraft() {
    try {
      localStorage.setItem(draftKey, JSON.stringify({version: state.version, issues: state.issues, saved: Date.now()}));
      stored = true;
    } catch (_) { stored = false; }  // Private mode or full storage: the page warns before closing.
  }
  function clearDraft() {
    try { localStorage.removeItem(draftKey); } catch (_) { /* Nothing could be stored either. */ }
  }
  const persist = () => { dirty = true; discarding = false; storeDraft(); showStatus(); };
  const sectionFor = issue => root.querySelector(`[data-issue="${issue.id}"]`);
  const rowFor = row => root.querySelector(`[data-row="${row.id}"]`);

  const coverType = state.coverType;
  function calculate(issue) {
    const section = sectionFor(issue);
    const active = issue.rows.filter(row => !row.deleted);
    const cover = active.find(row => Number(row.type) === coverType);
    let sequence = 0, total = 0, unknown = false, index = 0;
    // A cover of two or more pages wraps around the issue ([1, last])
    // only when it is the first row not marked to delete; otherwise it
    // takes its pages in the order shown, like any other row.
    const ranges = sequenceRanges(issue.rows,
      active[0] === cover ? cover : undefined, issue.declared);
    const body = section.querySelector('tbody');
    let previousElement = null;
    for (const row of issue.rows) {
      const element = rowFor(row);
      const expected = previousElement ? previousElement.nextElementSibling : body.firstElementChild;
      if (expected !== element) body.insertBefore(element, expected);
      previousElement = element;
      if (row.deleted) { element.querySelector('[data-range]').textContent = 'Mark to delete'; continue; }
      // Numbers from 0 in the order shown, as the classic Reorder page
      // gives them; a cover keeps its place and its type.
      row.sequence = sequence++;
      // A number being typed is kept (a Save may end meanwhile);
      // commitNumber() writes the new number when the row moves.
      const number = element.querySelector('[data-sequence]');
      if (number !== document.activeElement) number.value = row.sequence;
      // Up on the first row and down on the last one are off;
      // row.sequence is the place among active rows.
      element.querySelectorAll('[data-step]').forEach(button => {
        button.disabled = !canStep(row.sequence, active.length,
          Number(button.dataset.step));
        button.classList.toggle('opacity-50', button.disabled);
      });
      const noFeature = state.noFeatureTypes.includes(Number(row.type));
      element.querySelectorAll('[data-field="type"] option').forEach(option => {
        option.disabled = row.allowed_types ? !row.allowed_types.includes(Number(option.value)) : false;
        option.hidden = option.disabled;
      });
      const feature = element.querySelector('[data-field="feature"]');
      feature.disabled = noFeature;
      if (noFeature) { row.feature = ''; row.feature_text = ''; row.selected_features = []; }
      feature.placeholder = noFeature ? 'No feature' : 'Type to search';
      renderFeatures(row, element);
      renderInferred(row, element);
      for (const field of ['title', 'type', 'pages']) {
        const input = element.querySelector(`[data-field="${field}"]`);
        // Do not reformat the field being typed into, or a page count that
        // is not a number: Save points it out.
        if (input === document.activeElement) continue;
        const number = Number(row[field]);
        input.value = field === 'pages' && row[field] !== ''
          && Number.isFinite(number) ? Number(number.toFixed(3)) : row[field];
      }
      if (document.activeElement !== feature) feature.value = row.feature_text ?? row.feature;
      const pages = pageCount(row);
      if (pages === null) unknown = true;
      else total += Math.round(pages * 1000);
      element.querySelector('[data-range]').textContent = ranges[index++];
    }
    // At Number shows the next number until the user types one there.
    const next = section.querySelector('[data-next-sequence]');
    if (next && !next.dataset.typed) {
      next.value = active.length ? sequence : 0;
    }
    const sum = total / 1000;
    section.querySelector('[data-total]').textContent = `${active.length} sequences · ${Number(sum.toFixed(3))} pages${unknown ? ' + unknown' : ''}`;
    const declared = issue.declared === null ? null : Number(Number(issue.declared).toFixed(3));
    const check = section.querySelector('[data-page-check]');
    const matches = !unknown && declared !== null && Math.round(Number(declared) * 1000) === total;
    check.textContent = declared === null ? 'Issue page count not declared' : unknown ? `Issue: ${declared} pages · complete missing page counts to compare` : matches ? `✓ Matches issue: ${declared} pages` : `Issue: ${declared} pages · difference ${Number((sum - Number(declared)).toFixed(3))}`;
    const anomalies = [];
    if (!cover) anomalies.push('Missing cover');
    if (!unknown && Number.isInteger(sum) && sum % 2 !== 0) anomalies.push('Odd total page count');
    if (!unknown && !Number.isInteger(sum)) anomalies.push('Fractional total page count');
    if (declared !== null && !unknown) anomalies.push(sum < Number(declared) ? 'Total < issue' : sum > Number(declared) ? 'Total > issue' : 'Total = issue');
    // As on Submit, a total may differ from an uncertain page count.
    const uncertain = !matches && !unknown && declared !== null
      && (issue.uncertain || active.some(row => row.uncertain));
    if (uncertain) anomalies.push('Page count uncertain');
    check.textContent += anomalies.length ? ' · ' + anomalies.join(' · ') : '';
    check.classList.toggle('text-green-700', matches && !!cover && !anomalies.some(x => x.startsWith('Odd')));
    check.classList.toggle('text-amber-700', (!matches && !uncertain)
      || !cover || anomalies.some(x => x.startsWith('Odd')));
  }
  // The rows of each issue, and the fields the server saves: a draft applies
  // only to the same rows, and a draft equal to the saved data is not restored.
  const rowIds = issues => JSON.stringify(issues.map(issue => [issue.id, issue.rows.map(row => row.id).sort((a, b) => a - b)]));
  const editable = issues => JSON.stringify(
    issues.map(issue => issue.rows.map(savedFields)));
  try {
    const draft = JSON.parse(localStorage.getItem(draftKey));
    if (draft?.issues) {
      if (editable(draft.issues) === editable(state.issues)) clearDraft();
      else if (draft.version === state.version && rowIds(draft.issues) === rowIds(state.issues)) {
        // Nothing changed on the server since: the edits of an earlier visit apply as they were.
        state.issues = draft.issues; dirty = true;
        inform('Unsaved edits from an earlier visit were restored from this browser.');
      } else {
        clearDraft();
        inform('Unsaved edits kept in this browser were discarded: the sequences were changed elsewhere since.');
      }
    }
    // Drafts of changesets never opened again (e.g. discarded ones) go after 30 days.
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (!key?.startsWith('sequence-draft:') || key === draftKey) continue;
      let saved = 0;
      try { saved = JSON.parse(localStorage.getItem(key))?.saved || 0; } catch (_) { /* Unreadable: removed below. */ }
      if (!(Date.now() - saved < 30 * 864e5)) localStorage.removeItem(key);
    }
  } catch (_) { /* Storage unavailable or unreadable: the page works without drafts. */ }
  // Rendering computed indices does not by itself create a draft.
  state.issues.forEach(calculate);
  showStatus();
  function updateMigrationCount() {
    const count = root.querySelectorAll('[data-migration-needed]').length;
    root.querySelectorAll('[data-migration-count]').forEach(label => {
      label.textContent = `(${count})`;
      label.closest('button').disabled = count === 0;
      label.closest('button').classList.toggle('opacity-50', count === 0);
    });
  }
  updateMigrationCount();
  let migrating = false;
  root.addEventListener('submit', async event => {
    const form = event.target.closest('[data-migrate-credits]');
    if (!form) return;
    event.preventDefault();
    if (migrating) return;
    migrating = true;
    const rowId = form.dataset.migrateCredits;
    const scroll = {left: window.scrollX, top: window.scrollY};
    try {
      await flush();
      message('');
      root.inert = true;
      const response = await postJSON(form.dataset.migrateUrl || form.action, {
        version: state.version, story: rowId ? Number(rowId) : undefined,
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Credit migration failed.');
      result.rows.forEach(row => {
        const fragment = document.createElement('template');
        fragment.innerHTML = row.html;
        rowFor(row).replaceWith(fragment.content);
      });
      state.issues = result.issues;
      state.version = result.version;
      state.issues.forEach(calculate);
      updateMigrationCount();
      // The migrated sequence opens in its editor, as in the classic view.
      if (rowId) {
        window.location.assign(
          `/story/revision/${encodeURIComponent(rowId)}/edit/`);
      }
    } catch (err) {
      message(err.message === 'Failed to fetch' ? 'Connection unavailable. Reconnect before migrating.' : err.message);
    } finally {
      migrating = false;
      root.inert = false;
      const focus = rowId ? rowFor({id: rowId})?.querySelector('[data-menu-toggle]') : form.querySelector('button');
      if (focus?.disabled) { form.tabIndex = -1; form.focus({preventScroll: true}); }
      else focus?.focus({preventScroll: true});
      window.scrollTo(scroll);
    }
  });
  function postJSON(url, data, keepalive = false) {
    const body = JSON.stringify(data);
    return fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': document.querySelector('[name="csrfmiddlewaretoken"]').value,
      },
      // keepalive lets the request finish after the tab closes; browsers cap its body at 64 KiB.
      body, keepalive: keepalive && new Blob([body]).size < 65536,
    });
  }
  // The only way edits reach the server: one request with all rows, of which
  // the server writes those that changed. force: save also with no edit
  // pending, as the add form does before it leaves.
  async function flush({keepalive = false, force = false} = {}) {
    if (saving) await saving.catch(() => {});
    if (!dirty && !force) return;
    saving = (async () => {
      for (const input of root.querySelectorAll('[data-field]')) {
        if (!input.checkValidity()) { input.reportValidity(); throw new Error('Correct the highlighted field before continuing.'); }
      }
      const sent = JSON.stringify(state.issues);
      dirty = false;
      showStatus('Saving…');
      const response = await postJSON(root.dataset.saveUrl, {version: state.version, issues: state.issues}, keepalive);
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || 'Save failed. Try again.');
      const unchanged = JSON.stringify(state.issues) === sent;
      state.version = result.version;
      // The type choices of a row follow its saved type.
      for (const issue of state.issues) {
        for (const row of issue.rows) if (result.allowed?.[row.id]) row.allowed_types = result.allowed[row.id];
      }
      state.issues.forEach(calculate);
      // Edits typed while the request was running stay in the draft, on the new version.
      if (unchanged) clearDraft(); else { dirty = true; storeDraft(); }
      message(''); inform('');
    })().catch(err => {
      // The save may not have reached the server: keep the edits pending.
      dirty = true;
      message(err.message === 'Failed to fetch' ? 'Connection unavailable. The edits are kept in this browser: save again when the connection is back.' : err.message);
      throw err;
    }).finally(() => { saving = null; showStatus(dirty ? undefined : 'All edits saved'); });
    return saving;
  }
  saveButton?.addEventListener('click', () => flush().catch(() => {}));
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      // A number typed and not yet left moves its row before the save.
      const field = document.activeElement?.closest('[data-sequence]');
      if (field) commitNumber(field);
      flush().catch(() => {});
    }
  });
  // Hidden is the last state a page can rely on before it is closed or
  // discarded (Page Lifecycle API), also on phones.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden' && dirty && !discarding) flush({keepalive: true}).catch(() => {});
  });
  // Back from a cancelled discard (page restored from the back/forward cache).
  window.addEventListener('pageshow', () => { discarding = false; });
  /* The add form of an issue (Add Sequence & Edit, Copy Sequences From
     Other Issues, Copy Cover Sequence, Enter in At Number) gets in its
     hidden field the value for add_story of the text in At Number, which
     has no name; called on the pass that leaves, after the save. */
  function setAddedNumber(form) {
    const id = Number(form.getAttribute('id').slice('add-sequence-'.length));
    const issue = state.issues.find(i => i.id === id);
    const rows = issue ? issue.rows.filter(row => !row.deleted) : [];
    form.querySelector('[name="added_sequence_number"]').value =
      addedSequenceNumber(rows,
        form.querySelector('[data-next-sequence]').value);
  }
  // Server forms (delete, move, submit) see the saved sequences. The add
  // form saves also with nothing pending, so the numbers of add_story
  // are the places shown, also with gaps in the saved numbers.
  let resubmitting = false;
  document.addEventListener('submit', async event => {
    if (event.target.closest('[data-migrate-credits]')) return;
    const addForm = (event.target.getAttribute('id') || '')
      .startsWith('add-sequence-');
    if (resubmitting) { if (addForm) setAddedNumber(event.target); return; }
    if (!addForm && !(dirty || saving)) return;
    // Discarding needs no save; if it is cancelled, the draft is still here.
    if (event.submitter?.name === 'discard') { discarding = true; return; }
    event.preventDefault();
    try {
      await flush({force: addForm});
      resubmitting = true;
      event.target.requestSubmit(event.submitter);
    }
    catch (_) { /* The error is shown; stay on the page. */ } finally { resubmitting = false; }
  }, true);
  // Links of this site leave only after the pending edits are saved, so the
  // next page (Edit, Preview, Compare) shows them.
  document.addEventListener('click', async event => {
    const link = event.target.closest('a[href]');
    if (!link || !(dirty || saving) || event.defaultPrevented || event.button !== 0
        || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey
        || link.origin !== location.origin || link.hasAttribute('download')) return;
    event.preventDefault();
    if (link.target === '_blank') {
      // Open the tab within the click, so it is not blocked as a popup, and load it after the save.
      const tab = window.open('', '_blank');
      try {
        await flush();
        if (tab) { tab.opener = null; tab.location = link.href; } else location.assign(link.href);  // the tab was blocked
      } catch (_) { tab?.close(); }
      return;
    }
    try { await flush(); location.assign(link.href); }
    catch (_) { /* The error is shown; stay on the page. */ }
  });

  let adding = false;
  root.addEventListener('click', async event => {
    const button = event.target.closest('[data-add-sequence], [data-duplicate-sequence]');
    if (!button || adding) return;
    closeMenus();
    const section = button.closest('[data-issue]');
    const at = section.querySelector('[data-next-sequence]');
    const quick = !!at && button.hasAttribute('data-add-sequence');
    // + Quick Add Sequence refuses what add_story refuses, in its words.
    if (quick && readNumber(at.value) === null) {
      message(at.value.trim()
        ? 'Sequence number must be a number.'
        : 'You must supply a sequence number for the new story.');
      return;
    }
    // The number of this add; what the user types during it says 'true'.
    const number = quick && at.value;
    if (quick && at.dataset.typed) at.dataset.typed = 'added';
    adding = true;
    try {
      await flush();
      message('');
      root.inert = true;
      const response = await postJSON(root.dataset.addUrl, {
        issue: Number(section.dataset.issue), version: state.version,
        duplicate: button.hasAttribute('data-duplicate-sequence')
          ? Number(button.closest('[data-row]').dataset.row) : undefined,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || 'Could not add the sequence. Try again.');
      const fragment = document.createElement('template');
      fragment.innerHTML = result.row_html;
      section.querySelector('[data-empty]')?.remove();
      section.querySelector('tbody').append(fragment.content);
      updateMigrationCount();
      state.issues = result.issues;
      state.version = result.version;
      state.issues.forEach(calculate);
      // + Quick Add Sequence puts the new row at the number of At Number,
      // which then shows the number after it, for the next add.
      if (quick) {
        const control = rowFor({id: result.row_id})
          .querySelector('[data-sequence]');
        reorder(control, (rows, row) => placeSequence(rows, row, number));
        if (at.dataset.typed === 'added') {
          at.value = rowContext(control).row.sequence + 1;
        }
      }
      root.inert = false;
      rowFor({id: result.row_id}).querySelector('[data-field="title"]').focus();
    } catch (err) {
      message(err.message === 'Failed to fetch' ? 'Reconnect to add a sequence. Existing local edits are retained.' : err.message);
    } finally {
      root.inert = false;
      adding = false;
    }
  });
  // Edits kept in localStorage survive the tab; only edits that could not be stored need a warning.
  window.addEventListener('beforeunload', event => { if (dirty && !stored) { event.preventDefault(); event.returnValue = ''; } });
  function rowContext(input) {
    const issue = state.issues.find(i => i.id === Number(input.closest('[data-issue]').dataset.issue));
    return {issue, row: issue.rows.find(r => r.id === Number(input.closest('[data-row]').dataset.row))};
  }
  function renderFeatures(row, element) {
    const selected = row.selected_features || [];
    const editor = element.querySelector('[data-feature-editor]');
    const noFeature = state.noFeatureTypes.includes(Number(row.type));
    editor.inert = noFeature || row.deleted;
    editor.classList.toggle('opacity-50', noFeature);
    if (noFeature) editor.open = false;
    const label = element.querySelector('[data-feature-label]');
    label.textContent = noFeature ? 'No feature' : selected[0]?.text || row.feature_text || 'Type to search';
    label.title = selected.length ? selected.map(item => item.text).join('; ') : label.textContent;
    const count = element.querySelector('[data-feature-count]');
    count.textContent = selected.length > 1 ? '+' + (selected.length - 1) : '';
    count.classList.toggle('hidden', selected.length < 2);
    const tokens = element.querySelector('[data-feature-tokens]');
    tokens.replaceChildren();
    for (const item of selected) {
      const button = document.createElement('button'); button.type = 'button';
      button.dataset.featureRemove = item.id; button.textContent = item.text + ' ×';
      button.setAttribute('aria-label', 'Remove feature ' + item.text);
      button.className = 'max-w-full break-words rounded bg-blue-100 px-1 text-xs'; tokens.append(button);
    }
  }
  // The "[ ]" toggle of a row shows its unofficial title mark: pressed and
  // highlighted when on, unavailable without a title.
  function renderInferred(row, element) {
    const toggle = element.querySelector('[data-title-inferred]');
    const on = !!row.title_inferred;
    toggle.setAttribute('aria-pressed', String(on));
    for (const name of ['bg-blue-100', 'hover:bg-blue-100', 'font-semibold',
      'text-blue-800']) {
      toggle.classList.toggle(name, on);
    }
    // The off colour also on hover, so that a tap on a touch screen, where
    // the hover stays, does not show the darker hover of btn-blue-editing.
    toggle.classList.toggle('hover:bg-stone-200', !on);
    toggle.disabled = !hasTitle(row.title);
    toggle.classList.toggle('opacity-50', toggle.disabled);
  }
  // A tap, click or key on "[ ]" switches the mark of its row.
  root.addEventListener('click', event => {
    const toggle = event.target.closest('[data-title-inferred]');
    if (!toggle) return;
    const {issue, row} = rowContext(toggle);
    row.title_inferred = !row.title_inferred;
    calculate(issue); persist();
  });
  root.addEventListener('toggle', event => {
    if (!event.target.matches('[data-feature-editor]') || !event.target.open) return;
    root.querySelectorAll('[data-feature-editor]').forEach(editor => {
      if (editor !== event.target) editor.open = false;
    });
    event.target.querySelector('[data-field="feature"]').focus();
  }, true);
  // Clicking elsewhere closes feature editors, search results and menus.
  document.addEventListener('click', event => {
    root.querySelectorAll('[data-feature-editor][open]').forEach(editor => {
      if (!event.composedPath().includes(editor)) editor.open = false;
    });
    if (!event.target.closest('[data-feature-results], [data-field="feature"], [data-feature-remove]')) hideFeatures();
    if (!event.target.closest('[data-menu], [data-menu-toggle]')) closeMenus();
  });
  function hideFeatures() {
    root.querySelectorAll('[data-feature-results]').forEach(list => list.classList.add('hidden'));
    root.querySelectorAll('[data-field="feature"]').forEach(input => input.setAttribute('aria-expanded', 'false'));
  }
  let autocompleteTimer, autocompleteController;
  root.addEventListener('input', event => {
    const input = event.target.closest('[data-field]'); if (!input) return;
    const {issue, row} = rowContext(input);
    if (input.dataset.field === 'feature') {
      if (!row.selected_features?.length) { row.feature_text = input.value; row.feature = input.value; }
    } else row[input.dataset.field] = input.dataset.field === 'type' ? Number(input.value) : input.value;
    // Emptying a title takes its unofficial mark off, as the full
    // editor refuses an empty unofficial title; a stored row with
    // both, left as it is, keeps them until it is edited.
    if (input.dataset.field === 'title' && !hasTitle(row.title)) {
      row.title_inferred = false;
    }
    calculate(issue);
    persist();
    if (input.dataset.field !== 'feature') { hideFeatures(); return; }
    clearTimeout(autocompleteTimer); autocompleteController?.abort();
    const list = document.getElementById(input.getAttribute('aria-controls')); list.replaceChildren();
    hideFeatures();
    if (!input.value.trim()) return;
    const query = input.value;
    autocompleteTimer = setTimeout(async () => {
      autocompleteController = new AbortController();
      const url = new URL(root.dataset.autocompleteUrl, location.origin);
      url.searchParams.set('q', query);
      url.searchParams.set('forward', JSON.stringify({language_code: sectionFor(issue).dataset.language, type: row.type}));
      try {
        const response = await fetch(url, {signal: autocompleteController.signal});
        if (!response.ok) throw new Error();
        const result = await response.json();
        if (input.value !== query || document.activeElement !== input) return;
        for (const match of result.results || []) {
          if (row.selected_features?.some(item => Number(item.id) === Number(match.id))) continue;
          const option = document.createElement('button'); option.type = 'button';
          const label = new DOMParser().parseFromString(match.text, 'text/html').body.textContent;
          option.textContent = label; option.dataset.featureChoice = match.id;
          option.setAttribute('role', 'option'); option.className = 'block w-full break-words p-2 text-left hover:bg-blue-100 focus:bg-blue-100'; list.append(option);
        }
        if (!list.childElementCount) list.textContent = row.selected_features?.length ? 'No match. Remove selected features to use free text.' : 'No match. This text will be saved as a feature.';
        list.classList.remove('hidden'); input.setAttribute('aria-expanded', 'true');
      } catch (_) { /* Local text remains available offline. */ }
    }, 200);
  });
  root.addEventListener('click', event => {
    const choice = event.target.closest('[data-feature-choice], [data-feature-remove]'); if (!choice) return;
    const {issue, row} = rowContext(choice);
    const input = choice.closest('[data-row]').querySelector('[data-field="feature"]');
    if (choice.hasAttribute('data-feature-remove')) row.selected_features = row.selected_features.filter(item => Number(item.id) !== Number(choice.dataset.featureRemove));
    else {
      row.selected_features ||= [];
      row.selected_features.push({id: Number(choice.dataset.featureChoice), text: choice.textContent});
      row.feature_text = ''; row.feature = row.selected_features.map(item => item.text).join('; '); input.value = '';
    }
    hideFeatures(); calculate(issue); persist(); input.focus();
  });
  root.addEventListener('keydown', event => {
    const input = event.target.closest('[data-field="feature"]');
    if (input && event.key === 'ArrowDown') { event.preventDefault(); document.getElementById(input.getAttribute('aria-controls')).querySelector('button')?.focus(); }
    const choice = event.target.closest('[data-feature-choice]');
    if (choice && ['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); (event.key === 'ArrowDown' ? choice.nextElementSibling : choice.previousElementSibling)?.focus(); }
    if (event.key === 'Escape') {
      hideFeatures();
      const editor = event.target.closest('[data-feature-editor]');
      if (editor) { editor.open = false; editor.querySelector('summary').focus(); }
    }
  });
  let dragged = null;
  root.addEventListener('dragstart', event => {
    const handle = event.target.closest('[data-handle]');
    if (!handle || handle.getAttribute('draggable') !== 'true') return;
    dragged = handle.closest('[data-row]');
    event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', dragged.dataset.row);
    dragged.classList.add('opacity-50');
  });
  root.addEventListener('dragend', () => { dragged?.classList.remove('opacity-50'); dragged = null; });
  root.addEventListener('dragover', event => {
    const target = event.target.closest('[data-row]');
    if (dragged && target && dragged.closest('tbody') === target.closest('tbody')) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; }
  });
  function move(source, target, after) {
    const issue = state.issues.find(i => i.id === Number(source.closest('[data-issue]').dataset.issue));
    const row = issue.rows.find(r => r.id === Number(source.dataset.row));
    const destination = issue.rows.find(r => r.id === Number(target.dataset.row));
    if (row === destination || row.deleted || destination.deleted) return;
    issue.rows = issue.rows.filter(r => r !== row);
    issue.rows.splice(issue.rows.indexOf(destination) + (after ? 1 : 0), 0, row);
    arrange(issue);
  }
  // After a row of the issue moved: numbers, ranges and the draft
  // follow; every row, a cover too, keeps its type.
  // before: the rows before the move, when it may leave them as they
  // were (a number that keeps the row in its place); then no unsaved
  // edit is made.
  function arrange(issue, before) {
    calculate(issue);
    if (!before || issue.rows.some((r, i) => r !== before[i])) persist();
  }
  // The number field and the up and down buttons of a row move it
  // without dragging; order(rows, row) gives the new order of the rows
  // not marked to delete, which keep their places.
  function reorder(control, order) {
    const {issue, row} = rowContext(control);
    const active = issue.rows.filter(r => !r.deleted);
    const placed = row.deleted ? active : order(active, row);
    const before = issue.rows.slice();
    issue.rows = withDeletedInPlace(issue.rows, placed);
    arrange(issue, before);
  }
  // A number typed in At Number is kept: calculate() leaves it. Only a
  // successful + Quick Add Sequence at that number changes it.
  root.addEventListener('input', event => {
    const field = event.target.closest('[data-next-sequence]');
    if (field) field.dataset.typed = 'true';
  });
  /**
   * Move the row of a number field to the number typed in it; used when
   * the user leaves the field and by Ctrl+S before the save.
   * calculate() leaves the field while it has the focus, so the field
   * then gets the row's new number here.
   * @param {HTMLInputElement} field the [data-sequence] field of a row
   */
  function commitNumber(field) {
    reorder(field, (rows, row) => placeSequence(rows, row, field.value));
    const {row} = rowContext(field);
    if (!row.deleted) field.value = row.sequence;
  }
  root.addEventListener('change', event => {
    const field = event.target.closest('[data-sequence]');
    if (field) commitNumber(field);
  });
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-step]');
    if (!button) return;
    const step = Number(button.dataset.step);
    reorder(button, (rows, row) => stepSequence(rows, row, step));
    // A button just turned off passes the focus to the other arrow.
    const other = button.closest('[data-row]')
      .querySelector(`[data-step="${-step}"]`);
    (button.disabled ? other : button).focus();
  });
  root.addEventListener('drop', event => {
    const target = event.target.closest('[data-row]');
    if (!dragged || !target || dragged.closest('tbody') !== target.closest('tbody')) return;
    event.preventDefault();
    move(dragged, target, event.clientY > target.getBoundingClientRect().top + target.offsetHeight / 2);
    dragged.classList.remove('opacity-50'); dragged = null;
  });
  root.addEventListener('keydown', event => {
    if (event.target.matches('[data-handle]') && event.altKey && ['ArrowUp', 'ArrowDown'].includes(event.key)) {
      event.preventDefault(); const source = event.target.closest('[data-row]');
      const target = event.key === 'ArrowUp' ? source.previousElementSibling : source.nextElementSibling;
      if (target) { move(source, target, event.key === 'ArrowDown'); event.target.focus(); }
    }
    // Enter in the number field moves the row, as leaving it does.
    if (event.key === 'Enter' && event.target.matches('[data-sequence]')) {
      event.preventDefault(); event.target.blur();
    }
    if (event.key === 'Escape') closeMenus(true);
  });
  function closeMenus(focus = false) {
    root.querySelectorAll('[data-menu]').forEach(menu => {
      if (focus && !menu.classList.contains('hidden')) menu.parentElement.querySelector('[data-menu-toggle]').focus();

      menu.classList.add('hidden');
      menu.parentElement.querySelector('[data-menu-toggle]').setAttribute('aria-expanded', 'false');
    });
  }
  function openMenu(row) {
    const menu = row.querySelector('[data-menu]');
    const wasOpen = !menu.classList.contains('hidden'); closeMenus();
    if (!wasOpen) {
      menu.classList.remove('hidden'); row.querySelector('[data-menu-toggle]').setAttribute('aria-expanded', 'true');
      menu.querySelector('a, button')?.focus(); menu.scrollIntoView({block: 'nearest'});
    }
  }
  root.addEventListener('click', event => { const toggle = event.target.closest('[data-menu-toggle]'); if (toggle) openMenu(toggle.closest('[data-row]')); });
  root.querySelectorAll('[data-import]').forEach(form => {
    const input = form.querySelector('input[type="file"]');
    const dropzone = form.querySelector('[data-dropzone]');
    async function upload() {
      const file = input.files[0]; if (!file) return;
      const format = {csv: 'csv', tsv: 'tab', json: 'json', yaml: 'yaml', yml: 'yaml'}[file.name.split('.').pop().toLowerCase()];
      if (!format) { message('Choose a CSV, TSV, JSON or YAML file.'); input.value = ''; return; }
      try {
        await flush();
        form.querySelector('[data-format]')?.remove();
        const field = document.createElement('input'); field.type = 'hidden'; field.name = format; field.value = '1'; field.dataset.format = '';
        form.append(field); form.requestSubmit();
      } catch (_) { input.value = ''; }
    }
    input.addEventListener('change', upload);
    dropzone.addEventListener('dragover', event => { if (!dragged) { event.preventDefault(); dropzone.classList.add('border-blue-500'); } });
    dropzone.addEventListener('dragleave', () => dropzone.classList.remove('border-blue-500'));
    dropzone.addEventListener('drop', event => {
      if (dragged) return;
      event.preventDefault(); dropzone.classList.remove('border-blue-500');
      if (event.dataTransfer.files.length !== 1) { message('Drop one file at a time.'); return; }
      input.files = event.dataTransfer.files; upload();
    });
  });
})();
