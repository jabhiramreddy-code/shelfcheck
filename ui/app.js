'use strict';
const $ = id => document.getElementById(id);
const state = { pair: null, results: null, revealed: false, busy: false };
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const display = value => Array.isArray(value) ? value.join(' / ') : (value == null || value === '' ? 'No answer' : String(value));
function notice(message, error = false) { $('notice').textContent = message; $('notice').classList.toggle('error', error); }
function setBusy(busy, message = '') {
  state.busy = busy;
  $('load-pair').disabled = busy;
  $('evaluate').disabled = busy || !state.pair;
  $('reveal').disabled = busy || !state.pair;
  $('load-pair').textContent = busy && message === 'Loading pair…' ? message : 'Load pair ↗';
  $('evaluate').textContent = busy && message !== 'Loading pair…' ? 'Running evaluation…' : 'Run evaluation →';
  if (message) notice(message);
}
async function api(path, body) {
  const options = body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {};
  const response = await fetch(path, options);
  let data;
  try { data = await response.json(); } catch { throw new Error('The server returned an unexpected response.'); }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return data;
}
function render() {
  if (!state.pair) return;
  const pair = state.pair;
  $('question').textContent = pair.question;
  $('pair-meta').textContent = `${pair.skill} · seed ${pair.seed}`;
  $('reveal').textContent = state.revealed ? 'Hide answer key ↑' : 'Reveal answer key ↓';
  $('reveal').setAttribute('aria-expanded', String(state.revealed));
  $('case-grid').innerHTML = pair.cases.map((item, index) => {
    const result = state.results?.cases?.find(c => c.id === item.id);
    let details = '';
    if (state.revealed) details += `<div class="result-line"><span>Answer key</span><strong>${escapeHtml(display(item.reference))}</strong></div>`;
    if (result) details += `<div class="result-line"><span>Response</span><strong>${escapeHtml(display(result.response))}</strong></div><div class="result-line"><span>Grade</span><strong class="grade ${escapeHtml(result.status)}">${escapeHtml(String(result.status).replaceAll('_', ' '))}</strong></div>`;
    const imageUrl = escapeHtml(item.image_url);
    const imageNumber = index + 1;
    return `
      <article class="case-card">
        <div class="case-heading">
          <span>Image ${imageNumber}</span>
          <a href="${imageUrl}" target="_blank" rel="noopener"
             aria-label="Open image ${imageNumber} at full size">View full size</a>
        </div>
        <div class="image-wrap">
          <img src="${imageUrl}" alt="Shelf image ${imageNumber} for the shared question">
        </div>
        <div class="case-details">${details}</div>
      </article>`;
  }).join('');
  const summary = $('summary');
  summary.hidden = !state.results;
  if (state.results) {
    const m = state.results.metrics;
    const coverage = value => value == null ? '—' : `${Math.round(value * 100)}%`;
    const mode = state.results.provider === 'demo' ? 'Scripted demo · scoring check' : `Local model · ${display(state.results.model || $('model').value)}`;
    summary.innerHTML = `<h3>${escapeHtml(mode)}</h3><div class="metrics"><div class="metric"><strong>${escapeHtml(m.correct)} / ${escapeHtml(m.images)}</strong><span>Images correct</span></div><div class="metric"><strong>${escapeHtml(m.paired_correct)} / ${escapeHtml(m.pairs)}</strong><span>Pairs correct</span></div><div class="metric"><strong>${coverage(m.coverage)}</strong><span>Answer coverage</span></div></div>${state.results.question_only ? `<p>Question-only control: ${escapeHtml(state.results.question_only.correct)} / ${escapeHtml(state.results.question_only.images)} correct · ${coverage(state.results.question_only.coverage)} answer coverage. This control asks without an image.</p>` : ''}`;
  }
}
async function loadPair() {
  const source = document.querySelector('input[name="source"]:checked').value;
  const body = source === 'example' ? {source, example_id:$('example').value} : {source, seed:Number($('seed').value), skill:$('skill').value};
  if (source === 'generated' && ($('seed').value.trim() === '' || !Number.isSafeInteger(body.seed))) { notice('Enter a whole number for the seed.', true); return; }
  setBusy(true, 'Loading pair…');
  try { state.pair = await api('/api/pair', body); state.results = null; state.revealed = false; render(); notice('Pair ready. Compare the images or run an evaluation.'); }
  catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}
async function evaluate() {
  if (!state.pair) return;
  const provider = $('provider').value;
  const model = $('model').value.trim();
  if (provider === 'ollama' && !model) { notice('Enter the name of an installed Ollama vision model.', true); $('model').focus(); return; }
  setBusy(true, provider === 'ollama' ? 'Asking the local model. This may take a little while…' : 'Running the scripted evaluation…');
  state.results = null;
  render();
  try {
    state.results = await api('/api/evaluate', {
      pair_id: state.pair.id,
      provider,
      ...(provider === 'ollama' ? {model} : {}),
    });
    state.revealed = true;
    render();
    notice('Evaluation complete.');
  } catch (error) {
    notice(error.message, true);
  } finally {
    setBusy(false);
  }
}
document.querySelectorAll('input[name="source"]').forEach(input => input.addEventListener('change', () => {
  const generated = input.value === 'generated' && input.checked;
  $('example-fields').hidden = generated;
  $('generated-fields').hidden = !generated;
}));
$('provider').addEventListener('change', () => {
  const local = $('provider').value === 'ollama';
  $('model-field').hidden = !local;
  $('provider-help').textContent = local
    ? 'A local model answers using each shelf image.'
    : 'The demo uses a fixed reply so you can see how scoring works.';
});
$('load-pair').addEventListener('click', loadPair);
$('evaluate').addEventListener('click', evaluate);
$('reveal').addEventListener('click', () => { state.revealed = !state.revealed; render(); });
(async () => {
  try {
    const data = await api('/api/examples');
    if (!data.examples?.length) throw new Error('No example pairs are available.');
    $('example').innerHTML = data.examples.map((example, index) => `<option value="${escapeHtml(example.id)}">${escapeHtml(example.label || example.skill || `Example ${index + 1}`)}${example.seed != null ? ` · seed ${escapeHtml(example.seed)}` : ''}</option>`).join('');
    await loadPair();
  } catch (error) { $('example').innerHTML = '<option value="">Examples unavailable</option>'; $('question').textContent = 'Could not load an example pair.'; notice(error.message, true); }
})();
