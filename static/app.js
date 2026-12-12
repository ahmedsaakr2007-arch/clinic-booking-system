// Confirm before a destructive submit. Kept in a file because the page's
// Content-Security-Policy refuses inline handlers.
document.addEventListener('submit', function (ev) {
  var form = ev.target.closest('form[data-confirm]');
  if (form && !window.confirm(form.getAttribute('data-confirm'))) {
    ev.preventDefault();
  }
});

// The booking form's submit button waits until a slot is actually chosen.
function syncSlotButton(form) {
  var button = form.querySelector('[data-slot-submit]');
  if (!button) return;
  var radios = form.querySelectorAll('input[name="slot"]');
  var anyUsable = Array.prototype.some.call(radios, function (r) { return !r.disabled; });
  var picked = Array.prototype.some.call(radios, function (r) { return r.checked; });
  button.disabled = !anyUsable || !picked;
}

document.addEventListener('DOMContentLoaded', function () {
  var forms = document.querySelectorAll('form[data-requires-slot]');
  Array.prototype.forEach.call(forms, function (form) {
    syncSlotButton(form);
    form.addEventListener('change', function (ev) {
      if (ev.target && ev.target.name === 'slot') syncSlotButton(form);
    });
  });
});


// The day strip: mark which edges still have days behind them so only those
// edges fade, and keep the chosen day in view without moving the page.
function syncDays() {
  var strip = document.querySelector('.days');
  if (!strip) return;
  var max = strip.scrollWidth - strip.clientWidth;
  var pos = Math.abs(strip.scrollLeft);        // RTL reports negative offsets
  strip.classList.toggle('more-start', pos > 4);
  strip.classList.toggle('more-end', pos < max - 4);
}

document.addEventListener('DOMContentLoaded', function () {
  var strip = document.querySelector('.days');
  if (!strip) return;
  var active = strip.querySelector('[aria-current="true"]');
  if (active && active.scrollIntoView) {
    active.scrollIntoView({block: 'nearest', inline: 'center'});
  }
  syncDays();
  strip.addEventListener('scroll', syncDays, {passive: true});
  window.addEventListener('resize', syncDays);
});
