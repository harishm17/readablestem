/* Error summary links: land on the field with its label, hint and error in view.
 *
 * Following a link to a form control scrolls the control itself to the top of the
 * window, so what explains it (the label, the hint and the error message above it) is
 * cut off. The CSS scroll-margin-top on form controls is the fallback without
 * JavaScript, but no fixed margin is enough on a narrow screen (320 CSS px, or 400%
 * zoom), where those lines wrap to several times their height. As the GOV.UK error
 * summary does, this scrolls the start of the field (its .field wrapper) to the top of
 * the window and then focuses the control without scrolling again.
 *
 * When the whole field is taller than the window, the focused control stays in view
 * (its bottom edge at the bottom of the window) and as much as fits above it shows.
 * The page works the same without this file; it is loaded by base.html (CSP
 * script-src 'self', no inline script).
 */
(function () {
  "use strict";

  var GAP = 8; // CSS px left between the top of the window and the field

  // What should be at the top of the window: the field's wrapper, else its label, else
  // an error message just above the target (the decision buttons of a review card).
  function startOf(target) {
    var field = target.closest(".field");
    if (field) return field;
    var label = target.id
      ? document.querySelector('label[for="' + CSS.escape(target.id) + '"]')
      : null;
    if (label) return label;
    var before = target.previousElementSibling;
    if (before && before.classList.contains("error-message")) return before;
    return target;
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!(event.target instanceof Element)) return;
    var link = event.target.closest(".error-summary a[href^='#']");
    if (!link) return;
    var target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
    if (!target) return;
    event.preventDefault();
    var top = startOf(target).getBoundingClientRect().top - GAP;
    var bottom = target.getBoundingClientRect().bottom + GAP;
    // Start of the field at the top, unless that leaves the control below the window.
    window.scrollBy(0, Math.max(top, bottom - window.innerHeight));
    target.focus({ preventScroll: true });
  });
})();

/* Times (UX review MF16). The server writes every time as
 * <time class="local-time" datetime="2026-10-09T23:32:00Z">Oct 9, 2026, 23:32 UTC</time>
 * (the `utc` template filter). This rewrites it in the reader's own time zone, with how
 * far away it is when that is within a week: "Fri, Oct 9, 6:32 PM CDT (in 23 hours)".
 * Without JavaScript the UTC text stays. The pages are in English, so the words are
 * English whatever the browser's language; only the time zone is the reader's. Lists
 * swapped in by htmx are rewritten too.
 */
(function () {
  "use strict";

  var LANG = document.documentElement.lang || "en";
  var WEEK_MS = 7 * 24 * 3600 * 1000;
  var stamp, brief, relative;
  try {
    stamp = new Intl.DateTimeFormat(LANG, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    // data-form="short": a table column, where the weekday and "in 3 hours" would repeat.
    brief = new Intl.DateTimeFormat(LANG, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    relative = new Intl.RelativeTimeFormat(LANG, { numeric: "auto" });
  } catch (e) {
    return; // no Intl: the UTC text stays
  }

  function distance(ms) {
    var minutes = Math.round(ms / 60000);
    if (minutes === 0) return "";
    if (Math.abs(minutes) < 60) return relative.format(minutes, "minute");
    var hours = Math.round(ms / 3600000);
    if (Math.abs(hours) < 48) return relative.format(hours, "hour");
    return relative.format(Math.round(ms / 86400000), "day");
  }

  var TIMES = "time.local-time[datetime]:not([data-local])";

  function rewrite(el) {
    var when = new Date(el.getAttribute("datetime"));
    if (isNaN(when.getTime())) return;
    el.setAttribute("data-local", "");
    if (el.getAttribute("data-form") === "short") {
      el.textContent = brief.format(when);
      return;
    }
    var ms = when.getTime() - Date.now();
    var away = Math.abs(ms) < WEEK_MS ? distance(ms) : "";
    el.textContent = stamp.format(when).replace(/ (?=[AP]M\b)/, "\u00a0") + (away ? " (" + away.replace(/ /g, "\u00a0") + ")" : "");
  }

  // The times inside `root` (the whole page by default), and `root` itself if it is one.
  function localise(root) {
    var scope = root && root.querySelectorAll ? root : document;
    if (scope.matches && scope.matches(TIMES)) rewrite(scope);
    scope.querySelectorAll(TIMES).forEach(rewrite);
  }

  localise();
  // The person's own date, for a statement that names a day ("I have read all 6 pages against
  // the PDF"): set as the form is sent, so a page left open overnight sends the right one.
  document.addEventListener("submit", function (event) {
    var field = event.target.querySelector && event.target.querySelector("[data-today]");
    if (!field) return;
    var now = new Date();
    var two = function (n) { return (n < 10 ? "0" : "") + n; };
    field.value = now.getFullYear() + "-" + two(now.getMonth() + 1) + "-" + two(now.getDate());
  }, true);
  // Whatever htmx swaps in (the documents list refreshes every 5 seconds) is rewritten the
  // moment it is inserted, before the browser paints it, so a refreshed list never shows
  // UTC where the first render showed the reader's time zone. Only the inserted nodes are
  // looked at, not the whole page again; the text this file writes is a text node and is
  // skipped, so it does not start the observer again.
  if (window.MutationObserver) {
    new MutationObserver(function (records) {
      records.forEach(function (record) {
        record.addedNodes.forEach(function (node) {
          if (node.nodeType === 1) localise(node);
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }
  document.addEventListener("htmx:load", function (event) { localise(event.target); });
})();

/* Upload form (app.html, UX review MF21). Says at once when a chosen file is not a PDF,
 * is empty or is larger than the limit, instead of after sending all of it (35 s at
 * 5 Mbit/s for a refusal the browser can make instantly). The form takes several files
 * (T3-4): too many, or more than the request may carry together, is said the same way; one
 * wrong file among good ones is named, and the others are sent.
 * While good files are sent, says so ("Uploading notes.pdf. Keep this tab open."); the one
 * submit rule below keeps a second click from sending them twice. The server checks
 * everything again; without this file the form works the same, only slower to say no.
 */
(function () {
  "use strict";

  var input = document.getElementById("pdf");
  if (!input || !input.hasAttribute("data-max-bytes") || !input.form) return;
  var form = input.form;
  var box = document.getElementById("pdf-check");
  var status = document.getElementById("upload-status");
  var field = input.closest(".field");
  var maxBytes = Number(input.getAttribute("data-max-bytes"));
  var limitBytes = Number(input.getAttribute("data-limit-bytes") || maxBytes);
  var limitMb = input.getAttribute("data-limit-mb") || input.getAttribute("data-max-mb");
  var maxFiles = Number(input.getAttribute("data-max-files") || 1);
  var describedBy = input.getAttribute("aria-describedby") || "";
  var serverError = input.getAttribute("aria-invalid") === "true";
  if (!box || !status || !field) return;

  // A file between the two sizes is allowed: the server keeps it so its pages can be chosen.
  // "docx pptx": the Word and PowerPoint kinds this server converts (data-office, T3-30).
  var office = (input.getAttribute("data-office") || "").split(" ").filter(Boolean);
  // A LaTeX file or a zip of a project (data-latex, FEATURE_LATEX_SOURCE): the server checks it.
  var latex = input.hasAttribute("data-latex");
  // What to do with each refused kind of file, by its extension (one table, ux-instructor row 20).
  var steps = {};
  try {
    steps = JSON.parse(input.getAttribute("data-next-steps") || "{}");
  } catch (error) {
    steps = {};
  }

  function problem(file) {
    var pdf = /\.pdf$/i.test(file.name) || file.type === "application/pdf" ||
      (latex && /\.(tex|zip)$/i.test(file.name));
    var word = office.some(function (kind) {
      return new RegExp("\\." + kind + "$", "i").test(file.name);
    });
    if (!pdf && !word) {
      // The same words as the server's refusal (`data-accepted-*`, and the next step for the
      // file's kind from `data-next-steps`: web/office_convert.py `AcceptedTypes.step_for`).
      var extension = (/\.([^./]+)$/.exec(file.name.toLowerCase()) || ["", ""])[1];
      var step = Object.prototype.hasOwnProperty.call(steps, extension)
        ? steps[extension]
        : input.getAttribute("data-accepted-note");
      return file.name + " is not " + input.getAttribute("data-accepted-what") + "." +
        (step ? " " + step : "");
    }
    if (file.size === 0) {
      return file.name + " is empty. Choose a file that has content.";
    }
    if (file.size > limitBytes) {
      return (
        file.name + " is larger than " + limitMb + " MB. Split it into smaller files and " +
        "upload each one."
      );
    }
    return "";
  }

  // `stop`: nothing chosen can be sent, and why. `note`: the files the server will refuse, by
  // name, while the others (`usable`) are sent: its answer names them again with the reason.
  function check(files) {
    var found = { stop: "", note: "", usable: [] };
    if (!files || !files.length) return found;
    if (files.length > maxFiles) {
      found.stop =
        "You chose " + files.length + " files. Upload " + maxFiles +
        (maxFiles === 1 ? " file" : " or fewer") + " at a time.";
      return found;
    }
    var total = 0;
    var tooLarge = "";
    var wrong = [];
    Array.prototype.forEach.call(files, function (file) {
      var message = problem(file);
      total += file.size;
      if (message) wrong.push(message);
      else found.usable.push(file);
      if (file.size > limitBytes) tooLarge = message;
    });
    if (!found.usable.length) {
      found.stop = wrong.join(" ");
    } else if (total > limitBytes) {
      found.stop = tooLarge ||
        "These files add up to more than " + limitMb + " MB. Upload fewer of them at a time.";
    } else if (wrong.length) {
      found.note = wrong.join(" ") + " " +
        (found.usable.length === 1
          ? "The other file will be uploaded."
          : "The other " + found.usable.length + " files will be uploaded.");
    }
    return found;
  }

  // The same markup as the server's field error (app.html), in a live region.
  function show(message, note) {
    box.textContent = "";
    if (note) {
      var said = document.createElement("p");
      said.className = "hint";
      said.textContent = note;
      box.appendChild(said);
    }
    if (!message) {
      input.setAttribute("aria-describedby", describedBy);
      if (!serverError) {
        field.classList.remove("field-error");
        input.removeAttribute("aria-invalid");
      }
      return;
    }
    var line = document.createElement("p");
    line.className = "error-message";
    line.id = "pdf-check-error";
    var prefix = document.createElement("span");
    prefix.className = "visually-hidden";
    prefix.textContent = "Error: ";
    line.appendChild(prefix);
    line.appendChild(document.createTextNode(message));
    box.appendChild(line);
    field.classList.add("field-error");
    input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", (describedBy + " pdf-check-error").trim());
  }

  // The server's refusal of the last try is about the file that was chosen then.
  function forgetRefusal() {
    var refused = document.getElementById("pdf-refused");
    if (!refused) return;
    refused.remove();
    serverError = false;
    describedBy = describedBy.replace("pdf-error", "").trim();
  }

  // What will be sent, beside the button.
  function chosen(files) {
    if (!files.length) return "";
    if (files.length > 3) return files.length + " files chosen";
    return Array.prototype.map.call(files, function (file) { return file.name; }).join(", ");
  }

  input.addEventListener("change", function () {
    var found = check(input.files);
    if (input.files.length) forgetRefusal();
    show(found.stop, found.note);
    status.textContent = found.stop ? "" : chosen(found.usable);
  });

  form.addEventListener("submit", function (event) {
    var files = input.files;
    var found = check(files);
    if (found.stop) {
      event.preventDefault();
      show(found.stop);
      input.focus();
      return;
    }
    if (!files || !files.length) return; // the server answers "Choose ... to upload."
    if (form.hasAttribute("data-submitting")) return; // already sending: the rule below
    // Said here, with the file's name; the one submit rule below then says nothing more.
    status.textContent =
      found.usable.length === 1
        ? "Uploading " + found.usable[0].name + ". Keep this tab open."
        : "Uploading " + found.usable.length + " files. Keep this tab open.";
  });

  // Back to this page from the next one (the browser's page cache): ready again.
  window.addEventListener("pageshow", function () {
    var found = check(input.files);
    status.textContent = found.stop ? "" : chosen(found.usable);
  });
})();

/* Upload form: the "Exam or quiz" hint. When the box is not ticked and a chosen file's name
 * holds an exam word, a line under the box says so (the polite region #exam-hint, filled the
 * way #pdf-check is). The words and the sentence come from the box's data attributes (written
 * once, web/exam.py); a name is read as web.exam.word_in reads it: a camel-case join, digits and
 * punctuation break words. It never ticks the box and never moves focus. Without this file the
 * form is as it was, and the job page says the same after the conversion.
 */
(function () {
  "use strict";

  var input = document.getElementById("pdf");
  var box = document.getElementById("exam");
  var region = document.getElementById("exam-hint");
  if (!input || !box || !region || !box.hasAttribute("data-name-words")) return;
  var words = box.getAttribute("data-name-words").split(" ").filter(Boolean);
  var sentence = box.getAttribute("data-hint") || "";

  function wordIn(name) {
    var spaced = name.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[^A-Za-z]+/g, " ").toLowerCase();
    var found = spaced.split(" ").filter(function (part) { return words.indexOf(part) >= 0; });
    return found.length ? found[0] : "";
  }

  function update() {
    // Every chosen file whose name reads as an exam is named: in a batch, the person must
    // know which one it is.
    var found = "";
    var names = [];
    if (!box.checked && input.files) {
      for (var i = 0; i < input.files.length; i++) {
        var word = wordIn(input.files[i].name);
        if (!word) continue;
        found = found || word;
        names.push(input.files[i].name);
      }
    }
    var line = region.querySelector("p");
    if (!found) {
      if (line) region.textContent = "";
      return;
    }
    var text = sentence.replace("{name}", names.join(", ")).replace("{word}", found);
    if (line && line.textContent === text) return;
    region.textContent = "";
    line = document.createElement("p");
    line.className = "hint";
    line.textContent = text;
    region.appendChild(line);
  }

  input.addEventListener("change", update);
  box.addEventListener("change", update);
  // Back to this page from the browser's page cache: the chosen files may still be there.
  window.addEventListener("pageshow", update);
})();

/* The one submit rule, in the browser (SW43; the server's half is web/forms.py). A form
 * drawn by the form(key) macro (components/forms.html, data-submit-once) is sent once:
 * the pressed button says what is happening ("Saving…", its data-busy-label or the
 * form's), is marked aria-busy and aria-disabled (not disabled: a disabled button leaves
 * the focus order and its name and value would not be sent), a polite live region says
 * the same words, and a second click or Enter sends nothing. Ready again when the page
 * comes back from the browser's page cache, and at the end of an htmx request the form
 * itself made. Another submit handler that stops the send (the upload's file checks)
 * runs first and wins. Without this file a second click is still answered once, by the
 * server: the form's request token.
 */
(function () {
  "use strict";

  var region = null;

  // One polite live region for the page, made when first needed.
  function say(words) {
    if (!region) {
      region = document.createElement("p");
      region.className = "visually-hidden";
      region.setAttribute("aria-live", "polite");
      document.body.appendChild(region);
    }
    region.textContent = "";
    // A moment later, so the same words twice in a row are still announced.
    window.setTimeout(function () { region.textContent = words; }, 50);
  }

  function pressedButton(form, event) {
    var button = event.submitter;
    if (button && button.form === form && button.tagName === "BUTTON") return button;
    return form.querySelector('button[type="submit"], button:not([type])');
  }

  function busy(form, button) {
    form.setAttribute("data-submitting", "");
    if (!button) return "";
    var words =
      button.getAttribute("data-busy-label") || form.getAttribute("data-busy-label") || "";
    button.setAttribute("aria-disabled", "true");
    button.setAttribute("aria-busy", "true");
    button.setAttribute("data-submit-pressed", "");
    // Only a button whose label is plain text takes the busy words in its place.
    if (words && !button.children.length) {
      button.setAttribute("data-label", button.textContent);
      button.textContent = words;
    }
    return words;
  }

  function ready(form) {
    form.removeAttribute("data-submitting");
    var button = form.querySelector("[data-submit-pressed]");
    if (!button) return;
    button.removeAttribute("aria-disabled");
    button.removeAttribute("aria-busy");
    button.removeAttribute("data-submit-pressed");
    if (button.hasAttribute("data-label")) {
      button.textContent = button.getAttribute("data-label");
      button.removeAttribute("data-label");
    }
  }

  // Bubbling to the document: the form's own submit handlers have run by now.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-submit-once")) return;
    if (form.hasAttribute("data-submitting")) {
      event.preventDefault(); // already on its way: the first click's answer will come
      return;
    }
    if (event.defaultPrevented) return; // another handler stopped it (a file check)
    var words = busy(form, pressedButton(form, event));
    var own = form.querySelector('[role="status"]');
    if (words && !(own && own.textContent)) say(words);
  });

  window.addEventListener("pageshow", function () {
    var forms = document.querySelectorAll("form[data-submitting]");
    for (var i = 0; i < forms.length; i++) ready(forms[i]);
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    var form = event.detail && event.detail.elt;
    if (form instanceof HTMLFormElement && form.hasAttribute("data-submit-once")) ready(form);
  });

  // The upload in pieces, below, gave up: its button can be pressed again.
  document.addEventListener("submit-ended", function (event) { ready(event.target); });

  // A list that refreshes by itself (web/poll.py) leaves a form that is on its way alone: the
  // answer would put a fresh, unpressed button where the busy one is. Nothing is lost: the
  // list still holds the version it had, so the next poll brings the same news.
  document.addEventListener("htmx:beforeSwap", function (event) {
    var detail = event.detail || {};
    var trigger = detail.elt && detail.elt.getAttribute ? detail.elt.getAttribute("hx-trigger") : "";
    var target = detail.target;
    if (!trigger || trigger.indexOf("every") !== 0 || !target || !target.querySelector) return;
    if (target.querySelector("form[data-submitting]")) detail.shouldSwap = false;
  });
})();

/* A large upload is sent in pieces (web/pieces.py), so that a slow or breaking line can bring
 * it: the host ends a request that takes over five minutes, and the browser shows its own error
 * page for it. Each piece is a request of its own, sent again until it is there, two at a time so
 * the line is never idle; then the form goes as it always does, without the files. It says how
 * much has arrived at each tenth, and not within SAY_MS: a screen reader reads every change.
 * A small upload, a server that has no room for pieces and an answer this does not expect all
 * lead to the plain form with its files. Nothing is kept in the browser.
 */
(function () {
  "use strict";

  var LARGE = 4e6; // at 0.4 Mbit/s, over a minute
  var AT_ONCE = 2;
  // A line that is lost without a word. Two pieces at once on the slowest line that brings LARGE
  // in the host's five minutes need 79 s.
  var PIECE_WAIT_MS = 120000;
  var SAY_MS = 10000;
  var GIVE_UP_MS = 600000; // the server drops the pieces then (pieces.KEEP_S)

  var input = document.getElementById("pdf");
  var status = document.getElementById("upload-status");
  if (!input || !input.form || !status || !window.fetch || !window.AbortController ||
      !window.Blob.prototype.arrayBuffer) return;
  var form = input.form;

  function post(url, body, headers) {
    var stop = new AbortController();
    var timer = window.setTimeout(function () { stop.abort(); }, PIECE_WAIT_MS);
    var over = function () { window.clearTimeout(timer); };
    var answer = window.fetch(url, {
      method: "POST", body: body, headers: headers, redirect: "manual", signal: stop.signal
    });
    answer.then(over, over);
    return answer;
  }

  // The form itself, with its files or (`sent`) without them.
  function send(sent) {
    var field = document.createElement("input");
    field.type = "hidden";
    field.name = "sent";
    field.value = sent;
    if (sent) form.appendChild(field);
    input.disabled = Boolean(sent);
    form.submit(); // reads the fields now; they are put back for a return to this page
    input.disabled = false;
    if (sent) field.remove();
  }

  function tell(words) {
    if (status.textContent !== words) status.textContent = words;
  }

  function mb(bytes) {
    return Math.max(1, Math.round(bytes / 1048576));
  }

  function start(files, total, began) {
    var csrf = form.elements.csrf_token.value;
    var what = files.length === 1 ? files[0].name : files.length + " files";
    var fields = new FormData();
    fields.append("csrf_token", csrf);
    if (began > 1) fields.append("again", "1");
    fields.append("files", JSON.stringify(files.map(function (file) {
      return [file.name, file.size];
    })));

    post("/jobs/pieces", fields).then(function (answer) {
      return answer.ok ? answer.json() : null;
    }).then(function (given) {
      if (given) pieces(given.sent, given.piece);
      else send("");
    }, function () { send(""); });

    function pieces(sent, size) {
      var left = [];
      files.forEach(function (file, number) {
        for (var at = 0; at < file.size; at += size) left.push({ file: number, at: at });
      });
      var here = 0;
      var tenth = -1;
      var ended = false;
      var tries = 0; // failures since a piece last arrived
      var since = Date.now();
      var last = since;
      var told = since;

      function end(next) {
        if (ended) return;
        ended = true;
        next();
      }

      function say() {
        // Before four pieces the time left is a guess.
        if (!tries && (here < 4 * size || tenth === Math.floor(here / total * 10) ||
            Date.now() - told < SAY_MS)) return;
        tenth = Math.floor(here / total * 10);
        told = Date.now();
        var minutes = Math.ceil((Date.now() - since) / here * (total - here) / 60000);
        tell("Uploading " + what + ": " + mb(here) + " of " + mb(total) + " MB" +
          (minutes > 1 ? ", about " + minutes + " minutes left" : "") + ". Keep this tab open.");
      }

      function stop(words) {
        end(function () {
          tell("The upload of " + what + " stopped because " + words);
          form.dispatchEvent(new Event("submit-ended", { bubbles: true }));
        });
      }

      function again(piece) {
        left.unshift(piece);
        if (Date.now() - last > GIVE_UP_MS) {
          stop("the connection was lost. Your files and choices are still here. " +
            "Press the button to start again.");
          return;
        }
        tries += 1;
        tell("The connection was lost. " + mb(here) + " of " + mb(total) + " MB of " + what +
          " have arrived. Trying again. Keep this tab open.");
        window.setTimeout(next, Math.min(15000, 500 * Math.pow(2, tries)));
      }

      function next() {
        if (ended) return;
        var piece = left.shift();
        if (!piece) {
          if (here >= total) end(function () { send(sent); });
          return;
        }
        // Read first: a file that is gone would look like a line that is lost.
        files[piece.file].slice(piece.at, piece.at + size).arrayBuffer().then(function (bytes) {
          if (!ended) put(piece, bytes);
        }, function () {
          stop(files[piece.file].name + " could not be read any more. " +
            "Choose your files again and press the button.");
        });
      }

      function put(piece, bytes) {
        post("/jobs/pieces/" + sent + "?file=" + piece.file + "&at=" + piece.at, bytes, {
          "X-CSRF-Token": csrf
        }).then(function (answer) {
          if (ended) return;
          if (answer.ok) {
            here += bytes.byteLength;
            last = Date.now();
            say();
            tries = 0;
            next();
          } else if (answer.status >= 500) {
            again(piece);
          } else if (answer.status === 404 && began < 3) { // the server was started again
            end(function () { start(files, total, began + 1); });
          } else {
            end(function () { send(""); });
          }
        }, function () { if (!ended) again(piece); });
      }

      for (var line = 0; line < AT_ONCE; line++) next();
    }
  }

  // After the one submit rule above: the button is busy and a second press is stopped.
  document.addEventListener("submit", function (event) {
    if (event.target !== form || event.defaultPrevented) return;
    var files = Array.prototype.slice.call(input.files);
    var total = files.reduce(function (sum, file) { return sum + file.size; }, 0);
    if (total <= LARGE) return;
    event.preventDefault();
    start(files, total, 1);
  });
})();

/* The upload form's options (_upload_form.html): a <details> whose summary line says what is
 * set ("No course · Deleted after 24 hours"). The server writes that line for the
 * first view; this rewrites it as the boxes inside change, so the closed fold never states a
 * choice that is no longer the one made. Without this file the line stays as the page was
 * sent, and the form still submits what is ticked.
 */
(function () {
  "use strict";

  function describe(group) {
    var parts = [];
    group.querySelectorAll("select[data-none]").forEach(function (box) {
      parts.push(box.value ? box.options[box.selectedIndex].text : box.getAttribute("data-none"));
    });
    group.querySelectorAll("[data-text-default]").forEach(function (box) {
      var share = box.querySelector("#share");
      var keep = box.querySelector("#keep");
      var key = share && share.checked ? "share" : keep && keep.checked ? "keep" : "default";
      parts.push(box.getAttribute("data-text-" + key));
    });
    return parts.join(" · ");
  }

  document.querySelectorAll("details[data-summary]").forEach(function (group) {
    var state = group.querySelector("[data-group-state]");
    if (!state) return;
    function update() {
      var text = describe(group);
      if (text && state.textContent.replace(/\s+/g, " ").trim() !== text) state.textContent = text;
    }
    group.addEventListener("change", update);
    window.addEventListener("pageshow", update); // the browser may restore ticked boxes
    update();
  });
})();

/* How long a document or batch has been waiting or converting (_wait_note.html). The page
 * says the time as it was when it was sent; this keeps it current every half minute and, once
 * the wait passes what is usual for it, shows the "taking longer than usual" note. The words
 * are the server's (job_page.elapsed_words). Nothing here estimates when it will finish.
 */
(function () {
  "use strict";

  if (!document.querySelector("[data-wait-since]")) return;

  function words(seconds) {
    var minutes = Math.floor(Math.max(seconds, 0) / 60);
    if (minutes < 1) return "less than a minute";
    function plural(n, one) { return n + " " + one + (n === 1 ? "" : "s"); }
    if (minutes < 60) return plural(minutes, "minute");
    var hours = Math.floor(minutes / 60);
    var rest = minutes % 60;
    return plural(hours, "hour") + (rest ? " " + plural(rest, "minute") : "");
  }

  function update() {
    // Looked up each time: htmx swaps the batch page's rows, and the job page's status box
    // says "finished" without reloading the page (then there is nothing left to count).
    var finished = !!document.querySelector("#job-status[data-finished]");
    document.querySelectorAll("[data-wait-since]").forEach(function (note) {
      note.hidden = finished;
      var since = Date.parse(note.getAttribute("data-wait-since"));
      if (finished || isNaN(since)) return;
      var seconds = (Date.now() - since) / 1000;
      var text = note.querySelector("[data-wait-text]");
      if (text) {
        text.textContent =
          note.getAttribute("data-wait-lead") + " " + words(seconds) +
          (note.getAttribute("data-wait-tail") || "") + ".";
      }
      var slow = note.querySelector("[data-wait-slow]");
      if (slow && seconds > Number(note.getAttribute("data-wait-slow-after"))) slow.hidden = false;
    });
  }

  window.setInterval(update, 30000);
  document.addEventListener("htmx:afterSwap", update);
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) update();
  });
})();

/* The requests a page makes by itself (web/poll.py), all of them:
 *
 * - A tab nobody is looking at does not poll. htmx's "every" trigger keeps asking in a
 *   background tab, and its trigger filter is an expression (`allowEval` is off here), so the
 *   request is cancelled instead. The timer keeps running: the first tick after the tab is
 *   shown asks again, within one interval, and nothing is lost meanwhile (the answer is the
 *   current state, not a queue of changes). The one exception is the job page's status while
 *   the person has asked to be told ("When a job finishes" below): it asks now and then.
 * - A poll is given up after a time. A connection can die without a word (a router that forgot
 *   it, Wi-Fi that went), and htmx sends no second request while the first is open: the page
 *   then waited a quarter of an hour. The browser drops a request that is given up, so its
 *   answer can no longer arrive. A server that is only slow is given twice the time at each try,
 *   and keeps it while its answers are slow, so they do arrive. Other requests have no limit.
 * - A poll that fails is said: the server could not be reached, or answered an error. htmx drops
 *   it silently, so a person on bad Wi-Fi believed the page was still looking. The page says so
 *   once, in its live region (_poll_failed.html, words from the server), and the notice goes when
 *   a poll succeeds. A poll given up may only be slow, so silence is said when it lasts: once
 *   one of `SILENT_MS` is given up. A session that ended is not a failure here: its answer sends
 *   the page to sign in (web/return_to.py) before htmx calls it an error.
 */
(function () {
  "use strict";

  var LIMIT_MS = 10000;
  var MOST_MS = 60000; // longer than a request waits for one of the server's database connections
  var SILENT_MS = 40000; // the limit of the third poll in a row: given up after less, a poll may be slow
  var AWAY_MS = 15000; // between two polls of a hidden tab

  var limits = {}; // the next poll's limit, by the id of the element that polls
  var asked = 0; // when the job's status was last asked for
  var away = false; // and whether the tab was hidden then

  // The element whose poll the event is about, or null. Its request names it also after the
  // answer has replaced it, when htmx gives the event to the element around it.
  function polling(event) {
    var detail = event.detail || {};
    var elt = (detail.requestConfig || detail).elt;
    var trigger = elt && elt.getAttribute ? elt.getAttribute("hx-trigger") : "";
    return trigger && trigger.indexOf("every") === 0 ? elt : null;
  }

  function noticeIsOn() {
    return !!document.querySelector("#notify-box[data-notice-on]") && window.Notification.permission === "granted";
  }

  function say(failed) {
    var box = document.querySelector("[data-poll-failed]");
    var line = box && box.querySelector("p");
    if (!line || box.hidden === !failed) return;
    if (failed) {
      box.hidden = false; // shown first, then written: a live region reads what is added
      line.textContent = box.getAttribute("data-poll-failed");
    } else {
      line.textContent = "";
      box.hidden = true;
    }
  }

  document.addEventListener("htmx:configRequest", function (event) {
    var elt = polling(event);
    if (elt) event.detail.timeout = limits[elt.id] || LIMIT_MS;
  });

  document.addEventListener("htmx:beforeRequest", function (event) {
    var elt = polling(event);
    if (!elt) return;
    var status = elt.id === "job-status";
    if (document.hidden && !(status && noticeIsOn() && Date.now() - asked >= AWAY_MS)) {
      event.preventDefault();
      return;
    }
    event.detail.requestConfig.sentAt = Date.now();
    if (status) {
      asked = Date.now();
      away = document.hidden;
    }
  });

  ["htmx:sendError", "htmx:timeout", "htmx:responseError"].forEach(function (name) {
    document.addEventListener(name, function (event) {
      var elt = polling(event);
      if (!elt) return;
      var limit = event.detail.xhr.timeout;
      if (name === "htmx:timeout") limits[elt.id] = Math.min(MOST_MS, 2 * limit);
      if (name !== "htmx:timeout" || limit >= SILENT_MS) say(true);
    });
  });

  document.addEventListener("htmx:afterRequest", function (event) {
    var elt = polling(event);
    if (!elt) return;
    if (event.detail.xhr.status) { // an answer came, whatever it says
      var took = Date.now() - event.detail.requestConfig.sentAt;
      limits[elt.id] = Math.min(MOST_MS, Math.max(LIMIT_MS, 2 * took));
    }
    if (event.detail.successful) say(false);
  });

  // Back on a tab that asked while it was hidden: ask anew, not after a long limit has run out,
  // and say again what was said to nobody.
  document.addEventListener("visibilitychange", function () {
    if (document.hidden || !away || !noticeIsOn()) return;
    away = false;
    limits = {};
    say(false);
    window.htmx.trigger("#job-status", "htmx:abort");
  });
})();

/* After a download (_after_download.html, web/feedback.py): the two optional questions
 * are in the page but hidden until the download link is used. Without JavaScript they
 * show on the next visit, and a link leads to them.
 */
(function () {
  "use strict";

  var questions = document.querySelector("[data-after-download]");
  if (!questions) return;
  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element)) return;
    // The HTML file and the other file types (Common Cartridge, Word, EPUB).
    if (event.target.closest('a[href$="/download"], a[href$="/download/cartridge"], a[href$="/download.docx"], a[href$="/download.epub"]')) questions.hidden = false;
  });
  // The Canvas download is a form (a course number can go with it).
  document.addEventListener("submit", function (event) {
    if (event.target instanceof Element && event.target.closest("form.canvas-download")) {
      questions.hidden = false;
    }
  });
})();

/* Review screen (review_split.html).
 * Everything there works without this; it only:
 *
 * - scrolls the page image, inside its own region, so the selected item's mark is in the
 *   part of the region that is inside the window (the window itself is never moved on load:
 *   side by side, the page pane is sized to the space under the header, see sizePane);
 * - asks once more for an image that could not be made (a render refused for a moment),
 *   then says so when the page image still cannot be loaded;
 * - shows "Save changes" in place of "Looks right" once a field of the decision is changed,
 *   so an edit is less likely to be dropped out of habit (the server refuses to accept with
 *   a changed field in any case);
 * - offers keyboard shortcuts (N, P, A, E). They are on until the reviewer turns them off
 *   under any question, by "Keyboard shortcuts" in its last line (WCAG 2.1.4: single-key shortcuts
 *   must be possible to turn off; speech input can type letters by accident; the choice is
 *   remembered), and never act while focus is in a field.
 *   A key with nothing to act on says so in the status line (#decision-notice).
 */
(function () {
  "use strict";

  var STORE = "readablestem.review-shortcuts";

  // How far to scroll along one axis so a mark at `start` (from the region's visible
  // edge) of length `size` sits a third of the way in, or as far in as it fits.
  function offset(start, size, visible) {
    if (start >= 0 && start + size <= visible) return 0;
    // Larger than the space for it (a whole page kept as a picture): from its beginning.
    return start - Math.max(0, Math.min(visible / 3, visible - size));
  }

  // Side by side, the page pane is sticky under the window's top edge. Its height is the
  // window minus the space above it (the header, when the window is at the top) minus the
  // sticky offset, so its lower edge is in the window on load; css reads --page-top, which
  // is not set (and the pane is the window minus two offsets) without this script.
  function sizePane() {
    var split = document.querySelector(".split");
    if (!split) return;
    function measure() {
      var top = Math.max(0, Math.round(split.getBoundingClientRect().top + window.scrollY));
      document.documentElement.style.setProperty("--page-top", top + "px");
    }
    measure();
    window.addEventListener("resize", measure);
  }

  function bringMarkIntoView() {
    var region = document.querySelector(".page-scroll");
    var mark = region && region.querySelector(".box.is-current");
    if (!region || !mark) return;
    // Inside the region only, against the part of its box that is in the window: where the
    // window happens to be does not matter, and it is never moved. Stacked, the region
    // starts below the window (a phone, 320 px, 400% zoom): its whole box counts then, and
    // any window term would overshoot.
    var r = region.getBoundingClientRect();
    var m = mark.getBoundingClientRect();
    var box = r.top + region.clientTop;
    var from = 0;
    var to = region.clientHeight;
    var side = window.getComputedStyle(region.closest(".page-area")).position === "sticky";
    if (side) {
      from = Math.max(0, -box);
      to = Math.min(to, window.innerHeight - box);
    }
    if (to - from < 1) {
      from = 0;
      to = region.clientHeight;
    }
    var left = m.left - r.left - region.clientLeft;
    region.scrollTop += offset(m.top - box - from, m.height, to - from);
    region.scrollLeft += offset(left, m.width, region.clientWidth);
  }

  // A render can be refused for a moment (each person has two at a time, and the
  // instance two children): ask once more after a pause, then say it failed.
  var RETRY_MS = 1500;

  function retryOnce(image, gaveUp) {
    var tried = false;
    function failed() {
      if (tried) {
        gaveUp();
        return;
      }
      tried = true;
      window.setTimeout(function () {
        var src = image.getAttribute("src");
        image.removeAttribute("src");
        image.setAttribute("src", src);
      }, RETRY_MS);
    }
    image.addEventListener("error", failed);
    if (image.complete && image.naturalWidth === 0 && image.getAttribute("src")) failed();
  }

  // A picture of one item that did not load: said above it, with the way to the page's picture.
  function pictureFailed(image) {
    image.classList.add("image-failed");
    var pair = image.closest(".pair, .figure-view");
    var says = document.createElement("p");
    var link = document.createElement("a");
    link.href = "#page-view";
    link.textContent = "Compare with the whole page";
    says.className = "hint";
    if (document.getElementById("page-view")) says.append("This picture did not load. ", link, " or reload to try again.");
    else says.append("This picture did not load. Reload the page to try again.");
    // "Enlarge" goes with the picture it would show, wherever it stands.
    document.querySelectorAll("a[data-enlarge]").forEach(function (link) {
      if (link.getAttribute("href") === image.getAttribute("src")) link.remove();
    });
    ((pair && pair.querySelector(".pair-head")) || image.closest(".crop-box") || image).after(says);
  }

  function watchImages() {
    var note = document.querySelector(".page-failed");
    document.querySelectorAll(".page-image, .region-image, .cmp-image, .crop-image").forEach(function (image) {
      var isPage = image.classList.contains("page-image");
      retryOnce(image, function () {
        if (isPage && note) note.hidden = false;
        else pictureFailed(image);
      });
    });
  }

  // Whether a field still has what the server drew in it.
  function changed(field) {
    if (field.type === "checkbox") return field.checked !== field.defaultChecked;
    if (field.tagName === "SELECT") {
      var set = Array.prototype.filter.call(field.options, function (o) { return o.defaultSelected; })[0] || field.options[0];
      return !!set && field.value !== set.value;
    }
    return field.value !== field.defaultValue;
  }

  // The bar with the answer follows the form it answers for (`data-decide-form` names it):
  // "Looks right" while nothing is changed, "Save changes" once something is, and back again
  // when the change is taken back. A form the server drew with a refused edit stays edited.
  function watchEdits() {
    document.querySelectorAll(".decide-form").forEach(function (form) {
      var bars = form.id ? document.querySelectorAll('[data-decide-form="' + form.id + '"]') : [];
      var drawnEdited = form.classList.contains("is-edited");
      bars.forEach(function (bar) { bar.classList.add("follows"); });
      form.classList.toggle("has-bar", bars.length > 0);
      // A card with nothing read: its save button waits for something typed (data-needs-edit).
      var needs = form.querySelectorAll("[data-needs-edit]");
      function follow() {
        var fields = Array.prototype.slice.call(form.querySelectorAll("[data-edit-field]"));
        var typed = fields.some(function (field) { return field.tagName === "TEXTAREA" && field.value.trim() !== ""; });
        var edited = drawnEdited || fields.some(changed);
        needs.forEach(function (button) { button.disabled = !typed; });
        form.classList.toggle("is-edited", edited);
        bars.forEach(function (bar) { bar.classList.toggle("is-edited", edited); });
      }
      form.addEventListener("input", follow);
      form.addEventListener("change", follow);
      follow();
      // A bar that gives way to its form's fold while that is open (it has its own save button).
      var fold = form.querySelector(".edit-box");
      bars.forEach(function (bar) {
        if (!fold || !bar.hasAttribute("data-yields")) return;
        var yields = function () { bar.classList.toggle("is-open", fold.open); };
        fold.addEventListener("toggle", yields);
        yields();
      });
    });
    // The folds the bar opens itself: drawn only while open.
    document.querySelectorAll("a[data-opens-fold]").forEach(function (link) {
      var fold = foldOf(link.getAttribute("href"));
      if (!fold) return;
      fold.classList.add("from-bar");
      // Its own button goes while it is open: it would say again what is already done.
      var follow = function () { link.hidden = fold.open; };
      fold.addEventListener("toggle", follow);
      follow();
    });
  }

  // The fold a link's address points to or into.
  function foldOf(hash) {
    var target = hash && hash.length > 1 ? document.getElementById(hash.slice(1)) : null;
    return target ? target.closest("details") : null;
  }

  // A link into a closed fold opens every fold around its target (not every browser does).
  function openAround() {
    for (var fold = foldOf(window.location.hash); fold; fold = fold.parentElement.closest("details")) {
      if (fold.open) continue;
      fold.open = true;
      document.getElementById(window.location.hash.slice(1)).scrollIntoView();
    }
  }
  window.addEventListener("hashchange", openAround);
  openAround();

  // Opens it and puts the cursor in its field (the one named, or its first).
  function openFold(hash) {
    var fold = foldOf(hash);
    if (!fold) return false;
    fold.open = true;
    var target = document.getElementById(hash.slice(1));
    var field = target === fold ? fold.querySelector("[data-edit-field], [data-edit-start], button, input:not([type=hidden])") : target;
    if (field) field.focus();
    return true;
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    var link = event.target instanceof Element
      ? event.target.closest('a[data-opens-fold], a[href^="#table-correct-"]') : null;
    if (link && openFold(link.getAttribute("href"))) event.preventDefault();
  });

  function typing(target) {
    if (!(target instanceof Element)) return false;
    return Boolean(
      target.isContentEditable ||
        target.closest(
          "input, textarea, select, [contenteditable=''], [contenteditable='true'], " +
            "[contenteditable='plaintext-only'], [role='textbox'], [role='combobox'], [role='searchbox']"
        )
    );
  }

  // The status line is the one the saved notice uses (#decision-notice, role="status"): the
  // page always has it, empty when nothing was saved, so what is put in it is announced.
  // What a key says goes in a span of its own, after the saved notice's own words.
  function say(text) {
    var live = document.getElementById("decision-notice");
    if (!live) return;
    var note = live.querySelector("[data-key-note]");
    if (!note) {
      note = document.createElement("span");
      note.setAttribute("data-key-note", "");
      live.appendChild(note);
    }
    var gap = note.previousSibling ? " " : "";
    note.textContent = "";
    // Emptied first, so the same words said twice are announced twice.
    window.setTimeout(function () { note.textContent = gap + text; }, 60);
  }

  // After n or p the new decision is a new page: focus goes to its heading, as it does
  // after a decision is saved (the server marks that heading autofocus).
  var FOCUS = "readablestem.focus-decision";

  function focusHeadingAfterKey() {
    var asked = false;
    try {
      asked = window.sessionStorage.getItem(FOCUS) === "1";
      window.sessionStorage.removeItem(FOCUS);
    } catch (e) {
      asked = false;
    }
    var heading = document.getElementById("decision-title");
    if (asked && heading) heading.focus();
  }

  // The answer the card puts first: the filled button in view, or the first one there is.
  function mainAnswer(panel) {
    var shown = Array.prototype.filter.call(
      panel.querySelectorAll('.answers button[type="submit"], .answers a.button, .ways-open button, [data-role="save"]'),
      function (button) { return !button.disabled && button.getClientRects().length > 0; }
    );
    return shown.filter(function (button) { return button.classList.contains("button"); })[0] || shown[0] || null;
  }

  // The question before or after this one: in the numbered steps, or in the question's last line.
  function neighbour(rel) {
    return document.querySelector('.steps a[rel="' + rel + '"], #decision .rest a[rel="' + rel + '"]');
  }

  // The choice, "on" or "off". Where the browser keeps nothing for the site it stays in the tab's
  // own name, which lasts from page to page until the tab is closed.
  function choice() {
    if (window.name.indexOf(STORE + "=") === 0) return window.name.slice(STORE.length + 1);
    try {
      return window.localStorage.getItem(STORE);
    } catch (e) {
      return null;
    }
  }

  function choose(value) {
    var kept = true;
    try {
      window.localStorage.setItem(STORE, value);
    } catch (e) {
      kept = false;
    }
    if (!kept) window.name = STORE + "=" + value;
    else if (window.name.indexOf(STORE + "=") === 0) window.name = "";
  }

  // On unless this reviewer turned them off: nothing stored is on. A device with only a touch
  // screen has no keys to press: they are off there unless turned on.
  function keysAreOn() {
    var chosen = choice();
    return chosen === "on" || (chosen !== "off" && !touchOnly());
  }

  function touchOnly() {
    return window.matchMedia("(any-hover: none) and (any-pointer: coarse)").matches;
  }

  // The way from a question to the switch: there wherever the keys act or were turned off.
  function shortcutsLink() {
    document.querySelectorAll("[data-shortcuts-link]").forEach(function (link) {
      link.hidden = touchOnly() && !keysAreOn();
    });
  }

  // The switch, with the list of keys (a fold under the question).
  function shortcutsSwitch() {
    var box = document.getElementById("shortcuts");
    var toggle = document.getElementById("shortcuts-on");
    if (!box || !toggle) return;
    box.hidden = false;
    toggle.checked = keysAreOn();
    toggle.addEventListener("change", function () { choose(toggle.checked ? "on" : "off"); });
    // It was hidden when the browser looked for the address's target.
    if (window.location.hash === "#shortcuts") {
      box.open = true;
      box.scrollIntoView();
      box.querySelector("summary").focus();
    }
  }

  function shortcuts() {
    document.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || event.repeat || !keysAreOn()) return;
      // A key that is part of an input method's composition, or a chord, is not a shortcut.
      if (event.isComposing || event.keyCode === 229) return;
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (typing(event.target)) return;
      // Behind a dialog (the enlarged image) the screen is not what the keys would act on.
      if (document.querySelector("dialog[open]")) return;
      var key = event.key.toLowerCase();
      if (key !== "n" && key !== "p" && key !== "a" && key !== "e") return;
      var panel = document.getElementById("decision");
      if (!panel) return;
      event.preventDefault();
      if (key === "n" || key === "p") {
        var link = neighbour(key === "n" ? "next" : "prev");
        if (!link) {
          say(key === "n" ? "There is no next question." : "There is no previous question.");
          return;
        }
        try {
          window.sessionStorage.setItem(FOCUS, "1");
        } catch (e) {
          /* the page then opens without moving focus */
        }
        link.click();
      } else if (key === "a") {
        // Focus only: one key never decides anything, on any card.
        var answer = mainAnswer(panel);
        if (!answer) {
          say("There is no answer to choose here.");
          return;
        }
        answer.focus();
        say("Focus is on “" + answer.firstChild.textContent.trim() + "”. Press Enter to choose it.");
      } else {
        // The words of a text are changed in the page tools: the card has a link to their
        // field. Else the first field, or where editing starts without being an edit itself
        // (a table's cell list: data-edit-start, which keeps no draft).
        var words = panel.querySelector('a[data-role="change-words"]');
        var field = (words && document.getElementById(words.hash.slice(1))) ||
          panel.querySelector("[data-edit-field], [data-edit-start]");
        if (words && (!field || (field.closest("#page-tools") && "#" + field.id !== words.hash))) {
          words.click();
          return;
        }
        if (!field) {
          say("There is nothing to change here.");
          return;
        }
        for (var fold = field.closest("details"); fold && panel.contains(fold); fold = fold.parentElement.closest("details")) {
          fold.open = true;
        }
        field.focus();
      }
    });
  }

  // On a phone the page starts with the site's and the review's own links: after a decision the
  // next one is brought to the top of the window, its notice first.
  function landOnDecision() {
    var area = document.getElementById("decision");
    var heading = document.getElementById("decision-title");
    if (!area || !heading || !heading.hasAttribute("autofocus") || window.location.hash) return;
    if (!window.matchMedia("(max-width: 40rem)").matches) return;
    area.scrollIntoView({ block: "start", behavior: "instant" });
  }

  if (!document.querySelector(".split")) return;
  landOnDecision();
  sizePane();
  bringMarkIntoView();
  focusHeadingAfterKey();
  watchImages();
  watchEdits();
  shortcuts();
  shortcutsSwitch();
  shortcutsLink();
  if (window.location.hash.indexOf("#table-correct-") === 0) openFold(window.location.hash);
})();

/* Drafts of typed text (UX review MF19): a decision's fields on the review screen, and the
 * document title, the problem report, a course's name and symbols, and a new course.
 *
 * A session can end while a reviewer is typing (signed out on another device, or after
 * seven days): the decision posted then is refused, and what was typed was lost. Now what
 * is typed into a decision's fields ([data-edit-field]) is kept in this tab's
 * sessionStorage, under the account's id and the form's address (ids only), and put back when
 * that form is shown again to the same account; signing in comes back to it
 * (web/return_to.py). A line under the field says so, and the field's description includes it. When the browser has no room left for a
 * draft, a status line under the form's first field says "This draft could not be saved on
 * this device." and the older draft is dropped, so nothing claims protection that is not
 * there.
 *
 * sessionStorage belongs to this browser tab: it is never sent to the server (the LaTeX check
 * while typing sends the field itself, not the draft) and is gone when the tab is closed.
 * A draft is also forgotten when the decision is saved (the notice after it names the item: data-saved; the last one saved is put aside until the next,
 * for Undo: data-undone; the notice after another form names its address: data-saved-also),
 * when the page is drawn with that text anyway (not by a save that was refused: that text is
 * still nowhere else), and when Sign out or "Delete my account" is chosen in this tab. Without JavaScript nothing is kept
 * (the browser's Back button usually still has the text).
 *
 * A form that replaces a saved text carries a mark of the text it was drawn with
 * (data-draft-was, `forms.mark_of`). The draft keeps that mark, so the server sees when a newer
 * text was saved meanwhile, and shows it before anything replaces it.
 *
 * The privacy page says so ("Cookies and browser storage"): change both together.
 */
(function () {
  "use strict";

  var PREFIX = "readablestem.draft:";
  var store = null;
  try {
    store = window.sessionStorage;
    store.getItem(PREFIX); // throws where storage is blocked
  } catch (e) {
    store = null;
  }
  if (!store) return;

  // Another account in this tab has its own drafts (a page without one is signed out).
  var ACCOUNT = document.body.getAttribute("data-account") || "";
  var MINE = PREFIX + ACCOUNT + ":";

  // A form's draft is kept under its action, plus its data-draft-key where two forms
  // have one action (a table's cell form and its headers form, a paragraph's words and its
  // split, the edges of a picture on each page), so neither restores, removes or overwrites
  // the other's.
  function key(form) {
    var own = form.getAttribute("data-draft-key");
    return MINE + form.getAttribute("action") + (own ? "#" + own : "");
  }

  // Every draft kept for one action (all of its forms). `saved`: what was typed for the write
  // just made is put aside until the next one, so that Undo can bring it back.
  var LAST = PREFIX + "last:" + ACCOUNT + ":";
  function each(base, act) {
    for (var i = store.length - 1; i >= 0; i--) {
      var name = store.key(i);
      if (name === base || (name && name.indexOf(base + "#") === 0)) act(name);
    }
  }
  function forget(action, saved) {
    each(MINE + action, function (name) {
      try {
        if (saved) store.setItem(LAST + name.slice(MINE.length), store.getItem(name));
      } catch (e) { /* storage is full: it is only forgotten */ }
      store.removeItem(name);
    });
  }
  function dropLast() {
    for (var i = store.length - 1; i >= 0; i--) {
      var name = store.key(i);
      if (name && name.indexOf(LAST) === 0) store.removeItem(name);
    }
  }
  function bringBack(action) {
    each(LAST + action, function (name) {
      try {
        store.setItem(MINE + name.slice(LAST.length), store.getItem(name));
      } catch (e) { /* storage is full: it is not brought back */ }
      store.removeItem(name);
    });
  }

  // For the page shown signed out: whose draft it is, is not known there.
  function kept(action) {
    for (var i = 0; i < store.length; i++) {
      var name = store.key(i) || "";
      if (name.indexOf(PREFIX) !== 0 || name.indexOf(PREFIX + "last:") === 0) continue;
      var address = name.slice(name.indexOf(":", PREFIX.length) + 1);
      if (address === action || address.indexOf(action + "#") === 0) return true;
    }
    return false;
  }

  function valueOf(field) {
    return field.type === "checkbox" ? (field.checked ? "on" : "") : field.value;
  }

  function defaultOf(field) {
    if (field.type === "checkbox") return field.defaultChecked ? "on" : "";
    if (field.tagName === "SELECT") {
      for (var i = 0; i < field.options.length; i++) {
        if (field.options[i].defaultSelected) return field.options[i].value;
      }
      return field.options.length ? field.options[0].value : "";
    }
    return field.defaultValue;
  }

  function fieldsOf(form) {
    return Array.prototype.slice.call(form.querySelectorAll("[data-edit-field][name]"));
  }

  function read(form) {
    try {
      var draft = JSON.parse(store.getItem(key(form)) || "null");
      return draft && typeof draft === "object" ? draft : null;
    } catch (e) {
      return null;
    }
  }

  // This page answers a save that was refused (an error, an out-of-date page, or edges that are
  // no box): the fields are drawn with what was typed, which was not saved, so it stays a draft.
  function refused() {
    return Boolean(
      document.querySelector('#error-summary-title, #stale-title, [id^="region-error-"]')
    );
  }

  function save(form) {
    var draft = {};
    var changed = false;
    var before = (refused() && read(form)) || {};
    fieldsOf(form).forEach(function (field) {
      var value = valueOf(field);
      if (value !== defaultOf(field) || Object.prototype.hasOwnProperty.call(before, field.name)) {
        draft[field.name] = value;
        changed = true;
      }
    });
    var was = form.querySelector("[data-draft-was]");
    if (was) draft.was = was.value;
    var failed = false;
    try {
      if (changed) store.setItem(key(form), JSON.stringify(draft));
      else store.removeItem(key(form));
    } catch (e) {
      // Storage is full: this draft is not kept, and an older one under the same key would
      // be put back as if it were the latest, so it goes too. Say so, once, in words.
      failed = true;
      try { store.removeItem(key(form)); } catch (e2) { /* nothing more can be done */ }
    }
    unsaved(form, failed);
  }

  // One short status under the first field of a form whose draft could not be stored; it goes
  // when a later change is stored. It is added empty and filled a moment later so a screen
  // reader announces it as a status.
  var UNSAVED = "This draft could not be saved on this device.";
  function unsaved(form, failed) {
    var line = form.querySelector("[data-draft-failed]");
    if (!failed) {
      if (line) line.remove();
      return;
    }
    if (line) return;
    var first = fieldsOf(form)[0];
    if (!first) return;
    line = document.createElement("p");
    line.className = "kept-draft draft-failed";
    line.setAttribute("role", "status");
    line.setAttribute("data-draft-failed", "");
    (first.closest(".field") || first).insertAdjacentElement("afterend", line);
    window.setTimeout(function () { line.textContent = UNSAVED; }, 50);
  }

  function note(field) {
    var id = "kept-draft-" + (field.id || field.name);
    if (document.getElementById(id)) return;
    var line = document.createElement("p");
    line.className = "kept-draft";
    line.id = id;
    line.textContent = "What you typed before is back here. It is not saved yet.";
    var place = field.closest(".field") || field;
    place.insertAdjacentElement("afterend", line);
    var described = field.getAttribute("aria-describedby");
    field.setAttribute("aria-describedby", described ? described + " " + id : id);
  }

  function restore(form) {
    var draft = read(form);
    if (!draft) return;
    var restored = [];
    fieldsOf(form).forEach(function (field) {
      if (!Object.prototype.hasOwnProperty.call(draft, field.name)) return;
      var value = String(draft[field.name]);
      // What the server drew: saved since, or never different. (The browser itself may
      // have put the text back on a reload: still a draft, so still said.)
      if (value === defaultOf(field)) return;
      if (valueOf(field) !== value) {
        if (field.type === "checkbox") field.checked = value === "on";
        else field.value = value;
      }
      if (valueOf(field) === value) restored.push(field);
    });
    if (!restored.length) {
      if (!refused()) store.removeItem(key(form));
      return;
    }
    var was = form.querySelector("[data-draft-was]");
    if (was && typeof draft.was === "string") was.value = draft.was;
    for (var open = restored[0].closest("details"); open; open = open.parentElement.closest("details")) {
      open.open = true;
    }
    restored.forEach(function (field) {
      note(field);
      // As if typed: the live check (htmx) and the bar follow.
      field.dispatchEvent(new Event(field.tagName === "TEXTAREA" ? "input" : "change", { bubbles: true }));
    });
  }

  function start() {
    var undone = document.querySelector("[data-undone]");
    if (undone) bringBack(undone.getAttribute("data-undone"));
    var saved = document.querySelector("[data-saved]");
    if (saved) {
      dropLast();
      forget(saved.getAttribute("data-saved"), true);
    }
    // Other forms the same save settled (the page tools' text and region forms), and the forms
    // of other pages (a title, a report, a course).
    document.querySelectorAll("[data-saved-also]:not([data-undone])").forEach(function (notice) {
      notice.getAttribute("data-saved-also").split(" ").forEach(function (action) {
        if (action) forget(action);
      });
    });
    var forms = [];
    function take(root) {
      root.querySelectorAll("form [data-edit-field]").forEach(function (field) {
        var form = field.form;
        if (!form || !form.getAttribute("action") || forms.indexOf(form) >= 0) return;
        forms.push(form);
        restore(form);
        form.addEventListener("input", function () { save(form); });
        form.addEventListener("change", function () { save(form); });
      });
    }
    // "Cancel" beside a save button: back to the card as it was, the draft forgotten.
    document.addEventListener("click", function (event) {
      var link = event.target instanceof Element ? event.target.closest("[data-forget-draft]") : null;
      var form = link && link.closest("form");
      if (!form) return;
      store.removeItem(key(form));
      if (link.origin + link.pathname + link.search !== window.location.origin + window.location.pathname + window.location.search) return;
      // The same address with a fragment would not load the page again.
      event.preventDefault();
      form.reset();
      form.querySelectorAll("details[open]").forEach(function (fold) { fold.open = false; });
      var around = form.closest("details");
      if (around) around.open = false;
      var first = fieldsOf(form)[0];
      if (first) first.dispatchEvent(new Event("input", { bubbles: true }));
      var heading = document.getElementById("decision-title");
      if (heading) heading.focus();
    });
    take(document);
    // A document that finishes while its page is open brings its title form then.
    document.addEventListener("htmx:load", function (event) { take(event.target); });
    // The page for a form refused because the session ended: say the text is kept.
    document.querySelectorAll("[data-draft-for]").forEach(function (hint) {
      if (kept(hint.getAttribute("data-draft-for"))) hint.hidden = false;
    });
    // Signing out or deleting the account in this tab forgets every draft (a shared computer).
    document.querySelectorAll('form[action="/logout"], form[action="/account/delete"]').forEach(function (form) {
      form.addEventListener("submit", function () {
        for (var i = store.length - 1; i >= 0; i--) {
          var name = store.key(i);
          if (name && name.indexOf(PREFIX) === 0) store.removeItem(name);
        }
      });
    });
  }

  // After htmx has set up the page (it starts on DOMContentLoaded too, and was loaded
  // first), so a restored LaTeX field is checked as if it had been typed.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

/* When a job finishes (job.html, _job_status.html). The status box is polled by htmx; the
 * server's answer for a finished job carries data-finished, and this:
 *
 * - sets the tab's title to the new status ("Converted: notes.pdf"), so a tab left in the
 *   background shows it;
 * - offers an opt-in browser notification ("Notify me when it finishes"). The Notification API is
 *   asked only after the button is used; where it is missing, blocked, or the page is
 *   already in front, nothing else happens. Nothing is sent to the server.
 *
 * The announcement itself is the polite live region the status box sits in
 * (#job-status-region): it reads the new status. A page
 * opened after the job finished says nothing more. Without this file the page is the same,
 * only without the title change and the notice.
 */
(function () {
  "use strict";

  var region = document.getElementById("job-status-region");
  if (!region) return;
  var first = document.getElementById("job-status");
  if (!first || first.hasAttribute("data-finished")) return;

  var box = document.getElementById("notify-box");
  var button = document.getElementById("notify-button");
  var state = document.getElementById("notify-state");
  var supported = typeof window.Notification === "function";

  function say(text) {
    if (state) state.textContent = text;
  }

  function showState() {
    if (!supported || !box || !button) return;
    var permission = window.Notification.permission;
    if (permission === "denied") {
      box.hidden = true; // blocked in the browser: nothing to offer
      return;
    }
    box.hidden = false;
    if (permission === "granted") {
      box.setAttribute("data-notice-on", ""); // the status is asked for in a hidden tab too, less often
      button.setAttribute("aria-disabled", "true");
      button.textContent = "Notifications are on";
      say("You will get a notification when it finishes, if this tab is in the background.");
    }
  }

  if (supported && button) {
    button.addEventListener("click", function () {
      if (button.getAttribute("aria-disabled") === "true") return;
      var done = function () {
        var permission = window.Notification.permission;
        if (permission === "granted") {
          showState();
        } else if (permission === "denied") {
          say("Your browser blocked notifications. This page's title still changes when it finishes.");
          button.setAttribute("aria-disabled", "true");
        } else {
          say("No notification: you did not allow it.");
        }
      };
      try {
        var asked = window.Notification.requestPermission(done);
        if (asked && typeof asked.then === "function") asked.then(done, done);
      } catch (e) {
        say("Your browser could not ask for notifications.");
      }
    });
    showState();
  }

  var finished = false;
  // The finished answer replaces #job-body, so whether the keyboard was in it (on this box's
  // button, "Cancel", "Delete") is noted before the swap takes the control away.
  var wasInBody = false;
  document.addEventListener("htmx:beforeSwap", function () {
    var body = document.getElementById("job-body");
    wasInBody = !!body && body.contains(document.activeElement);
  });
  document.addEventListener("htmx:afterSettle", function () {
    var now = document.getElementById("job-status");
    if (finished || !now || !now.hasAttribute("data-finished")) return;
    finished = true;
    var title = now.getAttribute("data-title");
    if (title) document.title = title + " | ReadableSTEM";
    // Keep the keyboard's place: focus on a control that went moves to the status box.
    if (wasInBody || (box && box.contains(document.activeElement))) {
      region.setAttribute("tabindex", "-1");
      region.focus();
    }
    if (box) box.hidden = true;
    if (!supported || window.Notification.permission !== "granted") return;
    if (!document.hidden && document.hasFocus()) return; // the page is in front: it shows
    try {
      var note = new window.Notification("ReadableSTEM", {
        body: now.getAttribute("data-summary") || "Your document has finished.",
      });
      note.onclick = function () {
        window.focus();
        note.close();
      };
    } catch (e) {
      /* some browsers allow notifications only from a service worker: the title still changed */
    }
  });
})();

/* The main navigation is a <details> ("Menu"), closed in the markup. A wide screen shows the
 * links whatever its state (CSS ::details-content); this opens it there for a browser that does
 * not support that, and closes it again when the window narrows (the Menu button is hidden on a
 * wide screen). */
(function () {
  "use strict";
  var menu = document.querySelector(".nav-menu");
  if (!menu || !window.matchMedia) return;
  var narrow = window.matchMedia("(max-width: 39.99rem)");
  function sync() { menu.open = !narrow.matches; }
  sync();
  if (narrow.addEventListener) narrow.addEventListener("change", sync);
})();

/* ==== ux2-lane-b: the review screens ======================================================
 * Everything here is an addition to markup that works without it.
 *
 * - "Keep without a description" (figure card): its button waits for the box that says what
 *   it means for students. (The server refuses it without the box in any case.)
 * - "Enlarge": the picture in a dialog, for one tap on a phone. Without this file
 *   the link opens the picture itself.
 * - "Fit the page to the screen width" (review_split.html, `data-fit-width`) takes away the
 *   sideways scrolling of the page's picture (the choice is kept for the tab).
 */
(function () {
  "use strict";

  document.querySelectorAll("[data-needs-tick]").forEach(function (button) {
    var box = document.getElementById(button.getAttribute("data-needs-tick"));
    if (!box) return;
    function sync() {
      if (box.checked) button.removeAttribute("aria-disabled");
      else button.setAttribute("aria-disabled", "true");
    }
    box.addEventListener("change", sync);
    button.addEventListener("click", function (event) {
      if (button.getAttribute("aria-disabled") !== "true") return;
      event.preventDefault();
      box.focus();
    });
    sync();
  });

  // The picture of the PDF, larger, in a dialog (Escape or Close puts you back where you were).
  var dialog = null;
  var opener = null;
  function enlargeDialog() {
    if (dialog) return dialog;
    dialog = document.createElement("dialog");
    dialog.className = "enlarge-dialog";
    dialog.setAttribute("aria-label", "The picture from your PDF, larger");
    var body = document.createElement("div");
    body.className = "enlarge-body";
    body.tabIndex = 0; // it scrolls, so the keyboard can scroll it
    body.setAttribute("role", "group");
    body.setAttribute("aria-label", "The picture from your PDF, larger: scroll to see all of it");
    var image = document.createElement("img");
    image.className = "enlarge-image";
    body.appendChild(image);
    var more = document.createElement("p");
    more.className = "hint";
    more.textContent = "Scroll the picture sideways to see the rest of it.";
    image.addEventListener("load", function () { more.hidden = body.scrollWidth <= body.clientWidth + 1; });
    var close = document.createElement("button");
    close.type = "button";
    close.className = "button";
    close.textContent = "Close";
    close.addEventListener("click", function () { dialog.close(); });
    dialog.appendChild(more);
    dialog.appendChild(body);
    dialog.appendChild(close);
    dialog.addEventListener("click", function (event) { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener("close", function () { if (opener) opener.focus(); });
    document.body.appendChild(dialog);
    return dialog;
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    var link = event.target instanceof Element ? event.target.closest("a[data-enlarge]") : null;
    if (!link || typeof HTMLDialogElement === "undefined") return;
    event.preventDefault();
    var box = enlargeDialog();
    // The picture under the link's line, or the one beside it.
    var near = link.closest(".pair-head") || link;
    var original = near.parentElement ? near.parentElement.querySelector("img") : null;
    var image = box.querySelector("img");
    image.src = link.href;
    image.alt = original ? original.alt : "";
    opener = link;
    box.showModal();
  });

  var KEEP = "readablestem.fit-width";
  var fitButton = document.querySelector("[data-fit-width]");
  var region = document.querySelector(".page-scroll");
  if (fitButton && region) {
    var line = fitButton.closest("[data-page-wide]");
    var says = line.querySelector(".hint");
    // The whole width of the page first; "Zoom in" gives it its legible size.
    var fitOn = true;
    try { fitOn = window.sessionStorage.getItem(KEEP) !== "off"; } catch (e) { fitOn = true; }
    // The line is there only where the page at its legible size is wider than its frame.
    var follow = function () {
      region.classList.remove("fit-width");
      var wide = region.scrollWidth > region.clientWidth + 1;
      region.classList.toggle("fit-width", fitOn);
      line.hidden = !wide;
      says.hidden = fitOn;
    };
    var applyFit = function () {
      fitButton.textContent = fitOn ? "Zoom in" : "Fit";
      follow();
    };
    window.addEventListener("resize", follow);
    fitButton.addEventListener("click", function () {
      fitOn = !fitOn;
      try { window.sessionStorage.setItem(KEEP, fitOn ? "on" : "off"); } catch (e) { /* kept for this page only */ }
      applyFit();
      var at = region.querySelector(".box.is-current");
      if (!fitOn && at) {
        // Zoomed in on the item at hand, not on the page's corner.
        region.scrollLeft = at.offsetLeft - (region.clientWidth - at.offsetWidth) / 2;
        region.scrollTop = at.offsetTop - (region.clientHeight - at.offsetHeight) / 2;
      }
    });
    applyFit();
  }

})();
/* ==== end ux2-lane-b ======================================================================== */

/* Pictures of the PDF (templates/_crop.html) are shown at their own size, so one can be wider
 * than its column: it scrolls inside its box. The box is a tab stop only while there is
 * something to scroll to (axe: scrollable-region-focusable; a page of 25 crops is not 25 tab
 * stops), the line under it appears while the picture is wider than the box, and the box
 * carries an edge shadow (data-more) until its right-hand end is in view. Without this file
 * every box stays a tab stop and says nothing, and still scrolls. */
(function () {
  "use strict";
  function update(box) {
    var scroller = box.querySelector(".crop-scroll");
    if (!scroller) return;
    var wide = scroller.scrollWidth > scroller.clientWidth + 1;
    var atEnd = scroller.scrollLeft + scroller.clientWidth >= scroller.scrollWidth - 1;
    var more = box.querySelector(".crop-more");
    if (more) more.hidden = !wide;
    if (wide) scroller.setAttribute("tabindex", "0");
    else scroller.removeAttribute("tabindex");
    if (wide && !atEnd) box.setAttribute("data-more", "");
    else box.removeAttribute("data-more");
  }
  var observer = window.ResizeObserver
    ? new window.ResizeObserver(function (entries) {
        entries.forEach(function (entry) {
          update(entry.target.closest(".crop-box"));
        });
      })
    : null;
  function attach(box) {
    var scroller = box.querySelector(".crop-scroll");
    if (!scroller || box.hasAttribute("data-crop-ready")) return;
    box.setAttribute("data-crop-ready", "");
    scroller.addEventListener("scroll", function () {
      update(box);
    });
    if (observer) observer.observe(scroller);
    update(box);
  }
  function attachAll(root) {
    root.querySelectorAll(".crop-box").forEach(attach);
  }
  attachAll(document);
  window.addEventListener("resize", function () {
    document.querySelectorAll(".crop-box").forEach(update);
  });
  if (window.MutationObserver) {
    new window.MutationObserver(function (records) {
      records.forEach(function (record) {
        record.addedNodes.forEach(function (node) {
          if (node.nodeType === 1) attachAll(node);
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }
})();
