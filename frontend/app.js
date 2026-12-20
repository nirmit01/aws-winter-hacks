(() => {
  "use strict";
  const API = ((window.APP_CONFIG && window.APP_CONFIG.API_BASE) || "/api").replace(/\/$/, "");
  const GROUPS = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"];
  const STATUS = { watch: "Watching", monitoring: "Monitoring", at_risk: "At risk", clear: "Clear",
    locked: "Plan locked", replanned: "Replanned", past: "Completed" };

  // ------------------------------------------------------------------ helpers
  const $ = (s, el = document) => el.querySelector(s);
  const app = () => $("#app");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtH = (h) => String(h).padStart(2, "0") + ":00";
  const fmtTime = (d) => `${fmtH(d.start_h)}–${fmtH(d.end_h)}`;
  const fmtDate = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  const fmtAt = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
  const badge = (key, label) => `<span class="badge b-${esc(key)}">${esc(label || STATUS[key] || key)}</span>`;
  const bar = (c, t) => {
    const pct = t ? Math.min(100, Math.round((c / t) * 100)) : 0;
    return `<div class="bar ${t && c >= t ? "full" : ""}" role="progressbar" aria-valuenow="${c}" aria-valuemax="${t}"><i style="width:${pct}%"></i></div>`;
  };

  let toastTimer;
  function toast(msg, isErr) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "show" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.className = ""), 3500);
  }

  async function api(path, opts = {}) {
    const headers = {};
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    if (opts.org) headers["x-organizer-key"] = sessionStorage.getItem("orgkey") || "";
    let res;
    try {
      res = await fetch(API + path, { method: opts.method || "GET", headers, body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined });
    } catch (e) {
      throw new Error("Cannot reach the server. Check API_BASE in config.js.");
    }
    let data = {};
    try { data = await res.json(); } catch (_) { /* empty body */ }
    if (res.status === 401 && opts.org) sessionStorage.removeItem("orgkey");
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // Run an async action on a button: disable while running, toast errors.
  async function busy(btn, fn) {
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  }

  function speak(text, lang) {
    if (!("speechSynthesis" in window)) return toast("Voice is not supported in this browser", true);
    const u = new SpeechSynthesisUtterance(text);
    u.lang = lang === "hi" ? "hi-IN" : "en-IN";
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  }

  const groupOptions = () => GROUPS.map((g) => `<option>${g}</option>`).join("");

  // ------------------------------------------------------------------ shared blocks
  function groupTable(stats, withInvited) {
    const rows = GROUPS.filter((g) => stats.groups[g].target > 0 || stats.groups[g].committed > 0).map((g) => {
      const x = stats.groups[g];
      const gap = Math.max(0, x.target - x.committed);
      return `<tr><td><b>${g}</b></td><td>${x.committed} / ${x.target}</td>
        <td>${bar(x.committed, x.target)}</td>
        ${withInvited ? `<td class="hide-s">${x.invited}</td>` : ""}
        <td>${gap ? `<span class="badge b-HIGH">need ${gap}</span>` : `<span class="badge b-LOW">met</span>`}</td></tr>`;
    }).join("");
    return `<table class="gtable"><thead><tr><th>Group</th><th>Pledged / target</th><th></th>${withInvited ? '<th class="hide-s">Invited</th>' : ""}<th></th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  function driveCard(d, href, org) {
    const st = d.stats;
    const risk = org && d.last_risk ? badge(d.last_risk.level, "Risk: " + d.last_risk.level) : "";
    const pend = org && d.suggestion && d.suggestion.state === "pending" ? `<span class="badge b-HIGH">Needs approval</span>` : "";
    return `<a class="card" href="${href}" style="text-decoration:none;color:inherit;display:block">
      <div class="row between"><h3>${esc(d.title)}</h3>${org ? badge(d.status) : ""}</div>
      <div class="muted small">${esc(d.city)} · ${fmtDate(d.date)} · ${fmtTime(d)}</div>
      <div class="muted small">${esc(d.organizer)}</div>
      ${d.notice ? `<div class="notice small">${esc(d.notice)}</div>` : ""}
      <div class="row between" style="margin-top:.7rem"><span class="small"><b>${st.committed_total}</b> of ${st.target_total} donors pledged</span>
        <span class="chips">${risk}${pend}</span></div>
      ${bar(st.committed_total, st.target_total)}</a>`;
  }

  // ------------------------------------------------------------------ public views
  async function viewHome() {
    const { drives } = await api("/drives");
    app().innerHTML = `
      <section class="hero">
        <h1>Don’t let winter empty the blood bank.</h1>
        <p>Cold waves and fog cancel blood drives, and patients who need blood can’t wait. Pledge to a drive near you,
        and we’ll tell you early if the weather forces a change — with a safer plan.</p>
        <div class="row"><a class="btn" href="#/join">Become a donor</a><a class="btn secondary" href="#/organizer">I organize drives</a></div>
      </section>
      <div class="steps">
        <div class="step"><b>1 · Pledge</b>Pick a drive in your city and pledge in a minute. No account needed.</div>
        <div class="step"><b>2 · We watch the weather</b>Forecasts are checked twice a day for cold-wave and fog risk.</div>
        <div class="step"><b>3 · Safer plan, fewer surprises</b>Organizers approve a safer slot, and donors get one clear message — in Hindi or English, with voice.</div>
      </div>
      <h2>Upcoming drives</h2>
      ${drives.length ? `<div class="grid">${drives.map((d) => driveCard(d, `#/drive/${esc(d.id)}`, false)).join("")}</div>`
        : `<div class="card muted">No upcoming drives yet. Organizers can add one from the Organizer page.</div>`}`;
  }

  async function viewDrive(id) {
    const d = await api("/drives/" + encodeURIComponent(id));
    app().innerHTML = `
      <p><a href="#/">← All drives</a></p>
      <div class="card">
        <h1>${esc(d.title)}</h1>
        <p class="muted">${esc(d.organizer)}</p>
        <p><b>${fmtDate(d.date)}</b> · ${fmtTime(d)}<br>${esc(d.venue)}, ${esc(d.city)}</p>
        ${d.notice ? `<div class="notice">${esc(d.notice)}</div>` : ""}
        ${d.demo ? `<p class="small muted">Demo drive with sample data.</p>` : ""}
      </div>
      <div class="cols" style="align-items:start">
        <div class="card"><h2>Pledge to donate</h2>
          <form id="f">
            <label for="name">Your name</label><input id="name" name="name" required minlength="2" maxlength="60" autocomplete="name">
            <label for="contact">Mobile number or email</label><input id="contact" name="contact" required maxlength="80" autocomplete="email">
            <div class="cols"><div><label for="bg">Blood group</label><select id="bg" name="blood_group">${groupOptions()}</select></div>
            <div><label for="lang">Message language</label><select id="lang" name="language"><option value="en">English</option><option value="hi">हिन्दी</option></select></div></div>
            <label for="city">Home city</label><input id="city" name="home_city" required maxlength="60" value="${esc(d.city)}">
            <p class="small muted">Only the organizer sees your contact. We use it for this drive’s updates.</p>
            <button class="btn" type="submit">Pledge</button>
          </form></div>
        <div class="card"><h2>Blood needed</h2>${groupTable(d.stats, false)}</div>
      </div>`;
    $("#f").addEventListener("submit", (ev) => {
      ev.preventDefault();
      busy($("button", ev.target), async () => {
        const res = await api(`/drives/${encodeURIComponent(id)}/pledge`, { method: "POST", body: Object.fromEntries(new FormData(ev.target)) });
        $("#f").parentElement.innerHTML = `<h2>Thank you! 🩸</h2><div class="ok">You’re pledged. If the weather forces a change, we’ll message you once with the new plan.</div>
          <p class="small muted">Your confirmation page: <a href="#/confirm/${esc(res.token)}">open</a></p>`;
        toast("Pledge saved");
      });
    });
  }

  async function viewJoin() {
    app().innerHTML = `<div class="card" style="max-width:560px;margin:auto"><h1>Become a donor</h1>
      <p class="muted">Join the donor pool for your home city. When a nearby drive is short on your blood group, you’ll get one message. Nothing more.</p>
      <form id="f">
        <label for="name">Your name</label><input id="name" name="name" required minlength="2" maxlength="60">
        <label for="contact">Mobile number or email</label><input id="contact" name="contact" required maxlength="80">
        <div class="cols"><div><label for="bg">Blood group</label><select id="bg" name="blood_group">${groupOptions()}</select></div>
        <div><label for="lang">Message language</label><select id="lang" name="language"><option value="en">English</option><option value="hi">हिन्दी</option></select></div></div>
        <label for="city">Home city</label><input id="city" name="home_city" required maxlength="60" placeholder="e.g. Lucknow">
        <label for="ld">Last donated (optional)</label><input id="ld" name="last_donation" type="date">
        <p class="small muted">Eligibility is decided by the blood bank, not this app.</p>
        <button class="btn" type="submit">Join</button></form></div>`;
    $("#f").addEventListener("submit", (ev) => {
      ev.preventDefault();
      busy($("button", ev.target), async () => {
        await api("/donors", { method: "POST", body: Object.fromEntries(new FormData(ev.target)) });
        app().innerHTML = `<div class="card" style="max-width:560px;margin:auto"><h1>You’re in 🩸</h1><div class="ok">Thank you. We’ll only contact you when a drive near you needs your blood group.</div><p><a href="#/">See upcoming drives</a></p></div>`;
      });
    });
  }

  async function viewConfirm(token) {
    const c = await api("/confirm/" + encodeURIComponent(token));
    const d = c.drive;
    const answered = c.status === "confirmed" || c.status === "declined";
    app().innerHTML = `<div class="card" style="max-width:640px;margin:auto">
      <h1>Hi ${esc(c.name)}</h1>
      <p class="muted">Blood group ${esc(c.blood_group)} · ${esc(d.title)}</p>
      ${c.message ? `<div class="notice" style="font-size:1.05rem">${esc(c.message)}</div>
        ${c.audio_url ? `<audio controls src="${esc(c.audio_url)}"></audio>` : `<button class="btn secondary small" id="say" type="button" style="margin-top:.6rem">🔊 Listen</button>`}` : ""}
      <p><b>${fmtDate(d.date)}</b> · ${fmtTime(d)}<br>${esc(d.venue)}, ${esc(d.city)}</p>
      <div id="act">${answered ? `<div class="ok">Your answer: <b>${c.status === "confirmed" ? "I can come" : "I can’t make it"}</b>. You can change it below.</div>` : ""}
        <div class="row" style="margin-top:.8rem">
          <button class="btn" data-a="yes">Yes, I can come</button>
          <button class="btn secondary" data-a="no">I can’t make it</button></div></div></div>`;
    const say = $("#say");
    if (say) say.addEventListener("click", () => speak(c.message, c.language));
    app().querySelectorAll("[data-a]").forEach((b) => b.addEventListener("click", () => busy(b, async () => {
      const r = await api("/confirm/" + encodeURIComponent(token), { method: "POST", body: { action: b.dataset.a } });
      $("#act").innerHTML = r.status === "confirmed"
        ? `<div class="ok"><b>Thank you!</b> You’re confirmed. Please carry water and a warm layer, and eat before you donate.</div>`
        : `<div class="notice">No problem — thanks for letting us know.</div>`;
    })));
  }

  // ------------------------------------------------------------------ organizer views
  function viewLogin() {
    app().innerHTML = `<div class="card" style="max-width:440px;margin:auto"><h1>Organizer sign-in</h1>
      <p class="muted">Enter the organizer passcode to manage drives.</p>
      <form id="f"><label for="k">Passcode</label><input id="k" type="password" required autocomplete="current-password">
      <p></p><button class="btn" type="submit">Sign in</button></form></div>`;
    $("#f").addEventListener("submit", (ev) => {
      ev.preventDefault();
      sessionStorage.setItem("orgkey", $("#k").value);
      busy($("button", ev.target), async () => {
        try { await api("/org/ping", { org: true }); route(); }
        catch (e) { toast(e.status === 401 ? "Wrong passcode" : e.message, true); }
      });
    });
  }

  async function viewDashboard() {
    const [{ drives }, demo] = await Promise.all([api("/org/drives", { org: true }), api("/org/demo", { org: true })]);
    const needs = drives.filter((d) => d.suggestion && d.suggestion.state === "pending");
    app().innerHTML = `
      <div class="row between"><h1>Your drives</h1>
        <div class="row"><a class="btn" href="#/organizer/new">+ New drive</a>
        <button class="btn secondary" id="check">Run weather check now</button>
        <button class="btn ghost" id="signout">Sign out</button></div></div>
      <div class="card row between">
        <label class="switch"><input type="checkbox" id="demo" ${demo.enabled ? "checked" : ""}> Demo mode: simulate a foggy cold-wave forecast</label>
        <span class="small muted">${demo.enabled ? "ON — click “Run weather check” twice to see the two-check rule trigger." : "Off — real Open-Meteo forecasts are used."}</span>
        ${drives.some((d) => d.demo) ? "" : `<button class="btn secondary small" id="seed">Load demo data</button>`}</div>
      ${needs.length ? `<div class="alert"><b>${needs.length} drive${needs.length > 1 ? "s need" : " needs"} your approval</b> — weather risk is high on two checks in a row.</div>` : ""}
      ${drives.length ? `<div class="grid">${drives.map((d) => driveCard(d, `#/organizer/drive/${esc(d.id)}`, true)).join("")}</div>`
        : `<div class="card muted">No drives yet. Create one, or load demo data to explore.</div>`}
      <p class="small muted">Rules: forecast checked twice a day · a change is only suggested when risk is HIGH on two checks in a row, 3–5 days before the drive · plan locks 2 days before · one reschedule per drive · you approve every change.</p>`;
    $("#signout").onclick = () => { sessionStorage.removeItem("orgkey"); route(); };
    $("#check").onclick = (e) => busy(e.target, async () => { const r = await api("/org/check", { method: "POST", body: {}, org: true }); toast(`Checked ${r.checked} drive(s)`); viewDashboard(); });
    $("#demo").onchange = (e) => busy(e.target, async () => { await api("/org/demo", { method: "POST", body: { enabled: e.target.checked }, org: true }); viewDashboard(); });
    const seed = $("#seed");
    if (seed) seed.onclick = (e) => busy(e.target, async () => { const r = await api("/org/demo/seed", { method: "POST", body: {}, org: true }); toast(r.message); viewDashboard(); });
  }

  function viewNewDrive() {
    const today = new Date().toISOString().slice(0, 10);
    const hours = (sel) => Array.from({ length: 15 }, (_, i) => i + 6).map((h) => `<option value="${h}" ${h === sel ? "selected" : ""}>${fmtH(h)}</option>`).join("");
    app().innerHTML = `<p><a href="#/organizer">← Back</a></p><div class="card" style="max-width:720px"><h1>New blood drive</h1>
      <form id="f">
        <label for="title">Title</label><input id="title" name="title" required minlength="3" maxlength="100" placeholder="e.g. Winter Blood Camp">
        <div class="cols"><div><label for="organizer">Organizer</label><input id="organizer" name="organizer" required maxlength="80" placeholder="NSS Unit / Blood Bank / NGO"></div>
        <div><label for="city">City</label><input id="city" name="city" required maxlength="60" placeholder="Delhi"></div></div>
        <label for="venue">Venue</label><input id="venue" name="venue" required maxlength="120">
        <div class="cols"><div><label for="date">Date</label><input id="date" name="date" type="date" required min="${today}"></div>
        <div><label for="start">Start</label><select id="start" name="start_h">${hours(10)}</select></div>
        <div><label for="end">End</label><select id="end" name="end_h">${hours(14)}</select></div></div>
        <label>Units needed by blood group</label>
        <div class="targets">${GROUPS.map((g) => `<div><label for="t${g}">${g}</label><input id="t${g}" data-g="${g}" type="number" min="0" max="500" value="0"></div>`).join("")}</div>
        <p></p><button class="btn" type="submit">Create drive</button></form></div>`;
    $("#f").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const body = Object.fromEntries(new FormData(ev.target));
      body.targets = {};
      app().querySelectorAll("[data-g]").forEach((i) => (body.targets[i.dataset.g] = Number(i.value || 0)));
      busy($("button", ev.target), async () => {
        const r = await api("/org/drives", { method: "POST", body, org: true });
        toast("Drive created");
        location.hash = "#/organizer/drive/" + r.drive.id;
      });
    });
  }

  async function viewOrgDrive(id) {
    const d = await api("/org/drives/" + encodeURIComponent(id), { org: true });
    const s = d.suggestion;
    const hist = (d.risk_history || []).map((h) => `<span class="badge b-${esc(h.level)}" title="${esc((h.reasons || []).join(", "))}">${esc(h.level)} · ${esc(fmtAt(h.at))}</span>`).join("");
    const lr = d.last_risk;
    app().innerHTML = `
      <p><a href="#/organizer">← All drives</a> · <a href="#/drive/${esc(d.id)}">public page</a></p>
      <div class="card">
        <div class="row between"><h1>${esc(d.title)}</h1>${badge(d.status)}</div>
        <p class="muted">${esc(d.organizer)} · ${esc(d.city)}</p>
        <p><b>${fmtDate(d.date)}</b> · ${fmtTime(d)} · ${esc(d.venue)}</p>
        ${d.original ? `<p class="small muted">Original plan: ${fmtDate(d.original.date)} · ${fmtH(d.original.start_h)}–${fmtH(d.original.end_h)}</p>` : ""}
        ${d.notice ? `<div class="notice small">${esc(d.notice)}</div>` : ""}
        ${d.locked ? `<div class="notice small">Plan is locked: the drive is within 2 days, so no more changes are suggested.</div>` : ""}
      </div>
      <div class="card"><h2>Weather risk</h2>
        ${lr ? `<p>${badge(lr.level, "Latest: " + lr.level)} ${esc((lr.reasons || []).join(", ") || "no weather concern")}
          <span class="small muted">· source: ${esc(lr.source)}${lr.min_temp != null ? ` · min ${Math.round(lr.min_temp)}°C` : ""}${lr.min_vis != null ? ` · visibility ~${Math.round(lr.min_vis)} m` : ""}</span></p>
          <div class="chips">${hist}</div>` : `<p class="muted">No check yet. Use “Run weather check now” on the dashboard.</p>`}
        <p class="small muted">A change is suggested only when risk is HIGH on two checks in a row, 3–5 days before the drive.</p></div>
      ${s && s.state === "pending" ? `<div class="alert"><h2>Suggested change</h2><p>${esc(s.summary)}</p>
        <p class="small">Why: ${esc(s.reason)}.</p>
        <p class="small">Approving updates the plan, asks pledged donors to re-confirm, and invites eligible donors of short blood groups in ${esc(d.city)} — each donor gets one message.</p>
        <div class="row"><button class="btn" id="approve">Approve &amp; notify donors</button><button class="btn secondary" id="dismiss">Keep current plan</button></div></div>`
        : s ? `<div class="card small muted">Last suggestion: ${esc(s.state)} — ${esc(s.summary)}</div>` : ""}
      <div class="card"><h2>Blood groups</h2>${groupTable(d.stats, true)}
        <p class="small muted">Pledged = pledged or confirmed. Invited = recalled donors who haven’t answered yet.</p></div>
      <div class="card"><h2>Messages sent (${d.nudges.length})</h2>
        ${d.nudges.length ? d.nudges.slice(0, 8).map((n, i) => `<div class="nudge"><div class="row between"><b>${esc(n.name)} · ${esc(n.blood_group)}</b>
          <span class="chips">${badge("watch", n.kind === "recall" ? "invite" : "re-confirm")}<span class="badge b-locked">${esc(n.channel)}</span><span class="badge b-locked">${esc(n.drafted_by)}</span></span></div>
          <div class="small">${esc(n.text)}</div>
          ${n.audio_url ? `<audio controls src="${esc(n.audio_url)}"></audio>` : `<button class="btn ghost small" data-speak="${i}" type="button">🔊 Preview voice</button>`}
          <div class="small muted">${esc(fmtAt(n.at))} · <a href="${esc(n.link)}">donor confirm link</a></div></div>`).join("")
          : `<p class="muted">No messages yet. They’re sent when you approve a suggested change.</p>`}
        ${d.nudges.length > 8 ? `<p class="small muted">Showing the latest 8 of ${d.nudges.length}.</p>` : ""}</div>
      <div class="card"><h2>Donors (${d.pledges.length})</h2>
        ${d.pledges.length ? `<table class="gtable"><thead><tr><th>Name</th><th>Group</th><th class="hide-s">City</th><th class="hide-s">Contact</th><th>Status</th></tr></thead><tbody>
          ${d.pledges.map((p) => `<tr><td>${esc(p.name)}</td><td>${esc(p.blood_group)}</td><td class="hide-s">${esc(p.home_city)}</td><td class="hide-s">${esc(p.contact)}</td><td>${esc(p.status)}</td></tr>`).join("")}</tbody></table>`
          : `<p class="muted">No pledges yet. Share the public page.</p>`}</div>`;
    const ap = $("#approve"), dm = $("#dismiss");
    if (ap) ap.onclick = (e) => busy(e.target, async () => {
      const r = await api(`/org/drives/${encodeURIComponent(id)}/approve`, { method: "POST", body: {}, org: true });
      toast(`Plan updated. ${r.nudged} donor(s) messaged.`);
      viewOrgDrive(id);
    });
    if (dm) dm.onclick = (e) => busy(e.target, async () => { await api(`/org/drives/${encodeURIComponent(id)}/dismiss`, { method: "POST", body: {}, org: true }); viewOrgDrive(id); });
    app().querySelectorAll("[data-speak]").forEach((b) => b.addEventListener("click", () => { const n = d.nudges[Number(b.dataset.speak)]; speak(n.text, n.lang); }));
  }

  // ------------------------------------------------------------------ router
  async function route() {
    const parts = (location.hash.replace(/^#/, "") || "/").split("/").filter(Boolean);
    document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === (parts[0] === "drive" || !parts[0] ? "home" : parts[0] === "confirm" ? "" : parts[0])));
    window.scrollTo(0, 0);
    try {
      if (!parts.length) return await viewHome();
      if (parts[0] === "drive" && parts[1]) return await viewDrive(parts[1]);
      if (parts[0] === "join") return await viewJoin();
      if (parts[0] === "confirm" && parts[1]) return await viewConfirm(parts[1]);
      if (parts[0] === "organizer") {
        if (!sessionStorage.getItem("orgkey")) return viewLogin();
        if (parts[1] === "new") return viewNewDrive();
        if (parts[1] === "drive" && parts[2]) return await viewOrgDrive(parts[2]);
        return await viewDashboard();
      }
      app().innerHTML = `<div class="card"><h1>Page not found</h1><a href="#/">Go home</a></div>`;
    } catch (e) {
      if (e.status === 401) { toast("Please sign in again", true); return viewLogin(); }
      app().innerHTML = `<div class="card"><h2>Something went wrong</h2><p class="muted">${esc(e.message)}</p><p><a href="#/">Go home</a></p></div>`;
    }
  }

  window.addEventListener("hashchange", route);
  route();
})();
