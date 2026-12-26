// The two clauses of the demo procedure that the slider applies, as backend/agent/limits.py would: plain comparison, no model.
const MIN = 10.8;
const RULES = {
  critical: ['Critical', 'Repair the vessel, or approve a Level 2 fitness-for-service assessment, before it returns to service.', 'SOP-MNT-014, clause 3.1'],
  major: ['Major', 'Less than 1.0 mm above the minimum. Measure it again within 3 months.', 'SOP-MNT-014, clause 3.2'],
  ok: ['Within limits', 'At least 1.0 mm above the minimum, so neither thickness rule applies.', 'SOP-MNT-014, clauses 3.1 and 3.2'],
};
const judge = (mm) => { const t = Math.round(mm * 10), min = MIN * 10; return t < min ? 'critical' : t < min + 10 ? 'major' : 'ok'; }; // tenths, so 11.8 - 10.8 is exactly 1.0
console.assert([10.7, 10.8, 11.7, 11.8].map(judge).join() === 'critical,major,major,ok', 'limit check is wrong');

const $ = (s) => document.querySelector(s), mm = $('#mm');
const show = () => {
  const state = judge(+mm.value), bench = $('.bench');
  $('#sum').textContent = `${(+mm.value).toFixed(1)} ${+mm.value < MIN ? '<' : +mm.value > MIN ? '>' : '='} ${MIN}`;
  mm.setAttribute('aria-valuetext', `${mm.value} millimetres`);
  if (bench.dataset.state === state && bench.dataset.ready) return; // so a screen reader hears a verdict only when it changes
  bench.dataset.state = state; bench.dataset.ready = 1;
  ['strong', 'p', 'small'].forEach((t, i) => { $(`#verdict ${t}`).textContent = RULES[state][i]; });
};
mm.addEventListener('input', show); show();

$('[data-play]').addEventListener('click', () => $('video').play().catch(() => {}));
$('.copy').addEventListener('click', async (e) => {
  const b = e.currentTarget;
  try { await navigator.clipboard.writeText($('.term code').textContent); b.textContent = 'Copied'; }
  catch { getSelection().selectAllChildren($('.term code')); b.textContent = 'Press Ctrl or Cmd + C'; }
  setTimeout(() => { b.textContent = 'Copy commands'; }, 2000);
});
