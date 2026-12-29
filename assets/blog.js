/* 차계산랩 블로그 — 카테고리 필터 (작은 스크립트) */
(function () {
  'use strict';

  function init() {
    var chips = Array.prototype.slice.call(document.querySelectorAll('.chip[data-filter]'));
    var cards = Array.prototype.slice.call(document.querySelectorAll('#post-list .post-card'));
    var empty = document.getElementById('filter-empty');
    if (!chips.length || !cards.length) return;

    function apply(filter) {
      var visible = 0;
      cards.forEach(function (card) {
        var on = filter === 'all' || card.getAttribute('data-category') === filter;
        if (on) card.removeAttribute('hidden');
        else card.setAttribute('hidden', '');
        if (on) visible += 1;
      });
      chips.forEach(function (chip) {
        chip.setAttribute('aria-pressed', chip.getAttribute('data-filter') === filter ? 'true' : 'false');
      });
      if (empty) {
        if (visible) empty.setAttribute('hidden', '');
        else empty.removeAttribute('hidden');
      }
    }

    chips.forEach(function (chip) {
      chip.addEventListener('click', function () {
        apply(chip.getAttribute('data-filter'));
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
