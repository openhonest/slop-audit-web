// Progressive enhancement for the audit form. Without JS the form still submits
// to GET /audit and returns a scorecard. With JS, we stream GET /audit/stream so
// the page narrates each real step (clone, parse, score) as the server reaches it.
(function () {
  var form = document.getElementById("audit-form");
  if (!form) return;

  var result = document.getElementById("result");
  var progress = document.getElementById("progress");
  var steps = document.getElementById("progress-steps");
  var input = form.elements["url"];
  var button = form.querySelector("button");

  function addStep(text) {
    // Mark the previous step done, add the new one as active.
    var prev = steps.querySelector(".pstep--active");
    if (prev) prev.className = "pstep pstep--done";
    var li = document.createElement("li");
    li.className = "pstep pstep--active";
    li.textContent = text;
    steps.appendChild(li);
  }

  function finish(html) {
    var last = steps.querySelector(".pstep--active");
    if (last) last.className = "pstep pstep--done";
    result.innerHTML = html;
    progress.hidden = true;
    button.disabled = false;
    input.disabled = false;
    startDwellClock();
  }

  // --- The donation-notice experiment's three reports -------------------------------------
  //
  // WHAT THIS SENDS, EXHAUSTIVELY: the arm word ("notice" or "quiet") and one event word. No
  // identifier, no address, no repository name, no cookie, no storage, and no third party. The
  // POST goes to this site's own origin and the server adds one to an integer.
  //
  // WHY THE PAGE HAS TO REPORT THE CLICK. The donation link points straight at the fiscal
  // sponsor's page with no redirect of ours in the way, so a click never reaches our server
  // and cannot be counted there. This is the only way to count it without putting a redirect
  // between the reader and the donation page.
  //
  // THE ARM COMES OUT OF THE RENDERED CARD, so the quiet arm reports too. Without that, "did
  // the notice make people leave" would have a number for one arm and nothing to compare it to.
  var DWELL_MARK_MS = 30000;
  var dwellTimer = null;
  var reportedRepeat = false;

  function currentArm() {
    var card = result ? result.querySelector(".card[data-arm]") : null;
    return card ? card.getAttribute("data-arm") : null;
  }

  function report(event) {
    var arm = currentArm();
    if (!arm) return; // the experiment is not running, or this is the landing page's example
    var url = "/m?arm=" + encodeURIComponent(arm) + "&event=" + encodeURIComponent(event);
    // sendBeacon answers false when the user agent refused to queue the request, which is a
    // real answer rather than a reason to drop the count. Fall through to fetch when it does.
    if (navigator.sendBeacon && navigator.sendBeacon(url)) return;
    fetch(url, { method: "POST", keepalive: true }).catch(function (reason) {
      // A counter that cannot be reported must never break the page. It must never be silent
      // either: a count that vanished without a word is a denominator nobody knows is wrong.
      // The reader sees their result exactly as before and the console says what did not happen.
      console.warn("slop-audit: the " + event + " counter did not reach the server", reason);
    });
  }

  // One click report per result, because the question is whether a reader went to donate, not
  // how many times they pressed the link.
  var reportedClick = false;
  document.addEventListener("click", function (ev) {
    var link = ev.target && ev.target.closest ? ev.target.closest("a") : null;
    if (!link || reportedClick) return;
    if (link.href.indexOf("https://secure.anedot.com/") !== 0) return;
    reportedClick = true;
    report("click");
  });

  function startDwellClock() {
    reportedClick = false;
    reportedRepeat = false;
    if (dwellTimer) clearTimeout(dwellTimer);
    // "Stayed" means the result was still open at the mark. A reader who closed the tab or
    // navigated away never fires it, which is the signal we want: the absence of a report.
    dwellTimer = setTimeout(function () { report("stayed"); }, DWELL_MARK_MS);
  }

  var tryExample = document.getElementById("try-example");
  if (tryExample) {
    tryExample.addEventListener("click", function () {
      input.value = "openhonest/slop-audit";
      if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event("submit", { cancelable: true }));
    });
  }

  form.addEventListener("submit", function (e) {
    if (typeof EventSource === "undefined") return; // let the plain form submit
    e.preventDefault();
    var value = input.value.trim();
    if (!value) return;

    // Reported before the card is cleared, and attributed to the arm of the result the reader
    // was looking at when they decided to run another one. That is the question: did this arm's
    // page send them back for a second audit.
    if (!reportedRepeat && currentArm()) {
      reportedRepeat = true;
      report("repeat");
    }
    if (dwellTimer) clearTimeout(dwellTimer);

    result.innerHTML = "";
    steps.innerHTML = "";
    progress.hidden = false;
    button.disabled = true;
    input.disabled = true;
    addStep("Starting the audit…");

    var es = new EventSource("/audit/stream?url=" + encodeURIComponent(value));
    es.addEventListener("step", function (ev) { addStep(JSON.parse(ev.data)); });
    es.addEventListener("done", function (ev) { finish(JSON.parse(ev.data)); es.close(); });
    es.addEventListener("fail", function (ev) { finish(JSON.parse(ev.data)); es.close(); });
    es.onerror = function () {
      var last = steps.querySelector(".pstep--active");
      if (last) last.textContent = "Lost the connection. Try again.";
      button.disabled = false;
      input.disabled = false;
      es.close();
    };
  });
})();
