(function () {
  // ჩეკბოქსზე დამოკიდებული ველების ჩვენება/დამალვა
  document.querySelectorAll('[data-show]').forEach(function (el) {
    var cb = document.getElementById(el.dataset.show);
    if (!cb) return;
    var sync = function () { el.style.display = cb.checked ? '' : 'none'; };
    cb.addEventListener('change', sync); sync();
  });

  var form = document.getElementById('bookingform');
  if (!form) return;

  // სტუმრების დამატება / წაშლა
  var guests = document.getElementById('guests');
  document.getElementById('addguest').addEventListener('click', function () {
    var tpl = document.getElementById('guesttpl');
    guests.appendChild(tpl.content.cloneNode(true));
    var inputs = guests.querySelectorAll('input[name=guest_first]');
    inputs[inputs.length - 1].focus();
  });
  guests.addEventListener('click', function (e) {
    if (e.target.matches('[data-remove-guest]')) e.target.closest('.guest').remove();
  });

  // ნომრის არჩევისას ფასის შევსება
  var room = document.getElementById('room');
  var price = document.getElementById('price');
  var mealPrice = document.getElementById('meal_price');
  room.addEventListener('change', function () {
    var opt = room.selectedOptions[0];
    if (opt && opt.value) { price.value = opt.dataset.price; mealPrice.value = opt.dataset.meal; }
    calc();
  });

  // ჯამის დათვლა
  var num = function (v) { v = parseFloat(String(v || '').replace(',', '.')); return isNaN(v) ? 0 : v; };
  var money = function (v) { return (Math.round(v * 100) / 100).toLocaleString('ka-GE') + ' ₾'; };
  var summary = document.getElementById('summary');
  function calc() {
    var ci = new Date(form.check_in.value), co = new Date(form.check_out.value);
    var nights = Math.round((co - ci) / 86400000);
    if (!(nights > 0)) { summary.innerHTML = '<span class="due">წასვლის თარიღი უნდა იყოს ჩამოსვლის შემდეგ.</span>'; return; }
    var people = num(form.people.value);
    var roomTotal = nights * num(price.value);
    var mealTotal = form.meals.checked ? nights * people * num(mealPrice.value) : 0;
    var discount = form.discount ? num(form.discount.value) : 0;
    var total = Math.max(roomTotal + mealTotal - discount, 0), deposit = num(form.deposit.value);
    summary.innerHTML =
      'ნომერი: ' + nights + ' ღამე × ' + money(num(price.value)) + ' = <b>' + money(roomTotal) + '</b><br>' +
      (form.meals.checked ? 'კვება: ' + nights + ' ღამე × ' + people + ' ადამ. × ' + money(num(mealPrice.value)) + ' = <b>' + money(mealTotal) + '</b><br>' : '') +
      (discount ? 'ფასდაკლება: − ' + money(discount) + '<br>' : '') +
      'ჯამი: <b>' + money(total) + '</b> · გარანტია: ' + money(deposit) + ' · დარჩენილი: <b>' + money(total - deposit) + '</b>';
  }
  form.addEventListener('input', calc);
  form.addEventListener('change', calc);
  // ჩამოსვლის შეცვლისას წასვლა ავტომატურად გადავწიოთ
  form.check_in.addEventListener('change', function () {
    if (form.check_out.value <= form.check_in.value) {
      var d = new Date(form.check_in.value); d.setUTCDate(d.getUTCDate() + 1);
      form.check_out.value = d.toISOString().slice(0, 10);
    }
    calc();
  });

  // ნომრების თავისუფლება არჩეულ თარიღებზე
  var panel = document.getElementById('availability');
  var availBody = document.getElementById('avail-body');
  var warning = document.getElementById('avail-warning');
  var lastRooms = [];
  var GROUPS = [
    ['free', '1. თავისუფალი'],
    ['freeing', '2. ამ თარიღზე გადიან'],
    ['freeing_extend', '3. ამ თარიღზე გადიან, მაგრამ მონიშნულია, რომ აგრძელებენ (დაურეკეთ და დააზუსტეთ)'],
    ['busy', 'დაკავებული']
  ];
  function esc(t) { var d = document.createElement('div'); d.textContent = t == null ? '' : t; return d.innerHTML; }
  function tileNote(r) {
    if (r.state === 'free') return '';
    if (r.state === 'busy') return (r.guest ? esc(r.guest) + '<br>' : '') + r.from_date + ' – ' + r.until;
    return (r.guest ? esc(r.guest) + '<br>' : '') + (r.phone ? '☎ ' + esc(r.phone) + '<br>' : '') + 'გადის ' + r.until;
  }
  function renderAvailability() {
    var html = '';
    GROUPS.forEach(function (g) {
      var list = lastRooms.filter(function (r) { return r.state === g[0]; });
      if (!list.length) return;
      var tiles = list.map(function (r) {
        return '<button type="button" class="tile ' + r.state + (String(r.id) === room.value ? ' selected' : '') +
          '" data-id="' + r.id + '"' + (r.state === 'busy' ? ' disabled' : '') + '><b>' + esc(r.name) + '</b><small>' +
          tileNote(r) + '</small></button>';
      }).join('');
      var body = '<div class="tiles">' + tiles + '</div>';
      if (g[0] === 'busy') {
        html += '<details class="avail-group"><summary>' + g[1] + ' <span class="count">(' + list.length + ')</span></summary>' + body + '</details>';
      } else {
        html += '<div class="avail-group"><h3>' + g[1] + ' <span class="count">(' + list.length + ')</span></h3>' + body + '</div>';
      }
    });
    availBody.className = '';
    availBody.innerHTML = html || '<span class="muted">აქტიური ნომრები არ არის.</span>';
    // ჯგუფური ჯავშნის ჩეკბოქსები
    var byId = {};
    lastRooms.forEach(function (r) { byId[r.id] = r; });
    document.querySelectorAll('.roomchecks label[data-room]').forEach(function (l) {
      var r = byId[l.dataset.room];
      l.className = 'check ' + (r ? r.state : '');
      var cb = l.querySelector('input');
      cb.disabled = !!(r && r.state === 'busy');
      if (cb.disabled) cb.checked = false;
      l.title = r && r.state !== 'free' ? (r.guest || '') + ' ' + (r.until ? 'გადის ' + r.until : '') : '';
    });
    updateWarning();
  }
  function updateWarning() {
    var sel = lastRooms.filter(function (r) { return String(r.id) === room.value; })[0];
    var msg = '';
    if (sel && sel.state === 'freeing_extend') {
      msg = esc(sel.name) + ': მიმდინარე სტუმარი (' + esc(sel.guest || '—') + ') გადის ' + sel.until +
        ', მაგრამ მონიშნულია, რომ აგრძელებს. დაურეკეთ და დააზუსტეთ' +
        (sel.phone ? ': <a href="tel:' + esc(sel.phone) + '">☎ ' + esc(sel.phone) + '</a>' : ' (ტელეფონი არ არის ჩაწერილი)') +
        ' · <a href="/bookings/' + sel.booking_id + '" target="_blank">ჯავშნის ნახვა</a>';
    } else if (sel && sel.state === 'busy') {
      msg = esc(sel.name) + ' ამ თარიღებში დაკავებულია.';
    }
    warning.hidden = !msg;
    warning.innerHTML = msg;
  }
  var availTimer;
  function loadAvailability() {
    clearTimeout(availTimer);
    availTimer = setTimeout(function () {
      var ci = form.check_in.value, co = form.check_out.value;
      if (!ci || !co || co <= ci) { availBody.className = 'muted'; availBody.textContent = 'აირჩიეთ სწორი თარიღები.'; return; }
      var url = panel.dataset.url + '?check_in=' + ci + '&check_out=' + co + '&exclude=' + panel.dataset.exclude;
      fetch(url, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (data) {
        lastRooms = data.rooms || [];
        renderAvailability();
      });
    }, 150);
  }
  availBody.addEventListener('click', function (e) {
    var t = e.target.closest('.tile');
    if (!t || t.disabled) return;
    room.value = t.dataset.id;
    room.dispatchEvent(new Event('change'));
    renderAvailability();
  });
  room.addEventListener('change', updateWarning);
  form.check_in.addEventListener('change', loadAvailability);
  form.check_out.addEventListener('change', loadAvailability);
  loadAvailability();
  calc();
})();
