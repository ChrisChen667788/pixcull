// Studio UI. Icons are decorative; the adjacent text or aria-label names the control.
for (const d of all('dialog')) {
  const title = d.querySelector('h2') || d.querySelector('b');
  if (!title) continue;
  if (!title.id) title.id = d.id + 'Title';
  d.setAttribute('aria-labelledby', title.id);
}
const tagSections = [
  ['选片状态', ['selected', 'manual', 'edited', 'untagged', 'unknown']],
  ['质量检测', ['issues', 'eyes', 'blur', 'over', 'under']],
  ['照片关系', ['duplicate', 'burst', 'similar']],
  ['标记类型', ['star', 'flag', 'color']],
  ['星级', marks.slice(0, 5).map((m) => 'tag:' + m)],
  ['色标与旗标', marks.slice(5).map((m) => 'tag:' + m)],
];
for (const [name, keys] of tagSections) {
  const group = node('fieldset'),
    legend = node('legend', name);
  group.append(legend);
  for (const key of keys)
    group.append($('criteria').querySelector('input[value="' + key + '"]').parentNode);
  $('criteria').append(group);
}
function updateFilterPreview() {
  const keys = all('#criteria input:checked').map((el) => el.value);
  const method = $('logic').value === 'and' ? 'every' : 'some';
  const total = keys.length
    ? job.rows.reduce((count, r) => count + Number(keys[method]((key) => match(r, key))), 0)
    : job.total;
  text('filterPreview', '符合条件 ' + total + ' / ' + job.total + ' 张');
}
$('criteria').onchange = $('logic').onchange = updateFilterPreview;

function updateOutput() {
  const jpeg = $('format').value === 'JPEG';
  const policy = $('wildPolicy').value;
  const protect = policy !== 'off';
  if (protect) $('keepGPS').checked = false;
  $('credit').disabled = protect;
  $('keepGPS').disabled = protect || !jpeg;
  $('jpegQuality').disabled = !jpeg;
  $('wildPolicyNote').hidden = !protect;
  text('wildPolicyNote', !protect ? '' :
    (policy === 'habitat' ? '改用连续编号，重建仅含尺寸的 XMP。' : '采用随机编号，不附 XMP。') +
    '不写定位、水印或原文件名。公开清单仅列新文件名和尺寸。请人工检查画面中的地标，分享时只选本次成品目录。');
  $('side').disabled = !!$('customSide').value;
  const side = $('customSide').value || $('side').value;
  text(
    'outputSummary',
    [
      $('format').selectedOptions[0].text,
      $('spaceOut').value,
      (side === '65535' ? '原始尺寸' : side + ' px') +
        ($('secondSide').value ? ' + ' + $('secondSide').value + ' px' : ''),
      protect ? $('wildPolicy').selectedOptions[0].text :
        jpeg && $('keepGPS').checked ? '包含位置信息' : '移除位置信息',
    ].join('　·　'),
  );
}
$('renderOut').oninput = updateOutput;
function displayResult(message) {
  text('editStatus', message);
  text('recipeState', message);
}
let heldOriginal = null;
function releaseOriginal() {
  if (!heldOriginal) return;
  const held = heldOriginal;
  heldOriginal = null;
  if (
    held === document.getElementById('big') &&
    detail &&
    job &&
    $('before').getAttribute('aria-pressed') === 'true'
  )
    $('before').click();
}
document.addEventListener('keydown', (e) => {
  if (
    e.key.toLowerCase() !== 'm' ||
    e.metaKey ||
    e.ctrlKey ||
    e.altKey ||
    e.repeat ||
    e.isComposing ||
    !detail ||
    !job ||
    !visible.length ||
    dialog() ||
    e.target.closest('input,textarea,select,[contenteditable=true]')
  )
    return;
  if ($('before').getAttribute('aria-pressed') !== 'true') {
    heldOriginal = $('big');
    $('before').click();
  }
});
window.addEventListener('keyup', (e) => {
  if (e.key.toLowerCase() === 'm') releaseOriginal();
});
window.addEventListener('blur', releaseOriginal);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) releaseOriginal();
});
$('inspector').setAttribute('aria-label', '检查器');
$('panelToggle').setAttribute('aria-controls', 'inspector');
let panelOverlay = false;
$('panelShade').onclick = () => $('closePanel').click();
$('inspector').addEventListener('keydown', (e) => {
  if (panelOverlay && e.key === 'Escape' && !e.isComposing && !dialog()) {
    e.preventDefault();
    e.stopPropagation();
    $('closePanel').click();
  }
});
function panelState() {
  const open = getComputedStyle($('inspector')).display !== 'none';
  $('panelToggle').setAttribute('aria-expanded', String(open));
  $('info').setAttribute('aria-expanded', String(open));
  const overlay = open && !$('work').hidden && matchMedia('(max-width:960px)').matches;
  if (overlay !== panelOverlay) {
    panelOverlay = overlay;
    for (const id of ['toolbar', 'canvas', 'foot']) $(id).inert = overlay;
    if (overlay) $('closePanel').focus({ preventScroll: true });
    else if (!$('work').hidden && !dialog() && !open) $('panelToggle').focus({ preventScroll: true });
  }
}
new ResizeObserver(panelState).observe($('inspector'));
new MutationObserver(panelState).observe($('work'), {
  attributes: true,
  attributeFilter: ['class', 'hidden'],
});
matchMedia('(max-width:960px)').addEventListener('change', panelState);
function setRangeTrack(control) {
  const min = Number(control.min),
    max = Number(control.max);
  const start = Math.max(0, (-min * 100) / (max - min)),
    end = ((control.valueAsNumber - min) * 100) / (max - min);
  control.style.setProperty('--from', Math.min(start, end) + '%');
  control.style.setProperty('--to', Math.max(start, end) + '%');
}
for (const ctl of all('#develop input[type=range]')) {
  setRangeTrack(ctl);
  ctl.addEventListener('input', () => setRangeTrack(ctl));
}
for (const key of ['power', 'feather']) {
  const v = node('output', $(key).value);
  $(key).after(v);
  $(key).oninput = () => {
    v.value = $(key).value;
  };
}

// Reuse one set of controls. The shelf has independent desktop and inspector
// disclosure states, so resizing does not expand a collapsed desktop shelf.
const desktopPresets = matchMedia('(min-width: 1200px)');
function placePresets() {
  const wide = desktopPresets.matches;
  const shelf = $('presets');
  const destination = wide ? $('detail') : $('mobilePresets');
  if (shelf.parentElement !== destination) destination.append(shelf);
  const toggle = $(wide ? 'presetToggle' : 'quickStyles');
  const open = toggle.getAttribute('aria-expanded') === 'true';
  shelf.hidden = !open;
  $('detail').classList.toggle('withoutPresets', wide && !open);
}
function togglePresets() {
  const toggle = $(desktopPresets.matches ? 'presetToggle' : 'quickStyles');
  const opening = toggle.getAttribute('aria-expanded') !== 'true';
  if (!opening && $('presets').contains(document.activeElement)) toggle.focus({ preventScroll: true });
  toggle.setAttribute('aria-expanded', String(opening));
  if (desktopPresets.matches) reframe(placePresets);
  else placePresets();
  if (opening) animateView($('presets'), { opacity: 0.5, transform: 'translateX(6px)' });
}
$('presetToggle').onclick = $('quickStyles').onclick = $('hidePresets').onclick = togglePresets;
desktopPresets.addEventListener('change', placePresets);
placePresets();
