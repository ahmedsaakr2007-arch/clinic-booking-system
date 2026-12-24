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
  if (active) {
    var target = active.offsetLeft + active.offsetWidth / 2 - strip.clientWidth / 2;
    strip.scrollLeft = Math.max(0, target);
  }
  syncDays();
  strip.addEventListener('scroll', syncDays, {passive: true});
  window.addEventListener('resize', syncDays);
});

// Compact header: hides on scroll down, returns on scroll up.
function bindHeaderScroll() {
  var hdr = document.querySelector('.site-head');
  if (!hdr) return;
  var last = window.pageYOffset || 0;
  var acc = 0;
  var tick = false;
  window.addEventListener('scroll', function () {
    if (tick) return;
    tick = true;
    requestAnimationFrame(function () {
      var y = window.pageYOffset || 0;
      var dy = y - last;
      if (y < 8) {
        acc = 0;
        hdr.classList.remove('is-hidden');
      } else {
        if ((dy > 0 && acc < 0) || (dy < 0 && acc > 0)) acc = 0;
        acc += dy;
        if (acc > 10) { hdr.classList.add('is-hidden'); acc = 10; }
        else if (acc < -8) { hdr.classList.remove('is-hidden'); acc = -8; }
      }
      last = y;
      tick = false;
    });
  }, { passive: true });
}

// Mobile menu: opens from the left.
function bindMobileMenu() {
  var menu = document.getElementById('mobile-menu');
  var btn = document.querySelector('[data-open-menu]');
  if (!menu || !btn) return;
  function open() {
    menu.classList.add('show');
    menu.setAttribute('aria-hidden', 'false');
    btn.setAttribute('aria-expanded', 'true');
    document.body.classList.add('menu-open');
    var first = menu.querySelector('a, button');
    if (first) first.focus({ preventScroll: true });
  }
  function close() {
    menu.classList.remove('show');
    menu.setAttribute('aria-hidden', 'true');
    btn.setAttribute('aria-expanded', 'false');
    document.body.classList.remove('menu-open');
  }
  btn.addEventListener('click', open);
  Array.prototype.forEach.call(menu.querySelectorAll('[data-close-menu]'), function (b) {
    b.addEventListener('click', close);
  });
  menu.addEventListener('click', function (e) {
    if (e.target.closest('a')) close();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') close();
  });
}

// Motion: masked headings, staggered reveals, a parallax-free hero trigger.
function bindMotion() {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce || !('IntersectionObserver' in window)) return;
  document.documentElement.classList.add('motion');
  requestAnimationFrame(function () {
    document.documentElement.classList.add('hero-ready');
  });
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (en) {
      if (en.isIntersecting) {
        en.target.classList.add('in');
        io.unobserve(en.target);
      }
    });
  }, { threshold: 0.12, rootMargin: '0px 0px -6% 0px' });
  Array.prototype.forEach.call(document.querySelectorAll('[data-reveal]'), function (el, i) {
    el.style.transitionDelay = ((i % 3) * 80) + 'ms';
    io.observe(el);
  });
  setTimeout(function () {
    Array.prototype.forEach.call(document.querySelectorAll('[data-reveal]:not(.in)'), function (el) {
      el.classList.add('in');
    });
    document.documentElement.classList.add('hero-ready');
  }, 2600);
}

document.addEventListener('DOMContentLoaded', function () {
  bindHeaderScroll();
  bindMobileMenu();
  bindMotion();
});
