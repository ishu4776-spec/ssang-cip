/*!
 * 차계산랩 계산기 — 2027년 기준
 * - 자동차세 연납 (지방세법 제127조·제128조, 시행령 제122조·제125조)
 * - 취득세 (지방세법 제12조·제151조, 지방세특례제한법 제66조·제67조)
 * - 신차 할부 (원리금균등)
 * 외부 라이브러리 없이 동작합니다. 계산 결과는 참고용 추정치입니다.
 */
(function (root) {
  'use strict';

  var TAX_YEAR = 2027;

  /* 10원 미만 절사 (지방세 끝수 처리) */
  function floor10(value) {
    if (!isFinite(value)) return 0;
    return Math.floor((value + 1e-6) / 10) * 10;
  }

  function toNumber(value, fallback) {
    var n = Number(value);
    return isFinite(n) ? n : fallback;
  }

  function formatWon(value) {
    var n = Math.round(toNumber(value, 0));
    try {
      return n.toLocaleString('ko-KR') + '원';
    } catch (e) {
      return String(n) + '원';
    }
  }

  /* ── 1. 자동차세 연납 ─────────────────────────────── */

  var CAR_TAX_BRACKETS = [
    { max: 1000, rate: 80 },
    { max: 1600, rate: 140 },
    { max: Infinity, rate: 200 }
  ];

  var PREPAY_PERIODS = {
    1: { label: '1월 연납', range: '2027년 1월 16일 ~ 2월 1일', days: 334, denom: 365, share: 334 / 365 },
    3: { label: '3월 연납', range: '2027년 3월 16일 ~ 31일', days: 275, denom: 365, share: 275 / 365 },
    6: { label: '6월 연납', range: '2027년 6월 16일 ~ 30일', days: null, denom: null, share: 1 },
    9: { label: '9월 연납', range: '2027년 9월 16일 ~ 30일', days: 92, denom: 184, share: 92 / 184 }
  };

  /* 비영업용 승용차 배기량별 cc당 세액 */
  function carTaxRateForCc(cc) {
    for (var i = 0; i < CAR_TAX_BRACKETS.length; i++) {
      if (cc <= CAR_TAX_BRACKETS[i].max) return CAR_TAX_BRACKETS[i].rate;
    }
    return 200;
  }

  /* 차령 경감 계수: 3년차 5% ~ 12년차 50% (2년 이하 0%) */
  function carTaxAgeFactor(age) {
    if (age >= 3) {
      var capped = Math.min(age, 12);
      return 1 - 0.05 * (capped - 2);
    }
    return 1;
  }

  /*
   * options: { vehicle: 'ice' | 'ev', cc, regYear, regMonth, month: 1|3|6|9, year }
   * 반환: 정상 연세액, 지방교육세, 연납 공제액, 최종 납부액 등
   */
  function calcCarTaxAnnual(options) {
    var o = options || {};
    var year = Math.floor(toNumber(o.year, TAX_YEAR));
    var month = Number(o.month);
    if (!PREPAY_PERIODS[month]) month = 1;
    var period = PREPAY_PERIODS[month];
    var vehicle = o.vehicle === 'ev' ? 'ev' : 'ice';

    var q1, q2, annualBase, cc = 0, baseRate = 0, age1 = null, age2 = null;

    if (vehicle === 'ev') {
      /* 전기·수소 등 '그 밖의 승용자동차': 정액 100,000원 (차령 경감 없음) */
      annualBase = 100000;
      q1 = 50000;
      q2 = 50000;
    } else {
      cc = Math.max(0, Math.min(10000, Math.floor(toNumber(o.cc, 0))));
      baseRate = carTaxRateForCc(cc);
      annualBase = cc * baseRate;

      var regYear = Math.floor(toNumber(o.regYear, year));
      var regMonth = Math.min(12, Math.max(1, Math.floor(toNumber(o.regMonth, 1))));
      if (regMonth <= 6) {
        age1 = age2 = year - regYear + 1;
      } else {
        age1 = year - regYear;      /* 제1기분 차령 */
        age2 = year - regYear + 1;  /* 제2기분 차령 */
      }
      q1 = floor10((annualBase / 2) * carTaxAgeFactor(age1));
      q2 = floor10((annualBase / 2) * carTaxAgeFactor(age2));
    }

    var annualTax = q1 + q2;          /* 자동차세 본세 */
    var eduTax = annualTax * 0.3;     /* 지방교육세 30% */
    var annualTotal = annualTax + eduTax;

    var secondHalf = q2 + q2 * 0.3;   /* 제2기분 세액(자동차세 + 지방교육세) */
    var discount;
    if (month === 1 || month === 3) {
      discount = floor10(annualTotal * period.share * 0.05);
    } else if (month === 6) {
      discount = floor10(secondHalf * 0.05);
    } else {
      discount = floor10(secondHalf * (92 / 184) * 0.05);
    }
    /* 법 제128조 제3항 공제 상한: 남은 기간 세액의 10% */
    discount = Math.min(discount, floor10(annualTotal * 0.10));
    if (discount < 0) discount = 0;

    var payable = annualTotal - discount;

    return {
      year: year,
      vehicle: vehicle,
      cc: cc,
      baseRate: baseRate,
      q1: q1,
      q2: q2,
      annualTax: annualTax,
      eduTax: eduTax,
      annualTotal: annualTotal,
      secondHalf: secondHalf,
      discount: discount,
      payable: payable,
      effectiveRate: annualTotal > 0 ? (discount / annualTotal) * 100 : 0,
      periodLabel: period.label,
      periodRange: period.range,
      age1: age1,
      age2: age2
    };
  }

  /* ── 2. 취득세 ────────────────────────────────────── */

  var ACQ_TYPES = {
    passenger: { rate: 0.07, label: '비영업용 승용차 (7%)' },
    compact: { rate: 0.04, label: '경형 승용차 (4%)' },
    commercial: { rate: 0.05, label: '비영업용 승합·화물차 (5%)' }
  };

  var EV_REDUCTION_2027 = 900000;   /* 2026-12-29 국회 본회의 통과 개정안(공포 전) */
  var HYDROGEN_REDUCTION = 1400000; /* 2027-12-31까지 */
  var COMPACT_REDUCTION = 750000;   /* 2027-12-31까지 */

  /*
   * options: { price, priceMode: 'incl' | 'excl', vehicleType: 'passenger'|'compact'|'commercial',
   *            eco: 'none' | 'hybrid' | 'ev' | 'hydrogen' }
   */
  function calcAcquisitionTax(options) {
    var o = options || {};
    var price = Math.max(0, Math.floor(toNumber(o.price, 0)));
    var priceMode = o.priceMode === 'excl' ? 'excl' : 'incl';
    var vehicleType = ACQ_TYPES[o.vehicleType] ? o.vehicleType : 'passenger';
    var eco = o.eco || 'none';

    /* 과세표준: 부가가치세를 제외한 취득가액 */
    var taxBase = priceMode === 'incl' ? Math.floor(price / 1.1) : price;

    var rate = ACQ_TYPES[vehicleType].rate;
    var acqTax = floor10(taxBase * rate);
    var eduRate = Math.max(0, rate - 0.02) * 0.2; /* 지방교육세: (세율 - 2%) × 20% */
    var eduTax = floor10(taxBase * eduRate);

    var reduction = 0;
    var reductionLabel = '해당 없음';
    var notes = [];

    if (vehicleType === 'compact') {
      reduction = Math.min(COMPACT_REDUCTION, acqTax);
      reductionLabel = '경형 승용차 취득세 감면 (75만원 한도, 2027년 12월 31일까지)';
      if (eco !== 'none') {
        notes.push('경형 승용차는 경차 취득세 감면(75만원 한도)을 적용했습니다. 친환경차 감면과의 중복 적용 여부는 관할 구청에 확인하세요.');
      }
    } else if (eco === 'ev') {
      reduction = Math.min(EV_REDUCTION_2027, acqTax);
      reductionLabel = '전기차 취득세 감면 (2027년 90만원 한도)';
      notes.push('전기차 취득세 감면 90만원 한도는 2026년 12월 29일 국회 본회의를 통과한 개정안 기준입니다(공포 전). 공포되지 않으면 2027년 1월 1일 취득분부터 감면이 없습니다.');
    } else if (eco === 'hydrogen') {
      reduction = Math.min(HYDROGEN_REDUCTION, acqTax);
      reductionLabel = '수소전기차 취득세 감면 (140만원 한도, 2027년 12월 31일까지)';
    } else if (eco === 'hybrid') {
      reduction = 0;
      reductionLabel = '없음 — 하이브리드 취득세 감면은 2024년 12월 31일 종료';
      notes.push('하이브리드차 취득세 감면(40만원)은 2024년 12월 31일로 종료되어 2027년에는 적용되지 않습니다.');
    }

    if (reduction > acqTax) reduction = acqTax;
    var payable = Math.max(0, acqTax - reduction) + eduTax;

    return {
      price: price,
      priceMode: priceMode,
      taxBase: taxBase,
      vehicleType: vehicleType,
      eco: eco,
      rate: rate,
      acqTax: acqTax,
      eduRate: eduRate,
      eduTax: eduTax,
      reduction: reduction,
      reductionLabel: reductionLabel,
      payable: payable,
      totalBeforeReduction: acqTax + eduTax,
      notes: notes
    };
  }

  /* ── 3. 신차 할부 (원리금균등) ────────────────────── */

  /*
   * options: { price, down, ratePct, months }
   */
  function calcAutoLoan(options) {
    var o = options || {};
    var price = Math.max(0, toNumber(o.price, 0));
    var down = Math.min(price, Math.max(0, toNumber(o.down, 0)));
    var months = Math.max(1, Math.min(120, Math.round(toNumber(o.months, 60))));
    var ratePct = Math.max(0, toNumber(o.ratePct, 0));
    var principal = price - down;

    var r = ratePct / 100 / 12;
    var monthly, total, interest, monthlyRounded;

    if (principal <= 0) {
      monthly = 0;
      monthlyRounded = 0;
      total = 0;
      interest = 0;
    } else if (r === 0) {
      monthly = principal / months;
      monthlyRounded = Math.round(monthly);
      total = principal;
      interest = 0;
    } else {
      var f = Math.pow(1 + r, months);
      monthly = principal * r * f / (f - 1);
      monthlyRounded = Math.round(monthly);
      total = monthlyRounded * months;
      interest = total - principal;
    }

    return {
      price: price,
      down: down,
      principal: principal,
      months: months,
      ratePct: ratePct,
      monthly: Math.round(monthly),
      total: Math.round(total),
      interest: Math.round(interest),
      totalOutlay: Math.round(down + total),
      principalShare: total > 0 ? (principal / total) * 100 : 100
    };
  }

  var api = {
    TAX_YEAR: TAX_YEAR,
    floor10: floor10,
    carTaxRateForCc: carTaxRateForCc,
    carTaxAgeFactor: carTaxAgeFactor,
    calcCarTaxAnnual: calcCarTaxAnnual,
    calcAcquisitionTax: calcAcquisitionTax,
    calcAutoLoan: calcAutoLoan
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  root.ChaegyesanCalc = api;

  /* ── 브라우저 UI 연결 ─────────────────────────────── */
  if (typeof document === 'undefined') return;

  function $(id) { return document.getElementById(id); }

  function setText(id, text) {
    var el = $(id);
    if (el) el.textContent = text;
  }

  /* 탭 전환 */
  function initTabs() {
    var tabs = Array.prototype.slice.call(document.querySelectorAll('[data-tab]'));
    var panels = Array.prototype.slice.call(document.querySelectorAll('[data-panel]'));
    if (!tabs.length) return;

    function activate(name, updateHash) {
      tabs.forEach(function (tab) {
        var on = tab.getAttribute('data-tab') === name;
        tab.setAttribute('aria-selected', on ? 'true' : 'false');
        tab.setAttribute('tabindex', on ? '0' : '-1');
      });
      panels.forEach(function (panel) {
        var on = panel.getAttribute('data-panel') === name;
        if (on) panel.removeAttribute('hidden');
        else panel.setAttribute('hidden', '');
      });
      if (updateHash && history.replaceState) {
        history.replaceState(null, '', '#' + name);
      }
    }

    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        activate(tab.getAttribute('data-tab'), true);
      });
      tab.addEventListener('keydown', function (event) {
        var idx = tabs.indexOf(tab);
        var next = null;
        if (event.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
        if (event.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
        if (next) {
          event.preventDefault();
          next.focus();
          activate(next.getAttribute('data-tab'), true);
        }
      });
    });

    var names = tabs.map(function (t) { return t.getAttribute('data-tab'); });
    var initial = (location.hash || '').replace('#', '');
    if (names.indexOf(initial) === -1) initial = names[0];
    activate(initial, false);
  }

  /* 1) 자동차세 연납 */
  function initCarTax() {
    if (!$('ct-cc')) return;

    function update() {
      var vehicle = $('ct-vehicle').value;
      var isEv = vehicle === 'ev';
      var ccField = $('ct-cc-field');
      var regField = $('ct-reg-field');
      if (ccField) ccField.classList.toggle('is-disabled', isEv);
      if (regField) regField.classList.toggle('is-disabled', isEv);
      if ($('ct-cc')) $('ct-cc').disabled = isEv;
      if ($('ct-reg-year')) $('ct-reg-year').disabled = isEv;
      if ($('ct-reg-month')) $('ct-reg-month').disabled = isEv;

      var res = calcCarTaxAnnual({
        vehicle: vehicle,
        cc: $('ct-cc').value,
        regYear: $('ct-reg-year').value,
        regMonth: $('ct-reg-month').value,
        month: $('ct-month').value
      });

      setText('ct-payable', formatWon(res.payable));
      setText('ct-annual-total', formatWon(res.annualTotal));
      setText('ct-annual-tax', formatWon(res.annualTax) + (isEv ? ' (정액)' : ' (' + res.cc.toLocaleString('ko-KR') + 'cc × ' + res.baseRate + '원)'));
      setText('ct-edu-tax', formatWon(res.eduTax));
      setText('ct-discount', '−' + formatWon(res.discount));
      setText('ct-rate', res.effectiveRate.toFixed(2) + '%');
      setText('ct-period', res.periodLabel + ' · ' + res.periodRange);

      var note;
      if (isEv) {
        note = '전기 승용차는 배기량과 차령에 관계없이 연 100,000원 정액(지방교육세 30% 별도)입니다.';
      } else if (res.age1 === null) {
        note = '';
      } else if (res.age1 === res.age2) {
        note = '2027년 과세연도 차령 ' + Math.max(res.age1, 1) + '년 → 경감률 ' + Math.round((1 - carTaxAgeFactor(res.age1)) * 100) + '% 적용';
      } else {
        note = '2027년 차령: 1기분 ' + Math.max(res.age1, 1) + '년(경감 ' + Math.round((1 - carTaxAgeFactor(res.age1)) * 100) + '%), 2기분 ' + Math.max(res.age2, 1) + '년(경감 ' + Math.round((1 - carTaxAgeFactor(res.age2)) * 100) + '%)';
      }
      setText('ct-age-note', note);
    }

    ['ct-vehicle', 'ct-cc', 'ct-reg-year', 'ct-reg-month', 'ct-month'].forEach(function (id) {
      var el = $(id);
      if (el) {
        el.addEventListener('input', update);
        el.addEventListener('change', update);
      }
    });
    update();
  }

  /* 2) 취득세 */
  function initAcquisition() {
    if (!$('aq-price')) return;

    function update() {
      var res = calcAcquisitionTax({
        price: $('aq-price').value,
        priceMode: $('aq-mode').value,
        vehicleType: $('aq-type').value,
        eco: $('aq-eco').value
      });

      setText('aq-payable', formatWon(res.payable));
      setText('aq-base', formatWon(res.taxBase));
      setText('aq-acq', formatWon(res.acqTax) + ' (' + (res.rate * 100) + '%)');
      setText('aq-edu', formatWon(res.eduTax) + ' (' + (res.eduRate * 100).toFixed(1) + '%)');
      setText('aq-reduction', res.reduction > 0 ? '−' + formatWon(res.reduction) : '0원');
      setText('aq-reduction-label', res.reductionLabel);
      setText('aq-before', formatWon(res.totalBeforeReduction));

      var notesEl = $('aq-notes');
      if (notesEl) {
        if (res.notes.length) {
          notesEl.innerHTML = '';
          res.notes.forEach(function (line) {
            var span = document.createElement('span');
            span.className = 'note-line';
            span.textContent = '· ' + line;
            notesEl.appendChild(span);
          });
          notesEl.removeAttribute('hidden');
        } else {
          notesEl.setAttribute('hidden', '');
        }
      }
    }

    ['aq-price', 'aq-mode', 'aq-type', 'aq-eco'].forEach(function (id) {
      var el = $(id);
      if (el) {
        el.addEventListener('input', update);
        el.addEventListener('change', update);
      }
    });
    update();
  }

  /* 3) 신차 할부 */
  function initLoan() {
    if (!$('ln-price')) return;

    function update() {
      var res = calcAutoLoan({
        price: $('ln-price').value,
        down: $('ln-down').value,
        ratePct: $('ln-rate').value,
        months: $('ln-months').value
      });

      setText('ln-principal', formatWon(res.principal));
      setText('ln-monthly', formatWon(res.monthly));
      setText('ln-interest', formatWon(res.interest));
      setText('ln-total', formatWon(res.total));
      setText('ln-outlay', formatWon(res.totalOutlay));

      var pShare = Math.max(0, Math.min(100, res.principalShare));
      var iShare = 100 - pShare;
      setText('ln-share-principal', '원금 ' + pShare.toFixed(1) + '%');
      setText('ln-share-interest', '이자 ' + iShare.toFixed(1) + '%');

      var barP = $('ln-bar-principal');
      var barI = $('ln-bar-interest');
      if (barP) barP.style.width = pShare + '%';
      if (barI) barI.style.width = iShare + '%';
    }

    ['ln-price', 'ln-down', 'ln-rate', 'ln-months'].forEach(function (id) {
      var el = $(id);
      if (el) {
        el.addEventListener('input', update);
        el.addEventListener('change', update);
      }
    });
    update();
  }

  function init() {
    initTabs();
    initCarTax();
    initAcquisition();
    initLoan();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
