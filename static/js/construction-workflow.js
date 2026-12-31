/*
 * Construction document action affordances.
 *
 * HMX always treats destructive/terminal construction actions as explicit
 * commands.  The server remains authoritative; this small layer prevents
 * duplicate submissions and gives keyboard users a confirmation before a
 * terminal action is posted.
 */
(function () {
  "use strict";

  var terminalActions = new Set(["complete", "cancel", "archive"]);
  document.querySelectorAll("[data-construction-action-form]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var entity = form.dataset.constructionEntity || "";
      if (!entity.startsWith("construction-")) return;
      var action = form.dataset.constructionAction || "";
      if (terminalActions.has(action) && form.dataset.constructionConfirmed !== "true") {
        var label = action.replace(/-/g, " ");
        if (!window.confirm("Confirm construction action: " + label + "?")) {
          event.preventDefault();
          return;
        }
        form.dataset.constructionConfirmed = "true";
      }
      var submit = form.querySelector("button[type='submit']");
      if (submit) {
        submit.disabled = true;
        submit.setAttribute("aria-busy", "true");
      }
    });
  });
})();
