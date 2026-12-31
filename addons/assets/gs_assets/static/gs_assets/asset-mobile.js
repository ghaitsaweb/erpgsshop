(function () {
  "use strict";

  const root = document.querySelector(".gs-asset-mobile");
  if (!root) return;

  const json = (url) => fetch(url, { headers: { Accept: "application/json" } }).then((response) => {
    if (!response.ok) throw new Error("Request failed (" + response.status + ")");
    return response.json();
  });
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  }[character]));
  const message = root.querySelector("[data-mobile-message]");
  const metric = root.querySelectorAll("[data-mobile-metrics] strong");
  const assetsBox = root.querySelector("[data-mobile-assets]");
  const queueBox = root.querySelector("[data-mobile-queue]");

  function assetCard(asset) {
    return `<article class="gs-asset-mobile-card"><div class="gs-asset-mobile-card__head"><strong>${escapeHtml(asset.code)}</strong><span class="gs-asset-pill state-${escapeHtml(asset.state)}">${escapeHtml(asset.state_label)}</span></div><small>${escapeHtml(asset.name)}</small><p>${escapeHtml(asset.facility_area || "Unassigned area")} · ${escapeHtml(asset.held_by || asset.pic || "Unassigned custody")}</p><small>Serial: ${escapeHtml(asset.serial_number || "—")} · RFID: ${escapeHtml(asset.rfid || "—")}</small><a href="/app/assets/${encodeURIComponent(asset.id)}/">Open asset</a></article>`;
  }

  function queueCard(item) {
    return `<article class="gs-asset-mobile-card"><div class="gs-asset-mobile-card__head"><strong>${escapeHtml(item.code)}</strong><span class="gs-asset-pill">${escapeHtml(item.status_label || item.status)}</span></div><small>${escapeHtml(item.type_label)}</small><p>${escapeHtml(item.name || item.asset || "")}</p><small>${escapeHtml(item.date || "")}</small><a href="${escapeHtml(item.url || "#")}">Open document</a></article>`;
  }

  function loadAssets(query) {
    const url = new URL(root.dataset.assetsUrl, window.location.origin);
    if (query) url.searchParams.set("q", query);
    assetsBox.innerHTML = '<p class="gs-asset-empty">Loading assets…</p>';
    return json(url).then((payload) => {
      assetsBox.innerHTML = payload.items.length ? payload.items.map(assetCard).join("") : '<p class="gs-asset-empty">No matching assets.</p>';
    }).catch((error) => { assetsBox.innerHTML = `<p class="gs-asset-empty">${escapeHtml(error.message)}</p>`; });
  }

  json(root.dataset.summaryUrl).then((payload) => {
    [payload.total, payload.operational, payload.active - payload.unassigned, "—"].forEach((value, index) => { if (metric[index]) metric[index].textContent = value ?? 0; });
  }).catch(() => {});
  json(root.dataset.controlSummaryUrl).then((payload) => {
    if (metric[3]) metric[3].textContent = payload.open_total ?? 0;
  }).catch(() => { if (metric[3]) metric[3].textContent = "—"; });
  json(root.dataset.controlQueueUrl).then((payload) => {
    document.querySelector("[data-control-status]").textContent = `${payload.total} open`;
    queueBox.innerHTML = payload.items.length ? payload.items.map(queueCard).join("") : '<p class="gs-asset-empty">No open control documents.</p>';
  }).catch(() => { document.querySelector("[data-control-status]").textContent = "Unavailable"; queueBox.innerHTML = '<p class="gs-asset-empty">Asset Control extension is not installed.</p>'; });
  loadAssets("");
  root.querySelector("[data-refresh-assets]").addEventListener("click", () => loadAssets(""));
  root.querySelector("[data-asset-lookup]").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = new FormData(event.currentTarget).get("q").toString().trim();
    if (!query) return;
    message.textContent = "Looking up asset…";
    json(`${root.dataset.lookupUrl}?q=${encodeURIComponent(query)}`).then((payload) => {
      message.textContent = payload.count ? `${payload.count} asset match(es).` : "No asset found.";
      assetsBox.innerHTML = payload.items.length ? payload.items.map(assetCard).join("") : '<p class="gs-asset-empty">No matching assets.</p>';
    }).catch((error) => { message.textContent = error.message; });
  });
}());
