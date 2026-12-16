/* Light, Dark and Auto theme switch. Auto follows the phone or computer setting through CSS alone. */
(function () {
  'use strict';
  var root = document.documentElement;
  var media = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
  var still = window.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : null;
  var COLORS = { light: '#0a7aa3', dark: '#071a2e' };

  function stored() { try { return localStorage.getItem('hh-theme') || 'auto'; } catch (e) { return 'auto'; } }
  function choice() { return root.dataset.themeChoice || 'auto'; }
  function resolve(c) { return c === 'dark' || (c === 'auto' && media && media.matches) ? 'dark' : 'light'; }
  function paint(c) {
    root.dataset.themeChoice = c;
    root.dataset.theme = resolve(c);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute('content', COLORS[root.dataset.theme]); }
    document.querySelectorAll('.theme-switch button').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.themeValue === c));
    });
  }
  function choose(c, button) {
    try { localStorage.setItem('hh-theme', c); } catch (e) { /* storage blocked */ }
    var changes = resolve(c) !== root.dataset.theme;
    if (!changes || !document.startViewTransition || (still && still.matches) || !button) { paint(c); return; }
    // The new colours spread out like a ripple from the button that was pressed.
    var r = button.getBoundingClientRect();
    var x = r.left + r.width / 2, y = r.top + r.height / 2;
    var radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.classList.add('theme-rippling');
    var t = document.startViewTransition(function () { paint(c); });
    t.finished.finally(function () { root.classList.remove('theme-rippling'); });
    t.ready.then(function () {
      root.animate({ clipPath: ['circle(0px at ' + x + 'px ' + y + 'px)', 'circle(' + radius + 'px at ' + x + 'px ' + y + 'px)'] },
        { duration: 650, easing: 'cubic-bezier(.2,.7,.2,1)', pseudoElement: '::view-transition-new(root)' });
    }).catch(function () { /* transition skipped */ });
  }

  document.querySelectorAll('.theme-switch').forEach(function (group) {
    group.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-theme-value]');
      if (b) { choose(b.dataset.themeValue, b); }
    });
  });
  if (media && media.addEventListener) {
    media.addEventListener('change', function () { if (choice() === 'auto') { paint('auto'); } });
  }
  // Auto is handled by CSS before this script runs, so only a saved Light or Dark choice changes anything here.
  paint(stored());
})();
