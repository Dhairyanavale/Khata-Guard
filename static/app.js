const byId = (id) => document.getElementById(id);
const formatRupees = (num) => "₹" + Number(num || 0).toLocaleString("en-IN");

function escapeText(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

function statusBadgeClass(status) {
  const s = String(status || "").toUpperCase();
  if (s.includes("APPROV")) return "badge-approved";
  if (s.includes("BLOCK") || s.includes("REJECT")) return "badge-blocked";
  if (s.includes("UNVERIFIED")) return "badge-unverified";
  return "";
}

const LABELS = {
  en: {
    cap: "Weekly Budget Cap", spent: "Approved (Sandbox)", left: "Remaining",
    bills: "Invoice & PO Queue", upload: "OCR / Photo Intake", audit: "Audit Log",
    submitTitle: "Submit Invoice (Rules Gate + Sandbox Beneficiary Lock)",
    runSave: "Run & Save", processed: "Processed Invoices",
    waiting: "Needs Your Approval", approve: "Approve", reject: "Reject"
  },
  hi: {
    cap: "साप्ताहिक बजट सीमा", spent: "मंज़ूर (सैंडबॉक्स)", left: "बाकी",
    bills: "बिल व PO कतार", upload: "फ़ोटो अपलोड", audit: "ऑडिट लॉग",
    submitTitle: "बिल दर्ज करें (नियम जाँच + लाभार्थी लॉक)",
    runSave: "जाँचें और सहेजें", processed: "जाँचे गए बिल",
    waiting: "आपकी मंज़ूरी बाकी", approve: "मंज़ूर", reject: "अस्वीकार"
  },
  mr: {
    cap: "साप्ताहिक बजेट मर्यादा", spent: "मंजूर (सँडबॉक्स)", left: "शिल्लक",
    bills: "बिले व PO रांग", upload: "फोटो अपलोड", audit: "ऑडिट लॉग",
    submitTitle: "बिल नोंदवा (नियम तपासणी + लाभार्थी लॉक)",
    runSave: "तपासा आणि जतन करा", processed: "तपासलेली बिले",
    waiting: "तुमची मंजुरी बाकी", approve: "मंजूर", reject: "नाकारा"
  }
};

function t(key) {
  const pack = LABELS[byId("langSelect").value] || LABELS.en;
  return pack[key] || LABELS.en[key] || key;
}

function showNotice(text, isError = false) {
  const box = byId("notice");
  box.textContent = text;
  box.className = isError ? "notice error" : "notice";
  box.style.display = "block";
}

async function callApi(url, options) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${res.status})`);
  }
  return data;
}

async function runWithButton(btn, fn) {
  if (btn) btn.disabled = true;
  try { await fn(); }
  catch (err) { showNotice(err.message, true); }
  finally { if (btn) btn.disabled = false; }
}

function evaluateExpression(expr) {
  const tokens = expr.match(/(\d+(?:\.\d+)?|[+\-*/()])/g);
  if (!tokens || tokens.join("") !== expr.replace(/\s+/g, "")) return null;
  let pos = 0;
  function parseExpr() {
    let val = parseTerm();
    while (tokens[pos] === "+" || tokens[pos] === "-") {
      const op = tokens[pos++];
      const rhs = parseTerm();
      val = op === "+" ? val + rhs : val - rhs;
    }
    return val;
  }
  function parseTerm() {
    let val = parseFactor();
    while (tokens[pos] === "*" || tokens[pos] === "/") {
      const op = tokens[pos++];
      const rhs = parseFactor();
      if (op === "/" && rhs === 0) return NaN;
      val = op === "*" ? val * rhs : val / rhs;
    }
    return val;
  }
  function parseFactor() {
    const tok = tokens[pos++];
    if (tok === "(") {
      const val = parseExpr();
      pos++;
      return val;
    }
    return Number(tok);
  }
  const out = parseExpr();
  return Number.isFinite(out) ? Number(out.toFixed(2)) : null;
}

let calcBuf = "";
function calcRender() { byId("calcDisp").value = calcBuf || "0"; }
function calcKey(k) { calcBuf += k; calcRender(); }
function calcClear() { calcBuf = ""; calcRender(); }
function calcEval() {
  const res = evaluateExpression(calcBuf || "0");
  calcBuf = res === null ? "0" : String(res);
  calcRender();
}

async function loadDashboard() {
  const d = await callApi("/api/dashboard");
  byId("kpiCap").textContent = formatRupees(d.budget_cap);
  byId("kpiSpent").textContent = formatRupees(d.weekly_spent);
  byId("kpiRem").textContent = formatRupees(d.budget_cap - d.weekly_spent);
  byId("chainBadge").textContent = "Audit Chain: " + (d.audit_chain.valid ? `VALID (${d.audit_chain.total})` : "BROKEN");

  if (document.activeElement !== byId("capInput")) {
    byId("capInput").value = d.budget_cap;
  }

  byId("invTable").innerHTML = d.invoices.map((i) => `
    <tr>
      <td>${escapeText(i.invoice_id)}</td>
      <td>${escapeText(i.po_id || "-")}</td>
      <td>${formatRupees(i.amount)}</td>
      <td><span class="badge ${escapeText(i.status)}">${escapeText(i.status)}</span></td>
      <td>${escapeText(i.reason)}</td>
    </tr>
  `).join("");

  const pending = d.invoices.filter((i) => i.status === "UNVERIFIED");
  byId("pendingList").innerHTML = pending.length
    ? pending.map((i) => `
        <div class="pending-item">
          <b>${escapeText(i.invoice_id)}</b> · ${formatRupees(i.amount)}<br>
          PO: ${escapeText(i.po_id || "-")} · ${escapeText(i.reason)}
          <div class="btn-row">
            <button type="button" class="primary" data-id="${escapeText(i.invoice_id)}" data-act="approve">${t("approve")}</button>
            <button type="button" class="danger" data-id="${escapeText(i.invoice_id)}" data-act="reject">${t("reject")}</button>
          </div>
        </div>
      `).join("")
    : "Nothing waiting.";

  const sups = d.suppliers.map((s) => `${escapeText(s.supplier_id)} (${escapeText(s.name)})`).join(", ");
  const pos = d.purchase_orders.map((p) => `${escapeText(p.po_id)} (${formatRupees(p.expected_amount)})`).join(", ");
  byId("masterSummary").innerHTML = `<b>Suppliers:</b> ${sups}<br><b>POs:</b> ${pos}`;
}

async function loadAudit() {
  const d = await callApi("/api/audit");
  const rows = (d.entries || []).map((e) => {
    const rawPayload = e.payload ?? e.payload_json ?? e.details ?? "";
    let parsed = null;
    if (typeof rawPayload === "string" && rawPayload.trim().startsWith("{")) {
      try { parsed = JSON.parse(rawPayload); } catch {}
    }
    const payloadText = parsed ? JSON.stringify(parsed) : String(rawPayload);
    const status = e.status || (parsed && parsed.status) || "-";
    const prevHash = String(e.prev_hash || "-");
    const entryHash = String(e.entry_hash || "-");
    return `
      <tr>
        <td class="id-col">${escapeText(e.id)}</td>
        <td class="ts-col">${escapeText(String(e.ts || "").slice(11, 19))}</td>
        <td>${escapeText(e.action)}</td>
        <td>${status !== "-" ? `<span class="badge ${statusBadgeClass(status)}">${escapeText(status)}</span>` : "-"}</td>
        <td class="hash" title="${escapeText(prevHash)}">${escapeText(prevHash)}</td>
        <td class="hash" title="${escapeText(entryHash)}">${escapeText(entryHash)}</td>
        <td class="payload-box">${escapeText(payloadText)}</td>
      </tr>
    `;
  }).join("");
  byId("audit-rows").innerHTML = rows || `<tr><td colspan="7" class="small">No audit entries yet.</td></tr>`;
}

document.querySelector(".tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (!btn) return;
  const name = btn.dataset.tab;
  document.querySelectorAll("main section").forEach((s) => { s.hidden = s.id !== `tab-${name}`; });
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
  if (name === "audit") runWithButton(null, loadAudit);
});

byId("billForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const id = byId("invId").value.trim();
  const amount = Number(byId("invAmt").value);
  if (!id || !(amount > 0)) return showNotice("Enter an Invoice ID and an amount above zero.", true);
  runWithButton(e.submitter, async () => {
    const res = await callApi("/api/invoices", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        invoice_id: id,
        po_id: byId("poId").value.trim() || null,
        supplier_id: byId("supId").value.trim() || null,
        amount,
        bank_account: byId("bankAcc").value.trim() || null,
        due_date: byId("dueDate").value || null
      })
    });
    showNotice(`${res.invoice_id}: ${res.status} — ${res.reason}`);
    await loadDashboard();
  });
});

byId("replayBtn").addEventListener("click", (e) => runWithButton(e.target, async () => {
  await callApi("/api/replay-rp1", { method: "POST" });
  showNotice("5-case replay completed.");
  await loadDashboard();
}));

byId("uploadBtn").addEventListener("click", (e) => {
  const f = byId("scanFile").files[0];
  if (!f) return showNotice("Choose an image first.", true);
  runWithButton(e.target, async () => {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("lang_hint", byId("langHint").value);
    fd.append("po_id", byId("upPoId").value.trim());
    const data = await callApi("/api/invoices/upload", { method: "POST", body: fd });
    byId("uploadMsg").textContent = `Uploaded ${data.invoice_id} → ${data.status} (${data.reason})`;
    showNotice(`Uploaded ${data.invoice_id} as ${data.status}.`);
    await loadDashboard();
  });
});

byId("pendingList").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-id]");
  if (!btn) return;
  if (!btn.dataset.sure) {
    btn.dataset.sure = "1";
    btn.textContent += " ?";
    return;
  }
  runWithButton(btn, async () => {
    await callApi(`/api/invoices/${encodeURIComponent(btn.dataset.id)}/${btn.dataset.act}`, { method: "POST" });
    showNotice(`${btn.dataset.id}: ${btn.dataset.act} saved.`);
    await loadDashboard();
  });
});

byId("saveCapBtn").addEventListener("click", (e) => runWithButton(e.target, async () => {
  const val = Number(byId("capInput").value);
  if (!(val >= 0)) return showNotice("Enter a valid weekly budget cap.", true);
  await callApi("/api/budget", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ weekly_budget_cap: val })
  });
  showNotice(`Weekly cap updated to ${formatRupees(val)}.`);
  await loadDashboard();
}));

byId("calcGrid").addEventListener("click", (e) => {
  const k = e.target.dataset.k;
  if (k) calcKey(k);
});
byId("calcClearBtn").addEventListener("click", calcClear);
byId("calcEvalBtn").addEventListener("click", calcEval);
byId("calcCopyBtn").addEventListener("click", () => {
  byId("invAmt").value = parseFloat(byId("calcDisp").value) || 0;
  showNotice("Calculator value copied to Invoice Amount.");
});

window.addEventListener("keydown", (e) => {
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (/^[0-9+\-*/.]$/.test(e.key)) calcKey(e.key);
  else if (e.key === "Enter") { e.preventDefault(); calcEval(); }
  else if (e.key === "Backspace") { calcBuf = calcBuf.slice(0, -1); calcRender(); }
  else if (e.key === "Escape") calcClear();
});

byId("langSelect").addEventListener("change", () => {
  document.querySelectorAll("[data-label]").forEach((el) => { el.textContent = t(el.dataset.label); });
  runWithButton(null, loadDashboard);
});

runWithButton(null, loadDashboard);