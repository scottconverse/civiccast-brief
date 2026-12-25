// A button with data-confirm asks first. Capture phase, so it runs before the busy handler below
// and a cancelled form is never marked as sent.
document.addEventListener("submit", function (event) {
  var form = event.target;
  var button = event.submitter || form.querySelector("button[type=submit]");
  if (button && button.dataset.confirm && !window.confirm(button.dataset.confirm)) {
    event.preventDefault();
    event.stopPropagation();
  }
}, true);

// Shows that a pressed button is working: it is disabled and says what it is doing until the
// next page loads. Every action also ends on a page that says what happened.
document.addEventListener("submit", function (event) {
  var form = event.target;
  var button = event.submitter || form.querySelector("button[type=submit]");
  if (!button) return;
  if (form.dataset.sent === "1") { event.preventDefault(); return; }
  form.dataset.sent = "1";
  form.setAttribute("aria-busy", "true");
  button.dataset.label = button.textContent;
  button.textContent = button.dataset.busy || "Working…";
  button.classList.add("busy");
  // Disable after the browser has read the form, so the button's own value is still sent.
  setTimeout(function () { button.disabled = true; }, 0);
  var status = document.getElementById("busy-status");
  if (status) status.textContent = button.textContent;
});

// The strip over a story list: "Select all shown", how many are ticked, and what each button
// will do to them. With nothing ticked there is nothing to confirm; the desk says to tick one.
function ticksOf(strip) {
  return Array.from(document.querySelectorAll('input[type="checkbox"][form="' + strip.id + '"]'));
}
function countTicks(strip) {
  var ticks = ticksOf(strip);
  var ticked = ticks.filter(function (box) { return box.checked; });
  var n = ticked.length;
  var failed = ticked.filter(function (box) { return box.hasAttribute("data-failed"); }).length;
  strip.querySelector("[data-count]").textContent = n + " selected";
  var all = strip.querySelector("[data-select-all]");
  all.checked = n > 0 && n === ticks.length;
  all.indeterminate = n > 0 && n < ticks.length;
  strip.querySelectorAll("button[data-verb]").forEach(function (button) {
    button.textContent = button.dataset.verb + (n ? " " + n : "") + " selected";
    if (n && button.dataset.confirmTemplate) {
      button.dataset.confirm = button.dataset.confirmTemplate
        .replace("{n}", n)
        .replace("{stories}", n === 1 ? "story" : "stories");
      if (failed && button.dataset.verb === "Publish") {
        button.dataset.confirm += " Failed an automatic check: " + failed + " of " + n +
          ". The reason is on each row.";
      }
    } else {
      delete button.dataset.confirm;
    }
  });
}
document.addEventListener("change", function (event) {
  var box = event.target;
  if (!box || box.type !== "checkbox") return;
  if (box.hasAttribute("data-select-all")) {
    ticksOf(box.form).forEach(function (tick) { tick.checked = box.checked; });
    countTicks(box.form);
  } else if (box.form && box.form.hasAttribute("data-bulk")) {
    countTicks(box.form);
  }
});

// Sources: show only the fields for the chosen kind.
function showKindFields() {
  var select = document.getElementById("kind");
  if (!select) return;
  document.querySelectorAll("[data-kind]").forEach(function (block) {
    block.hidden = block.dataset.kind !== select.value;
  });
}
document.addEventListener("change", function (event) {
  if (event.target && event.target.id === "kind") showKindFields();
});

// Voices: show only the voice fields for the chosen engine. Without the script every engine's
// fields are shown, and the form still saves what was changed.
function showVoiceFields() {
  var select = document.getElementById("engine");
  if (!select) return;
  document.querySelectorAll("[data-voice-engine]").forEach(function (block) {
    block.hidden = block.dataset.voiceEngine !== select.value;
  });
}
document.addEventListener("change", function (event) {
  if (event.target && event.target.id === "engine") showVoiceFields();
});

// A page restored from the back/forward cache gets its buttons back.
window.addEventListener("pageshow", function () {
  document.querySelectorAll("form[data-sent]").forEach(function (form) {
    delete form.dataset.sent;
    form.removeAttribute("aria-busy");
  });
  document.querySelectorAll("button.busy").forEach(function (button) {
    button.disabled = false;
    button.textContent = button.dataset.label || button.textContent;
    button.classList.remove("busy");
  });
  var status = document.getElementById("busy-status");
  if (status) status.textContent = "";
  showKindFields();
  showVoiceFields();
  // Back restores the ticks, so count them again.
  document.querySelectorAll("form[data-bulk]").forEach(countTicks);
});

// A site update is under way: look again every 5 seconds until the page says how it ended. A page
// with something typed or a Redraft panel open is left alone, so no text is lost. It opens the
// item's own address: reloading a page that answered a press would send that press again.
var followed = document.querySelector("[data-follow]");
if (followed) {
  setInterval(function () {
    var typing = document.querySelector("details.redraft-panel[open], form[data-sent]");
    if (!typing) window.location.replace(followed.dataset.follow);
  }, 5000);
}
