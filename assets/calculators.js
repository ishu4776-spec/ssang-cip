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

  function formatPct(value) {
    return (value * 100).toFixed(1).replace(/\.0$/, '');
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

  var EV_REDUCTION_2027 = 900000;   /* 2026-12-31 공포·2027-01-01 시행 확정(법률 제22178호) */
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
      notes.push('전기차 취득세 감면 90만원 한도는 2026년 12월 31일 공포되어 2027년 1월 1일부터 시행 확정되었습니다(법률 제22178호, 2028~2029년 70만원).');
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
      setText('aq-acq', formatWon(res.acqTax) + ' (' + formatPct(res.rate) + '%)');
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

  /* 4) 글 안에 넣는 인라인 미니 계산기 (data-inline-calc="car-tax|acquisition|installment")
   *    - 위의 calcCarTaxAnnual / calcAcquisitionTax / calcAutoLoan 함수를 그대로 호출한다(공식 복제 금지).
   *    - 마운트 요소 안에 폼과 결과 상자를 DOM API(textContent)로만 그린다.
   */
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function makeSelect(options, value) {
    var sel = document.createElement('select');
    options.forEach(function (o) {
      var opt = document.createElement('option');
      opt.value = String(o.value);
      opt.textContent = o.label;
      if (String(o.value) === String(value)) opt.selected = true;
      sel.appendChild(opt);
    });
    if (!sel.value && options.length) sel.value = String(options[0].value);
    return sel;
  }

  function makeInput(value, attrs) {
    var input = document.createElement('input');
    var a = attrs || {};
    input.type = a.type || 'number';
    if (a.inputmode) input.setAttribute('inputmode', a.inputmode);
    if (a.min !== undefined) input.setAttribute('min', String(a.min));
    if (a.max !== undefined) input.setAttribute('max', String(a.max));
    if (a.step !== undefined) input.setAttribute('step', String(a.step));
    input.value = value === undefined || value === null ? '' : String(value);
    return input;
  }

  function inputWrap(input, unitText) {
    var wrap = el('div', 'ic-input-wrap');
    wrap.appendChild(input);
    if (unitText) wrap.appendChild(el('span', 'unit', unitText));
    return wrap;
  }

  function makeField(labelText, control) {
    var label = el('label', 'ic-field');
    label.appendChild(el('span', 'ic-label', labelText));
    label.appendChild(control);
    return label;
  }

  function makePair() {
    return el('div', 'ic-pair');
  }

  function makeResult(mainLabel) {
    var box = el('div', 'ic-result');
    box.setAttribute('aria-live', 'polite');
    var main = el('div', 'ic-result-main');
    main.appendChild(el('span', null, mainLabel));
    var big = el('strong', null, '-');
    main.appendChild(big);
    box.appendChild(main);
    var dl = el('dl', 'ic-rows');
    box.appendChild(dl);
    var note = el('p', 'ic-note');
    box.appendChild(note);
    return {
      box: box,
      big: big,
      note: note,
      addRow: function (label, cls) {
        var row = el('div');
        row.appendChild(el('dt', null, label));
        var dd = el('dd', cls || null, '-');
        row.appendChild(dd);
        dl.appendChild(row);
        return dd;
      }
    };
  }

  function bindUpdate(controls, update) {
    controls.forEach(function (c) {
      c.addEventListener('input', update);
      c.addEventListener('change', update);
    });
    update();
  }

  function ageNoteCarTax(res, isEv) {
    if (isEv) return '전기 승용차 정액(자동차세 100,000원 + 지방교육세 30%) — 차령 경감이 적용되지 않습니다.';
    if (res.age1 === null) return '';
    if (res.age1 === res.age2) {
      return '2027년 차령 ' + Math.max(res.age1, 1) + '년 → 경감률 ' + Math.round((1 - carTaxAgeFactor(res.age1)) * 100) + '% 적용';
    }
    return '2027년 차령: 1기분 ' + Math.max(res.age1, 1) + '년(경감 ' + Math.round((1 - carTaxAgeFactor(res.age1)) * 100) + '%), 2기분 '
      + Math.max(res.age2, 1) + '년(경감 ' + Math.round((1 - carTaxAgeFactor(res.age2)) * 100) + '%)';
  }

  function mountCarTax(grid, d) {
    var form = el('div', 'ic-form');

    var vehicleSel = makeSelect([
      { value: 'ice', label: '비영업용 승용차 (배기량 기준)' },
      { value: 'ev', label: '전기 승용차 (정액 100,000원)' }
    ], d.vehicle || 'ice');
    vehicleSel.setAttribute('aria-label', '차량 유형');
    form.appendChild(makeField('차량 유형', vehicleSel));

    var ccInput = makeInput(d.cc !== undefined ? d.cc : 1598, { inputmode: 'numeric', min: 0, max: 10000, step: 1 });
    ccInput.setAttribute('aria-label', '배기량 (cc)');
    var ccField = makeField('배기량', inputWrap(ccInput, 'cc'));
    form.appendChild(ccField);

    var yearOpts = [];
    for (var y = 2027; y >= 1995; y--) yearOpts.push({ value: y, label: y + '년' });
    var monthOpts = [];
    for (var m = 1; m <= 12; m++) monthOpts.push({ value: m, label: m + '월' });
    var regYearSel = makeSelect(yearOpts, d.regYear || 2026);
    regYearSel.setAttribute('aria-label', '최초 등록 연도');
    var regMonthSel = makeSelect(monthOpts, d.regMonth || 3);
    regMonthSel.setAttribute('aria-label', '최초 등록 월');
    var regField = el('label', 'ic-field');
    regField.appendChild(el('span', 'ic-label', '최초 등록 연·월 (차령 경감용)'));
    var regPair = makePair();
    regPair.appendChild(regYearSel);
    regPair.appendChild(regMonthSel);
    regField.appendChild(regPair);
    form.appendChild(regField);

    var monthSel = makeSelect([
      { value: 1, label: '1월 연납 — 연세액 약 4.58% 공제' },
      { value: 3, label: '3월 연납 — 약 3.77% 공제' },
      { value: 6, label: '6월 연납 — 약 2.5% 공제' },
      { value: 9, label: '9월 연납 — 약 1.25% 공제' }
    ], d.month || 1);
    monthSel.setAttribute('aria-label', '연납 시기');
    form.appendChild(makeField('연납 시기 (2027년)', monthSel));

    var resBox = makeResult('연납 후 납부액');
    var totalDd = resBox.addRow('정상 연세액 (자동차세 + 지방교육세)');
    var discountDd = resBox.addRow('연납 공제액', 'neg');
    var rateDd = resBox.addRow('연세액 대비 공제율');

    function update() {
      var isEv = vehicleSel.value === 'ev';
      ccField.classList.toggle('is-disabled', isEv);
      regField.classList.toggle('is-disabled', isEv);
      ccInput.disabled = isEv;
      regYearSel.disabled = isEv;
      regMonthSel.disabled = isEv;

      var res = calcCarTaxAnnual({
        vehicle: vehicleSel.value,
        cc: ccInput.value,
        regYear: regYearSel.value,
        regMonth: regMonthSel.value,
        month: monthSel.value
      });
      resBox.big.textContent = formatWon(res.payable);
      totalDd.textContent = formatWon(res.annualTotal);
      discountDd.textContent = '−' + formatWon(res.discount);
      rateDd.textContent = res.effectiveRate.toFixed(2) + '%';
      resBox.note.textContent = ageNoteCarTax(res, isEv);
    }

    bindUpdate([vehicleSel, ccInput, regYearSel, regMonthSel, monthSel], update);
    grid.appendChild(form);
    grid.appendChild(resBox.box);
  }

  function mountAcquisition(grid, d) {
    var form = el('div', 'ic-form');

    var priceInput = makeInput(d.price !== undefined ? d.price : 44000000, { inputmode: 'numeric', min: 0, step: 100000 });
    priceInput.setAttribute('aria-label', '차량 가격');
    form.appendChild(makeField('차량 가격', inputWrap(priceInput, '원')));

    var modeSel = makeSelect([
      { value: 'incl', label: '부가세 포함 판매가격 (출고가)' },
      { value: 'excl', label: '부가세 제외 (과세표준 직접 입력)' }
    ], d.priceMode || 'incl');
    modeSel.setAttribute('aria-label', '가격 기준');
    form.appendChild(makeField('가격 기준', modeSel));

    var typeSel = makeSelect([
      { value: 'passenger', label: '비영업용 승용차 — 7%' },
      { value: 'compact', label: '경형 승용차 — 4%' },
      { value: 'commercial', label: '비영업용 승합·화물차 — 5%' }
    ], d.vehicleType || 'passenger');
    typeSel.setAttribute('aria-label', '차종');
    form.appendChild(makeField('차종', typeSel));

    var ecoSel = makeSelect([
      { value: 'none', label: '일반 (해당 없음)' },
      { value: 'hybrid', label: '하이브리드' },
      { value: 'ev', label: '전기차' },
      { value: 'hydrogen', label: '수소전기차' }
    ], d.eco || 'none');
    ecoSel.setAttribute('aria-label', '친환경차 구분');
    form.appendChild(makeField('친환경차 구분', ecoSel));

    var resBox = makeResult('예상 납부액 (취득세 + 지방교육세)');
    var baseDd = resBox.addRow('과세표준 (부가세 제외)');
    var acqDd = resBox.addRow('취득세');
    var eduDd = resBox.addRow('지방교육세 (별도)');
    var redDd = resBox.addRow('감면액', 'neg');

    function update() {
      var res = calcAcquisitionTax({
        price: priceInput.value,
        priceMode: modeSel.value,
        vehicleType: typeSel.value,
        eco: ecoSel.value
      });
      resBox.big.textContent = formatWon(res.payable);
      baseDd.textContent = formatWon(res.taxBase);
      acqDd.textContent = formatWon(res.acqTax) + ' (' + formatPct(res.rate) + '%)';
      eduDd.textContent = formatWon(res.eduTax) + ' (' + (res.eduRate * 100).toFixed(1) + '%)';
      redDd.textContent = res.reduction > 0 ? '−' + formatWon(res.reduction) : '0원';

      resBox.note.textContent = '';
      var line = el('span', 'note-line', '적용 감면: ' + res.reductionLabel);
      resBox.note.appendChild(line);
      res.notes.forEach(function (text) {
        resBox.note.appendChild(el('span', 'note-line', '· ' + text));
      });
      resBox.note.appendChild(el('span', 'note-line', '취득일부터 60일 이내 신고·납부(지방세법 제20조).'));
    }

    bindUpdate([priceInput, modeSel, typeSel, ecoSel], update);
    grid.appendChild(form);
    grid.appendChild(resBox.box);
  }

  function mountInstallment(grid, d) {
    var form = el('div', 'ic-form');

    var priceInput = makeInput(d.price !== undefined ? d.price : 30000000, { inputmode: 'numeric', min: 0, step: 100000 });
    priceInput.setAttribute('aria-label', '차량 가격');
    form.appendChild(makeField('차량 가격', inputWrap(priceInput, '원')));

    var downInput = makeInput(d.down !== undefined ? d.down : 5000000, { inputmode: 'numeric', min: 0, step: 100000 });
    downInput.setAttribute('aria-label', '선수금·보조금');
    form.appendChild(makeField('선수금 · 보조금', inputWrap(downInput, '원')));

    var rateInput = makeInput(d.ratePct !== undefined ? d.ratePct : 5, { inputmode: 'decimal', min: 0, max: 30, step: 0.1 });
    rateInput.setAttribute('aria-label', '연 금리');
    form.appendChild(makeField('연 금리', inputWrap(rateInput, '%')));

    var monthSel = makeSelect([12, 24, 36, 48, 60, 72].map(function (n) {
      return { value: n, label: n + '개월' };
    }), d.months || 60);
    monthSel.setAttribute('aria-label', '할부 기간');
    form.appendChild(makeField('할부 기간', monthSel));

    var resBox = makeResult('월 납입금 (원리금균등)');
    var principalDd = resBox.addRow('대출원금 (차량가격 − 선수금)');
    var interestDd = resBox.addRow('총 이자');
    var totalDd = resBox.addRow('총 상환액 (원금 + 이자)');
    var outlayDd = resBox.addRow('총 부담 (선수금 + 총 상환액)');

    function update() {
      var res = calcAutoLoan({
        price: priceInput.value,
        down: downInput.value,
        ratePct: rateInput.value,
        months: monthSel.value
      });
      resBox.big.textContent = formatWon(res.monthly);
      principalDd.textContent = formatWon(res.principal);
      interestDd.textContent = formatWon(res.interest);
      totalDd.textContent = formatWon(res.total);
      outlayDd.textContent = formatWon(res.totalOutlay);
      resBox.note.textContent = '실제 금리는 은행·캐피탈·차량 가격과 신용도에 따라 달라집니다. 취득세·등록비·보험료는 별도입니다.';
    }

    bindUpdate([priceInput, downInput, rateInput, monthSel], update);
    grid.appendChild(form);
    grid.appendChild(resBox.box);
  }

  function initInlineCalcs() {
    var mounts = Array.prototype.slice.call(document.querySelectorAll('[data-inline-calc]'));
    mounts.forEach(function (root) {
      if (root.getAttribute('data-mounted') === '1') return;
      var type = root.getAttribute('data-inline-calc');
      var body = root.querySelector('[data-inline-calc-body]');
      if (!body) return;
      var defaults = {};
      try {
        defaults = JSON.parse(root.getAttribute('data-defaults') || '{}') || {};
      } catch (e) {
        defaults = {};
      }
      var mount = null;
      if (type === 'car-tax') mount = mountCarTax;
      else if (type === 'acquisition') mount = mountAcquisition;
      else if (type === 'installment') mount = mountInstallment;
      if (!mount) return;
      while (body.firstChild) body.removeChild(body.firstChild);
      var grid = el('div', 'ic-grid');
      mount(grid, defaults);
      body.appendChild(grid);
      root.setAttribute('data-mounted', '1');
    });
  }

  function init() {
    initTabs();
    initCarTax();
    initAcquisition();
    initLoan();
    initInlineCalcs();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
