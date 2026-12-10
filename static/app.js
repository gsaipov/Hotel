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
    var total = roomTotal + mealTotal, deposit = num(form.deposit.value);
    summary.innerHTML =
      'ნომერი: ' + nights + ' ღამე × ' + money(num(price.value)) + ' = <b>' + money(roomTotal) + '</b><br>' +
      (form.meals.checked ? 'კვება: ' + nights + ' ღამე × ' + people + ' ადამ. × ' + money(num(mealPrice.value)) + ' = <b>' + money(mealTotal) + '</b><br>' : '') +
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
  calc();
})();
