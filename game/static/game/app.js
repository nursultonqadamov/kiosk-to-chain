// Progressive enhancement only: every page and action works without this file.
(function () {
  "use strict";

  function fmt(cents) {
    var sign = cents < 0 ? "−" : "";
    cents = Math.abs(Math.round(cents));
    var units = String(Math.floor(cents / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
    return sign + "$" + units + "." + String(cents % 100).padStart(2, "0");
  }

  // Close toasts
  document.addEventListener("click", function (e) {
    var x = e.target.closest(".toast-x");
    if (x) x.closest(".toast").remove();
  });

  // Auto-submit selectors (store picker)
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // Custom period fields on the reports page
  document.querySelectorAll("[data-toggle-custom]").forEach(function (sel) {
    var box = sel.form.querySelector(".custom-range");
    sel.addEventListener("change", function () { if (box) box.hidden = sel.value !== "custom"; });
  });

  // Confirm + busy overlay for forms that ask for it
  var busy = document.getElementById("busy");
  var busyText = document.getElementById("busy-text");
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var question = form.getAttribute("data-confirm");
    if (question && !window.confirm(question)) {
      e.preventDefault();
      return;
    }
    var text = form.getAttribute("data-busy");
    if (text && busy) {
      busyText.textContent = text;
      busy.hidden = false;
    }
    form.querySelectorAll("button:not([type])").forEach(function (b) { b.classList.add("is-loading"); });
  });
  // Coming back with the browser's back button must not leave the overlay on screen
  window.addEventListener("pageshow", function () { if (busy) busy.hidden = true; });

  // Order form: live prices, totals and warnings (the server checks everything again)
  var form = document.getElementById("order-form");
  if (!form) return;
  var available = parseInt(form.getAttribute("data-available"), 10) || 0;
  var rows = Array.prototype.slice.call(form.querySelectorAll("#order-lines tbody tr"));
  var radios = Array.prototype.slice.call(form.querySelectorAll("input[name=supplier]"));
  var totalEl = document.getElementById("sum-total");
  var leftEl = document.getElementById("sum-left");
  var warn = document.getElementById("order-warn");
  var submit = document.getElementById("order-submit");

  function supplier() {
    var r = radios.filter(function (x) { return x.checked; })[0];
    return r ? { percent: +r.dataset.percent, min: +r.dataset.min } : { percent: 100, min: 1 };
  }

  function recalc() {
    var s = supplier();
    var total = 0, problems = [];
    rows.forEach(function (tr) {
      var unit = Math.floor((+tr.dataset.base * s.percent + 50) / 100);
      var qty = parseInt(tr.querySelector("input").value, 10) || 0;
      tr.querySelector(".unit").textContent = fmt(unit);
      tr.querySelector(".line-total").textContent = qty > 0 ? fmt(unit * qty) : "—";
      var bad = qty > 0 && qty < s.min;
      tr.classList.toggle("bad", bad);
      if (bad) problems.push(tr.cells[0].textContent.trim() + ": от " + s.min + " шт.");
      total += qty > 0 ? unit * qty : 0;
    });
    totalEl.textContent = fmt(total);
    leftEl.textContent = fmt(available - total);
    var over = total > available;
    leftEl.classList.toggle("over", over);
    var msgs = [];
    if (over) msgs.push("Не хватает " + fmt(total - available) + ": свободно только " + fmt(available) + ".");
    if (problems.length) msgs.push("Минимальная партия не набрана. " + problems.join("; "));
    warn.hidden = msgs.length === 0;
    warn.textContent = msgs.join(" ");
    submit.disabled = total === 0 || over || problems.length > 0;
  }

  form.addEventListener("input", recalc);
  form.addEventListener("change", recalc);
  recalc();
})();
