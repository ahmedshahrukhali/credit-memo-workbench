"""Institutional single-page Credit Officer Review Workbench UI served at /."""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Credit-Memo-Workbench | Commercial Credit Officer Review</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    body {
      background-color: #0b1220;
      color: #e2e8f0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }
    .panel {
      background: #111a2e;
      border: 1px solid #1e2d4a;
      border-radius: 0.75rem;
    }
    .badge-pass { background: rgba(16, 185, 129, 0.14); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35); }
    .badge-warning { background: rgba(245, 158, 11, 0.14); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.35); }
    .badge-breach { background: rgba(239, 68, 68, 0.14); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.35); }
    .badge-muted { background: rgba(148, 163, 184, 0.14); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.3); }
    .badge-pending { background: rgba(59, 130, 246, 0.16); color: #93c5fd; border: 1px solid rgba(59, 130, 246, 0.35); }
  </style>
</head>
<body class="min-h-screen flex flex-col">
  <header class="border-b border-slate-800 bg-[#0d1628]/95 backdrop-blur sticky top-0 z-40">
    <div class="max-w-[1600px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-lg bg-sky-700 border border-sky-500/40 flex items-center justify-center text-white font-bold text-sm">
          CM
        </div>
        <div>
          <h1 class="text-sm sm:text-base font-semibold text-white tracking-tight flex items-center gap-2">
            Credit-Memo-Workbench
            <span class="mono text-[11px] px-2 py-0.5 rounded bg-slate-800 text-sky-300 border border-slate-700">OSFI E-23</span>
          </h1>
          <p class="text-xs text-slate-400">Zero-LLM-Arithmetic Covenant Verification &amp; Credit Officer HITL Workbench</p>
        </div>
      </div>
      <div class="flex items-center gap-3 text-xs">
        <span id="health-pill" class="px-2.5 py-1 rounded badge-pass mono">Loading telemetry...</span>
        <a href="/docs" target="_blank" class="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition">API Docs</a>
      </div>
    </div>
  </header>

  <main class="max-w-[1600px] w-full mx-auto px-4 sm:px-6 py-5 grid grid-cols-1 xl:grid-cols-12 gap-5 flex-1">
    <!-- LEFT PANEL: Borrower Packages & Ingestion -->
    <section class="xl:col-span-3 space-y-4">
      <div class="panel p-4 space-y-3">
        <div class="flex items-center justify-between">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Borrower Filing Queue</h2>
          <span class="text-[11px] text-slate-400">1-Click Run</span>
        </div>
        <div id="sample-list" class="space-y-2 text-xs"></div>
      </div>

      <div class="panel p-4 space-y-3">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Upload Package (PDF / TXT)</h2>
        <form id="upload-form" class="space-y-2.5 text-xs">
          <div>
            <label class="block text-slate-400 mb-1">Borrower Name</label>
            <input id="upload-borrower" type="text" required placeholder="e.g. Huron Precision Metals Inc." class="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-slate-100" />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div>
              <label class="block text-slate-400 mb-1">Document ID</label>
              <input id="upload-doc-id" type="text" required placeholder="huron_fy2025" class="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-slate-100 mono" />
            </div>
            <div>
              <label class="block text-slate-400 mb-1">Fiscal Period</label>
              <input id="upload-period" type="text" value="FY2025" class="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-slate-100" />
            </div>
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Filing File (.pdf, .txt, .json)</label>
            <input id="upload-file" type="file" accept=".pdf,.txt,.json" required class="w-full text-slate-300 file:mr-2 file:py-1 file:px-2.5 file:rounded file:border-0 file:bg-slate-800 file:text-slate-200 hover:file:bg-slate-700" />
          </div>
          <button type="submit" class="w-full py-2 rounded bg-sky-700 hover:bg-sky-600 text-white font-medium transition">
            Ingest, Redact PII &amp; Generate Memo
          </button>
        </form>
        <div id="ingest-feedback" class="hidden text-xs p-2.5 rounded bg-slate-950 border border-slate-800 text-slate-300"></div>
      </div>

      <div class="panel p-4 space-y-2">
        <div class="flex items-center justify-between">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Privacy &amp; PII Screen</h2>
          <span id="pii-count-badge" class="mono text-xs px-2 py-0.5 rounded badge-muted">0 redacted</span>
        </div>
        <p class="text-xs text-slate-400 leading-relaxed">
          Canadian SINs, facility account IDs, phone numbers, and emails are masked before retrieval or model invocation.
        </p>
      </div>
    </section>

    <!-- CENTER PANEL: Executive Memo, Covenant Headroom & Citations -->
    <section class="xl:col-span-6 space-y-4">
      <div id="memo-empty" class="panel p-10 text-center space-y-2">
        <div class="text-sm font-semibold text-slate-200">Select a borrower filing on the left to generate a credit memo</div>
        <p class="text-xs text-slate-400">
          Every extracted financial line item is verified verbatim against source pages before deterministic covenant ratios run.
        </p>
      </div>

      <div id="memo-view" class="hidden space-y-4">
        <div class="panel p-5 space-y-3">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div class="text-[11px] uppercase tracking-wider text-sky-400 font-semibold">Executive Credit Memo Draft</div>
              <h2 id="memo-borrower" class="text-lg font-bold text-white"></h2>
              <div id="memo-meta" class="mono text-xs text-slate-400 mt-0.5"></div>
            </div>
            <span id="memo-status-badge" class="mono text-xs px-2.5 py-1 rounded badge-pending">PENDING_REVIEW</span>
          </div>
          <p id="memo-summary" class="text-sm text-slate-200 leading-relaxed bg-slate-950/70 border border-slate-800 rounded-lg p-3.5"></p>
        </div>

        <div class="panel p-5 space-y-3">
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Deterministic Covenant Headroom Table</h3>
            <span class="text-[11px] text-slate-400">Pure Python Decimal Math</span>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full text-xs text-left border-collapse">
              <thead>
                <tr class="border-b border-slate-800 text-slate-400">
                  <th class="py-2 pr-3">Covenant</th>
                  <th class="py-2 px-2 text-right">Computed</th>
                  <th class="py-2 px-2">Rule</th>
                  <th class="py-2 px-2 text-right">Headroom</th>
                  <th class="py-2 px-2">Status</th>
                  <th class="py-2 pl-2">Formula Trace</th>
                </tr>
              </thead>
              <tbody id="covenant-tbody" class="divide-y divide-slate-800/70"></tbody>
            </table>
          </div>
        </div>

        <div class="panel p-5 space-y-3">
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Extracted Financials &amp; Page Citations</h3>
            <span class="text-[11px] text-slate-400">Click any citation to inspect source</span>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full text-xs text-left border-collapse">
              <thead>
                <tr class="border-b border-slate-800 text-slate-400">
                  <th class="py-2 pr-3">Line Item</th>
                  <th class="py-2 px-2 text-right">Value</th>
                  <th class="py-2 px-2">Scale</th>
                  <th class="py-2 px-2">Status</th>
                  <th class="py-2 pl-2">Source Citation</th>
                </tr>
              </thead>
              <tbody id="metrics-tbody" class="divide-y divide-slate-800/70"></tbody>
            </table>
          </div>
          <div id="citation-inspector" class="hidden rounded-lg bg-slate-950 border border-sky-800/60 p-3.5 space-y-1.5 text-xs">
            <div class="flex items-center justify-between">
              <span id="cit-title" class="font-semibold text-sky-300"></span>
              <button onclick="document.getElementById('citation-inspector').classList.add('hidden')" class="text-slate-400 hover:text-white">Close</button>
            </div>
            <div id="cit-quote" class="mono text-emerald-300 bg-slate-900 p-2 rounded border border-slate-800"></div>
            <pre id="cit-page-text" class="text-[11px] text-slate-400 whitespace-pre-wrap max-h-36 overflow-y-auto pt-1"></pre>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="panel p-4 space-y-2">
            <h3 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Key Credit Risks</h3>
            <ul id="risks-list" class="space-y-1.5 text-xs text-slate-300 list-disc pl-4"></ul>
          </div>
          <div class="panel p-4 space-y-2">
            <h3 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Missing or Flagged Items</h3>
            <ul id="flagged-list" class="space-y-1.5 text-xs text-amber-200 list-disc pl-4"></ul>
          </div>
        </div>
      </div>
    </section>

    <!-- RIGHT PANEL: Credit Officer HITL Gate & Audit Ledger -->
    <section class="xl:col-span-3 space-y-4">
      <div class="panel p-4 space-y-3">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">Credit Officer Approval Gate</h2>
        <div class="space-y-2.5 text-xs">
          <div>
            <label class="block text-slate-400 mb-1">Credit Officer ID</label>
            <input id="reviewer-id" type="text" value="officer.chen@bank.ca" class="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-slate-100" />
          </div>
          <div>
            <label class="block text-slate-400 mb-1">Review Notes / Conditions</label>
            <textarea id="reviewer-notes" rows="3" placeholder="Document underwriting conditions or waiver rationale..." class="w-full bg-slate-950 border border-slate-700 rounded p-2 text-slate-100"></textarea>
          </div>
          <div class="grid grid-cols-3 gap-2">
            <button onclick="submitReview('APPROVED')" id="btn-approve" disabled class="py-2 rounded bg-emerald-700 hover:bg-emerald-600 disabled:opacity-40 text-white font-medium transition">Approve</button>
            <button onclick="submitReview('REVISED')" id="btn-revise" disabled class="py-2 rounded bg-amber-700 hover:bg-amber-600 disabled:opacity-40 text-white font-medium transition">Revise</button>
            <button onclick="submitReview('REJECTED')" id="btn-reject" disabled class="py-2 rounded bg-rose-700 hover:bg-rose-600 disabled:opacity-40 text-white font-medium transition">Reject</button>
          </div>
          <button onclick="exportApprovedMemo()" id="btn-export" disabled class="w-full py-2 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 border border-slate-700 text-slate-200 font-medium transition">
            Export Approved Memo (.md)
          </button>
          <div id="review-feedback" class="hidden text-xs p-2 rounded bg-slate-950 border border-slate-800 text-slate-300"></div>
        </div>
      </div>

      <div class="panel p-4 space-y-3">
        <div class="flex items-center justify-between">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">SHA-256 Audit Ledger</h2>
          <span id="chain-badge" class="mono text-[11px] px-2 py-0.5 rounded badge-pass">CHAIN VALID</span>
        </div>
        <div id="audit-list" class="space-y-2 max-h-[480px] overflow-y-auto text-[11px]"></div>
      </div>
    </section>
  </main>

  <script>
    let currentMemo = null;

    function escapeHtml(str) {
      if (str === null || str === undefined) return "";
      return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function statusBadgeClass(status) {
      if (status === "PASS" || status === "VERIFIED" || status === "APPROVED") return "badge-pass";
      if (status === "WARNING" || status === "REVISED" || status === "UNVERIFIED") return "badge-warning";
      if (status === "BREACH" || status === "REJECTED") return "badge-breach";
      if (status === "PENDING_REVIEW") return "badge-pending";
      return "badge-muted";
    }

    async function loadHealthAndSamples() {
      const [hResp, sResp] = await Promise.all([
        fetch("/health"),
        fetch("/api/v1/filings/samples"),
      ]);
      const health = await hResp.json();
      const samples = await sResp.json();

      const pill = document.getElementById("health-pill");
      pill.textContent = `${health.llm_provider} | docs:${health.ingested_documents} | chain:${health.audit_chain_valid ? "OK" : "BROKEN"}`;
      pill.className = `px-2.5 py-1 rounded mono ${health.audit_chain_valid ? "badge-pass" : "badge-breach"}`;

      const listEl = document.getElementById("sample-list");
      listEl.innerHTML = samples.map(s => `
        <div class="p-3 rounded-lg bg-slate-950/80 border border-slate-800 hover:border-sky-700/70 transition space-y-1.5">
          <div class="flex items-start justify-between gap-2">
            <div class="font-semibold text-slate-100">${escapeHtml(s.borrower_name)}</div>
            <span class="mono text-[10px] px-1.5 py-0.5 rounded badge-muted">${escapeHtml(s.fiscal_period)}</span>
          </div>
          <div class="text-[11px] text-slate-400">${escapeHtml(s.industry)} · ${s.page_count}p · ${s.pii_redactions_count} PII masked</div>
          <button onclick="generateMemo('${escapeHtml(s.doc_id)}')" class="w-full py-1.5 rounded bg-slate-800 hover:bg-sky-700 text-slate-200 hover:text-white font-medium transition">
            Run Extraction &amp; Covenant Check
          </button>
        </div>
      `).join("");
    }

    async function generateMemo(docId) {
      const resp = await fetch("/api/v1/memos/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ doc_id: docId }),
      });
      if (!resp.ok) {
        alert("Failed to generate memo: " + (await resp.text()));
        return;
      }
      const memo = await resp.json();
      renderMemo(memo);
      await Promise.all([loadAuditLog(), loadHealthAndSamples()]);
    }

    function renderMemo(memo) {
      currentMemo = memo;
      document.getElementById("memo-empty").classList.add("hidden");
      document.getElementById("memo-view").classList.remove("hidden");
      document.getElementById("citation-inspector").classList.add("hidden");

      document.getElementById("memo-borrower").textContent = memo.borrower_name;
      document.getElementById("memo-meta").textContent = `${memo.memo_id} · doc:${memo.doc_id} · ${new Date(memo.created_at).toLocaleString()}`;
      document.getElementById("memo-summary").textContent = memo.executive_summary;

      const badge = document.getElementById("memo-status-badge");
      badge.textContent = memo.review_status;
      badge.className = `mono text-xs px-2.5 py-1 rounded ${statusBadgeClass(memo.review_status)}`;

      const piiBadge = document.getElementById("pii-count-badge");
      piiBadge.textContent = `${memo.pii_redactions_count} redacted`;
      piiBadge.className = `mono text-xs px-2 py-0.5 rounded ${memo.pii_redactions_count > 0 ? "badge-pass" : "badge-muted"}`;

      const covTbody = document.getElementById("covenant-tbody");
      covTbody.innerHTML = memo.covenant_results.map(c => {
        const comp = c.computed_value !== null ? c.computed_value.toFixed(4) : "N/A";
        const hr = c.headroom !== null ? `${c.headroom.toFixed(3)} (${(c.headroom_pct * 100).toFixed(1)}%)` : "N/A";
        return `
          <tr>
            <td class="py-2 pr-3 font-medium text-slate-200">${escapeHtml(c.rule_name)}</td>
            <td class="py-2 px-2 text-right mono text-slate-100">${comp}</td>
            <td class="py-2 px-2 mono text-slate-300">${escapeHtml(c.operator)} ${c.threshold}</td>
            <td class="py-2 px-2 text-right mono text-slate-300">${hr}</td>
            <td class="py-2 px-2"><span class="mono text-[10px] px-2 py-0.5 rounded ${statusBadgeClass(c.status)}">${escapeHtml(c.status)}</span></td>
            <td class="py-2 pl-2 mono text-[11px] text-slate-400">${escapeHtml(c.formula_trace)}</td>
          </tr>
        `;
      }).join("");

      const metTbody = document.getElementById("metrics-tbody");
      metTbody.innerHTML = memo.extracted_metrics.map((m, idx) => {
        const val = m.value !== null ? m.value.toFixed(2) : "—";
        const citBtn = m.citation
          ? `<button onclick="inspectCitation(${idx})" class="mono text-[11px] px-2 py-0.5 rounded bg-slate-800 hover:bg-sky-800 text-sky-300 border border-slate-700">p.${m.citation.page_num} · View Quote</button>`
          : `<span class="text-slate-500">None</span>`;
        return `
          <tr>
            <td class="py-1.5 pr-3 mono text-slate-200">${escapeHtml(m.name)}</td>
            <td class="py-1.5 px-2 text-right mono text-slate-100">${val}</td>
            <td class="py-1.5 px-2 text-slate-400">${escapeHtml(m.currency)} ${escapeHtml(m.unit_scale)}</td>
            <td class="py-1.5 px-2"><span class="mono text-[10px] px-2 py-0.5 rounded ${statusBadgeClass(m.status)}">${escapeHtml(m.status)}</span></td>
            <td class="py-1.5 pl-2">${citBtn}</td>
          </tr>
        `;
      }).join("");

      document.getElementById("risks-list").innerHTML = memo.key_risks.map(r => `<li>${escapeHtml(r)}</li>`).join("");
      const flagged = memo.missing_or_flagged_items.length
        ? memo.missing_or_flagged_items
        : ["No missing disclosures or verification flags."];
      document.getElementById("flagged-list").innerHTML = flagged.map(f => `<li>${escapeHtml(f)}</li>`).join("");

      const isTerminal = memo.review_status === "APPROVED" || memo.review_status === "REJECTED";
      document.getElementById("btn-approve").disabled = isTerminal;
      document.getElementById("btn-revise").disabled = isTerminal;
      document.getElementById("btn-reject").disabled = isTerminal;
      document.getElementById("btn-export").disabled = memo.review_status !== "APPROVED";
    }

    async function inspectCitation(metricIdx) {
      if (!currentMemo) return;
      const metric = currentMemo.extracted_metrics[metricIdx];
      if (!metric || !metric.citation) return;
      const box = document.getElementById("citation-inspector");
      document.getElementById("cit-title").textContent = `${metric.name} — ${metric.citation.doc_id} (Page ${metric.citation.page_num})`;
      document.getElementById("cit-quote").textContent = metric.citation.quote_span;
      const resp = await fetch(`/api/v1/filings/${encodeURIComponent(metric.citation.doc_id)}/pages/${metric.citation.page_num}`);
      if (resp.ok) {
        const page = await resp.json();
        document.getElementById("cit-page-text").textContent = page.text;
      } else {
        document.getElementById("cit-page-text").textContent = "";
      }
      box.classList.remove("hidden");
    }

    async function submitReview(decision) {
      if (!currentMemo) return;
      const reviewerId = document.getElementById("reviewer-id").value.trim() || "credit.officer";
      const reviewerNotes = document.getElementById("reviewer-notes").value.trim();
      const resp = await fetch(`/api/v1/memos/${encodeURIComponent(currentMemo.memo_id)}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          decision,
          reviewer_id: reviewerId,
          reviewer_notes: reviewerNotes,
        }),
      });
      const fb = document.getElementById("review-feedback");
      if (!resp.ok) {
        fb.textContent = "Review error: " + (await resp.text());
        fb.classList.remove("hidden");
        return;
      }
      const updated = await resp.json();
      fb.textContent = `Decision '${updated.review_status}' recorded by ${updated.reviewed_by}.`;
      fb.classList.remove("hidden");
      renderMemo(updated);
      await Promise.all([loadAuditLog(), loadHealthAndSamples()]);
    }

    function exportApprovedMemo() {
      if (!currentMemo) return;
      window.open(`/api/v1/memos/${encodeURIComponent(currentMemo.memo_id)}/export`, "_blank");
    }

    async function loadAuditLog() {
      const resp = await fetch("/api/v1/audit-log");
      const data = await resp.json();
      const chainBadge = document.getElementById("chain-badge");
      chainBadge.textContent = data.chain_valid ? `CHAIN VALID (${data.total_records})` : `BROKEN AT #${data.broken_at_index}`;
      chainBadge.className = `mono text-[11px] px-2 py-0.5 rounded ${data.chain_valid ? "badge-pass" : "badge-breach"}`;

      const auditEl = document.getElementById("audit-list");
      const records = [...data.records].reverse();
      auditEl.innerHTML = records.map(r => `
        <div class="p-2.5 rounded bg-slate-950 border border-slate-800 space-y-1">
          <div class="flex items-center justify-between">
            <span class="mono font-semibold text-sky-300">${escapeHtml(r.event_type)}</span>
            <span class="mono text-slate-500">${r.latency_ms.toFixed(1)}ms</span>
          </div>
          <div class="mono text-slate-300">${escapeHtml(r.memo_id)} · ${escapeHtml(r.model_id)}</div>
          <div class="mono text-[10px] text-slate-500 truncate">sha256: ${escapeHtml(r.payload_sha256)}</div>
          <div class="mono text-[10px] text-slate-500 truncate">prev:   ${escapeHtml(r.prev_hash)}</div>
        </div>
      `).join("");
    }

    document.getElementById("upload-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileInput = document.getElementById("upload-file");
      if (!fileInput.files.length) return;
      const formData = new FormData();
      formData.append("doc_id", document.getElementById("upload-doc-id").value.trim());
      formData.append("borrower_name", document.getElementById("upload-borrower").value.trim());
      formData.append("fiscal_period", document.getElementById("upload-period").value.trim() || "FY2025");
      formData.append("file", fileInput.files[0]);

      const resp = await fetch("/api/v1/filings/upload", { method: "POST", body: formData });
      const fb = document.getElementById("ingest-feedback");
      if (!resp.ok) {
        fb.textContent = "Upload failed: " + (await resp.text());
        fb.classList.remove("hidden");
        return;
      }
      const ing = await resp.json();
      fb.textContent = `Ingested ${ing.doc_id} (${ing.page_count}p, ${ing.pii_redactions_count} PII redacted). Generating memo...`;
      fb.classList.remove("hidden");
      await generateMemo(ing.doc_id);
    });

    loadHealthAndSamples();
    loadAuditLog();
  </script>
</body>
</html>
"""
