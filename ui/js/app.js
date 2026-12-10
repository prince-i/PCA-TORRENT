(() => {
  const state = {
    snapshot: null,
    selectedHash: null,
    activeFilter: "all",
    searchQuery: "",
    sortKey: "added_time",
    sortAsc: false,
    polling: false,
    inspectorCollapsed: false,
    themes: ["dark", "light", "tactical-green"]
  };

  function apiAvailable() {
    return Boolean(window.pywebview && window.pywebview.api);
  }

  async function callApi(method, ...args) {
    if (!apiAvailable()) {
      throw new Error("Desktop bridge is not ready.");
    }
    const res = await window.pywebview.api[method](...args);
    if (!res || res.ok === false) {
      throw new Error((res && res.error) || "Operation failed.");
    }
    return res.data;
  }

  function toast(message, isError = false) {
    M.toast({
      html: escapeHtml(message),
      classes: isError ? "rounded red darken-3" : "rounded"
    });
  }

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatBytes(bytes) {
    let val = Math.max(0, Number(bytes) || 0);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return idx === 0 ? `${Math.round(val)} B` : `${val.toFixed(1)} ${units[idx]}`;
  }

  function formatSpeed(bps) {
    return `${formatBytes(bps)}/s`;
  }

  function formatEta(seconds) {
    if (seconds < 0) return "--";
    if (seconds < 60) return `${seconds}s`;
    const mins = Math.floor(seconds / 60);
    if (mins < 60) return `${mins}m ${seconds % 60}s`;
    const hrs = Math.floor(mins / 60);
    return `${hrs}h ${mins % 60}m`;
  }

  function statusChipClass(t) {
    if (t.has_error) return "chip-danger";
    if (t.paused) return "chip-muted";
    if (t.state === "Seeding" || t.state === "Completed") return "chip-success";
    if (t.state === "Downloading" || t.state === "Metadata") return "chip-info";
    return "chip-warning";
  }

  function matchesFilter(t) {
    const f = state.activeFilter;
    if (f === "downloading" && !(!t.paused && (t.state === "Downloading" || t.state === "Metadata"))) return false;
    if (f === "seeding" && !(!t.paused && t.state === "Seeding")) return false;
    if (f === "completed" && t.progress < 100) return false;
    if (f === "paused" && !t.paused) return false;
    if (f === "active" && !(t.down_rate > 0 || t.up_rate > 0)) return false;
    if (f === "errored" && !t.has_error) return false;

    if (state.searchQuery) {
      const q = state.searchQuery.toLowerCase();
      return t.name.toLowerCase().includes(q) || t.info_hash.toLowerCase().includes(q);
    }
    return true;
  }

  function sortedTorrents(list) {
    const key = state.sortKey;
    const dir = state.sortAsc ? 1 : -1;
    return [...list].sort((a, b) => {
      const av = a[key];
      const bv = b[key];
      if (typeof av === "string") return av.localeCompare(bv) * dir;
      return ((av || 0) - (bv || 0)) * dir;
    });
  }

  function formatProgress(pct) {
    if (pct > 0 && pct < 1) return `${pct.toFixed(2)}%`;
    return `${pct.toFixed(1)}%`;
  }

  function renderTorrents(snapshot) {
    const filtered = sortedTorrents(snapshot.torrents.filter(matchesFilter));
    const emptyEl = document.getElementById("empty-state");
    const tbody = document.getElementById("torrent-tbody");
    const mobileEl = document.getElementById("mobile-cards");

    if (filtered.length === 0) {
      emptyEl.classList.add("visible");
      tbody.innerHTML = "";
      mobileEl.innerHTML = "";
      return;
    }
    emptyEl.classList.remove("visible");

    const existingRows = new Map();
    tbody.querySelectorAll("tr[data-hash]").forEach((row) => {
      existingRows.set(row.dataset.hash, row);
    });

    const orderedRows = [];
    for (const t of filtered) {
      const selected = t.info_hash === state.selectedHash;
      const fillClass = t.paused ? "paused" : t.progress >= 100 ? "done" : "";
      const pctText = formatProgress(t.progress);
      let row = existingRows.get(t.info_hash);

      if (!row) {
        row = document.createElement("tr");
        row.className = "torrent-row";
        row.dataset.hash = t.info_hash;
        row.innerHTML = `
          <td class="torrent-name-cell"></td>
          <td class="right-align cell-size"></td>
          <td class="cell-progress">
            <div class="progress-track">
              <div class="progress-fill"></div>
            </div>
            <span class="progress-label"></span>
          </td>
          <td class="cell-status"><span class="chip-status"></span></td>
          <td class="right-align cell-down"></td>
          <td class="right-align cell-up"></td>
          <td class="center-align cell-peers"></td>
          <td class="right-align cell-eta"></td>
          <td class="right-align cell-ratio"></td>
        `;
      }

      row.classList.toggle("selected", selected);
      const nameCell = row.querySelector(".torrent-name-cell");
      nameCell.textContent = t.name;
      nameCell.title = t.name;
      row.querySelector(".cell-size").textContent = formatBytes(t.size);

      const fill = row.querySelector(".progress-fill");
      fill.className = `progress-fill ${fillClass}`.trim();
      fill.style.width = `${t.progress}%`;
      row.querySelector(".progress-label").textContent = pctText;

      const chip = row.querySelector(".cell-status .chip-status");
      chip.className = `chip-status ${statusChipClass(t)}`;
      chip.textContent = t.state;

      row.querySelector(".cell-down").textContent = formatSpeed(t.down_rate);
      row.querySelector(".cell-up").textContent = formatSpeed(t.up_rate);
      row.querySelector(".cell-peers").textContent = `${t.num_seeds} / ${t.num_peers}`;
      row.querySelector(".cell-eta").textContent = formatEta(t.eta);
      row.querySelector(".cell-ratio").textContent = t.ratio.toFixed(2);

      orderedRows.push(row);
    }

    const activeHashes = new Set(filtered.map((t) => t.info_hash));
    existingRows.forEach((row, hash) => {
      if (!activeHashes.has(hash)) row.remove();
    });
    orderedRows.forEach((row, idx) => {
      if (tbody.children[idx] !== row) {
        tbody.insertBefore(row, tbody.children[idx] || null);
      }
    });

    mobileEl.innerHTML = filtered
      .map((t) => {
        const selected = t.info_hash === state.selectedHash ? "selected" : "";
        const fillClass = t.paused ? "paused" : t.progress >= 100 ? "done" : "";
        return `
          <div class="mobile-card-item ${selected}" data-hash="${t.info_hash}">
            <div class="mobile-card-top">
              <span class="mobile-card-title">${escapeHtml(t.name)}</span>
              <span class="chip-status ${statusChipClass(t)}">${escapeHtml(t.state)}</span>
            </div>
            <div class="progress-track" style="width:100%">
              <div class="progress-fill ${fillClass}" style="width:${t.progress}%"></div>
            </div>
            <div class="mobile-card-grid">
              <span>Size: ${formatBytes(t.size)}</span>
              <span>Progress: ${formatProgress(t.progress)}</span>
              <span>Down: ${formatSpeed(t.down_rate)}</span>
              <span>Up: ${formatSpeed(t.up_rate)}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderChrome(snapshot) {
    const counts = snapshot.counts;
    for (const key of Object.keys(counts)) {
      const el = document.getElementById(`count-${key}`);
      if (el) el.textContent = counts[key];
    }

    const g = snapshot.global;
    document.documentElement.setAttribute("data-theme", g.theme || "dark");
    document.getElementById("sidebar-enc").textContent =
      g.encryption_policy.charAt(0).toUpperCase() + g.encryption_policy.slice(1);
    document.getElementById("sidebar-anon").textContent = g.anonymous_mode ? "On" : "Off";
    document.getElementById("sidebar-blocklist").textContent = `${g.blocklist_rules} rules`;
    document.getElementById("sidebar-disk").textContent = formatBytes(g.disk_free_bytes);

    document.getElementById("footer-dht").textContent = `DHT: ${g.dht_nodes} nodes`;
    document.getElementById("footer-down").textContent = `D: ${formatSpeed(g.down_rate)}`;
    document.getElementById("footer-up").textContent = `U: ${formatSpeed(g.up_rate)}`;
    document.getElementById("footer-totals").textContent = `Session: ${formatBytes(g.total_downloaded)} / ${formatBytes(g.total_uploaded)}`;

    const failsafeEl = document.getElementById("footer-failsafe");
    if (g.low_disk_triggered) {
      failsafeEl.classList.add("alert");
      failsafeEl.innerHTML = '<i class="material-icons tiny">warning</i><span>Low Disk Auto-Pause Active</span>';
    } else if (g.kill_switch_triggered) {
      failsafeEl.classList.add("alert");
      failsafeEl.innerHTML = '<i class="material-icons tiny">gpp_maybe</i><span>Interface Kill-Switch Tripped</span>';
    } else {
      failsafeEl.classList.remove("alert");
      failsafeEl.innerHTML = '<i class="material-icons tiny">verified_user</i><span>Fail-Safe: Armed</span>';
    }

    const logEl = document.getElementById("events-log");
    logEl.innerHTML = snapshot.events
      .map(
        (ev) =>
          `<div class="event-line ${escapeHtml(ev.level)}">[${escapeHtml(ev.timestamp)}] [${escapeHtml(ev.category)}] ${escapeHtml(ev.message)}</div>`
      )
      .join("");

    drawSpeedGraph(snapshot.speed_history || []);
  }

  function drawSpeedGraph(history) {
    const canvas = document.getElementById("speed-canvas");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(rect.width * dpr);
    canvas.height = Math.floor(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const maxVal = Math.max(
      10,
      ...history.map((p) => Math.max(p.down_kbps || 0, p.up_kbps || 0))
    );

    const drawSeries = (key, strokeColor) => {
      if (history.length < 2) return;
      ctx.beginPath();
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = 2;
      history.forEach((pt, i) => {
        const x = (i / (history.length - 1)) * (rect.width - 12) + 6;
        const y = rect.height - 10 - ((pt[key] || 0) / maxVal) * (rect.height - 24);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    };

    drawSeries("down_kbps", "#4fc3f7");
    drawSeries("up_kbps", "#81c784");
  }

  async function refreshDetails() {
    if (!state.selectedHash) {
      document.getElementById("general-content").innerHTML =
        '<div class="muted-hint">Select a torrent to inspect metadata and controls.</div>';
      document.getElementById("files-tbody").innerHTML = "";
      document.getElementById("trackers-tbody").innerHTML = "";
      document.getElementById("peers-tbody").innerHTML = "";
      return;
    }

    try {
      const details = await callApi("get_torrent_details", state.selectedHash);
      const gen = details.general;
      document.getElementById("general-content").innerHTML = `
        <div class="general-item"><div class="general-item-label">Info Hash</div><div class="general-item-val">${escapeHtml(gen.info_hash)}</div></div>
        <div class="general-item"><div class="general-item-label">Save Path</div><div class="general-item-val">${escapeHtml(gen.save_path)}</div></div>
        <div class="general-item"><div class="general-item-label">Pieces</div><div class="general-item-val">${escapeHtml(gen.pieces)} (${formatBytes(gen.piece_size)})</div></div>
        <div class="general-item"><div class="general-item-label">Sequential Mode</div><div class="general-item-val"><label><input type="checkbox" id="detail-seq-toggle" class="filled-in" ${gen.sequential ? "checked" : ""}><span>Enabled</span></label></div></div>
      `;

      const seqCheck = document.getElementById("detail-seq-toggle");
      if (seqCheck) {
        seqCheck.addEventListener("change", async () => {
          try {
            await callApi("toggle_sequential", gen.info_hash, seqCheck.checked);
            toast(`Sequential download ${seqCheck.checked ? "enabled" : "disabled"}.`);
          } catch (err) {
            toast(err.message, true);
          }
        });
      }

      document.getElementById("files-tbody").innerHTML = details.files
        .map(
          (f) => `
          <tr>
            <td>${escapeHtml(f.path)}</td>
            <td class="right-align">${formatBytes(f.size)}</td>
            <td class="right-align">${f.progress.toFixed(1)}%</td>
            <td class="right-align">
              <select class="browser-default file-prio-select" data-index="${f.index}">
                <option value="0" ${f.priority === 0 ? "selected" : ""}>Skip</option>
                <option value="1" ${f.priority === 1 ? "selected" : ""}>Low</option>
                <option value="4" ${f.priority === 4 ? "selected" : ""}>Normal</option>
                <option value="7" ${f.priority === 7 ? "selected" : ""}>High</option>
              </select>
            </td>
          </tr>
        `
        )
        .join("");

      document.querySelectorAll(".file-prio-select").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await callApi("set_file_priority", gen.info_hash, Number(sel.dataset.index), Number(sel.value));
            toast("Updated file priority.");
          } catch (err) {
            toast(err.message, true);
          }
        });
      });

      document.getElementById("trackers-tbody").innerHTML = details.trackers
        .map(
          (tr) => `
          <tr>
            <td>${escapeHtml(tr.url)}</td>
            <td class="center-align">${tr.tier}</td>
            <td class="center-align">${tr.fails}</td>
            <td>${escapeHtml(tr.message || "OK")}</td>
          </tr>
        `
        )
        .join("");

      document.getElementById("peers-tbody").innerHTML = details.peers
        .map(
          (p) => `
          <tr>
            <td>${escapeHtml(p.ip)}:${p.port}</td>
            <td>${escapeHtml(p.client)}</td>
            <td class="right-align">${p.progress.toFixed(1)}%</td>
            <td class="right-align">${formatSpeed(p.down_rate)}</td>
            <td class="right-align">${formatSpeed(p.up_rate)}</td>
          </tr>
        `
        )
        .join("");
    } catch {
      state.selectedHash = null;
    }
  }

  async function pollState() {
    if (state.polling || !apiAvailable()) return;
    state.polling = true;
    try {
      const snap = await callApi("get_state");
      state.snapshot = snap;
      renderTorrents(snap);
      renderChrome(snap);
      if (state.selectedHash) {
        await refreshDetails();
      }
    } catch {
      // IGNORE TRANSIENT POLLING ERRORS WHILE SHUTTING DOWN.
    } finally {
      state.polling = false;
    }
  }

  function bindEvents() {
    document.querySelectorAll("#filter-list .filter-item").forEach((item) => {
      item.addEventListener("click", () => {
        document.querySelectorAll("#filter-list .filter-item").forEach((n) => n.classList.remove("active"));
        item.classList.add("active");
        state.activeFilter = item.dataset.filter;
        if (state.snapshot) renderTorrents(state.snapshot);
      });
    });

    document.getElementById("search-input").addEventListener("input", (e) => {
      state.searchQuery = e.target.value.trim();
      if (state.snapshot) renderTorrents(state.snapshot);
    });

    document.querySelectorAll("#torrent-table th.sortable").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.sortKey === key) state.sortAsc = !state.sortAsc;
        else {
          state.sortKey = key;
          state.sortAsc = true;
        }
        if (state.snapshot) renderTorrents(state.snapshot);
      });
    });

    const selectTorrent = (e) => {
      const row = e.target.closest("[data-hash]");
      if (!row) return;
      state.selectedHash = row.dataset.hash;
      if (state.snapshot) renderTorrents(state.snapshot);
      refreshDetails();
    };
    document.getElementById("torrent-tbody").addEventListener("click", selectTorrent);
    document.getElementById("mobile-cards").addEventListener("click", selectTorrent);

    document.getElementById("btn-add-torrent").addEventListener("click", async () => {
      try {
        const res = await callApi("add_torrent_dialog");
        if (!res.cancelled) {
          toast("Torrent added.");
          pollState();
        }
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-magnet-browse").addEventListener("click", async () => {
      try {
        const res = await callApi("browse_directory", document.getElementById("magnet-save-path").value);
        if (res.path) {
          document.getElementById("magnet-save-path").value = res.path;
          M.updateTextFields();
        }
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-magnet-submit").addEventListener("click", async () => {
      const uri = document.getElementById("magnet-uri").value;
      const savePath = document.getElementById("magnet-save-path").value;
      const paused = document.getElementById("magnet-paused").checked;
      const sequential = document.getElementById("magnet-sequential").checked;
      try {
        await callApi("add_magnet", uri, savePath || null, paused, sequential);
        M.Modal.getInstance(document.getElementById("modal-magnet")).close();
        document.getElementById("magnet-uri").value = "";
        toast("Magnet link added.");
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-resume").addEventListener("click", async () => {
      if (!state.selectedHash) return toast("Select a torrent first.");
      try {
        await callApi("resume_torrent", state.selectedHash);
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-pause").addEventListener("click", async () => {
      if (!state.selectedHash) return toast("Select a torrent first.");
      try {
        await callApi("pause_torrent", state.selectedHash);
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-recheck").addEventListener("click", async () => {
      if (!state.selectedHash) return toast("Select a torrent first.");
      try {
        await callApi("recheck_torrent", state.selectedHash);
        toast("Hash recheck started.");
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-reannounce").addEventListener("click", async () => {
      if (!state.selectedHash) return toast("Select a torrent first.");
      try {
        await callApi("reannounce_torrent", state.selectedHash);
        toast("Reannounce requested.");
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-open-folder").addEventListener("click", async () => {
      if (!state.selectedHash || !state.snapshot) return toast("Select a torrent first.");
      const t = state.snapshot.torrents.find((item) => item.info_hash === state.selectedHash);
      if (!t) return;
      try {
        await callApi("open_folder", t.save_path);
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-remove").addEventListener("click", () => {
      if (!state.selectedHash) return toast("Select a torrent first.");
      document.getElementById("delete-files-check").checked = false;
      M.Modal.getInstance(document.getElementById("modal-delete")).open();
    });

    document.getElementById("btn-delete-confirm").addEventListener("click", async () => {
      if (!state.selectedHash) return;
      const deleteFiles = document.getElementById("delete-files-check").checked;
      try {
        await callApi("remove_torrent", state.selectedHash, deleteFiles);
        state.selectedHash = null;
        M.Modal.getInstance(document.getElementById("modal-delete")).close();
        toast("Torrent removed.");
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-resume-all").addEventListener("click", async () => {
      try {
        await callApi("resume_all");
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-pause-all").addEventListener("click", async () => {
      try {
        await callApi("pause_all");
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-toggle-inspector").addEventListener("click", () => {
      const pane = document.getElementById("inspector-pane");
      state.inspectorCollapsed = !state.inspectorCollapsed;
      pane.classList.toggle("collapsed", state.inspectorCollapsed);
    });

    document.getElementById("btn-theme-cycle").addEventListener("click", async () => {
      const current = document.documentElement.getAttribute("data-theme") || "dark";
      const next = state.themes[(state.themes.indexOf(current) + 1) % state.themes.length];
      document.documentElement.setAttribute("data-theme", next);
      try {
        await callApi("save_settings", { theme: next });
        toast(`Theme: ${next}`);
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-settings").addEventListener("click", async () => {
      try {
        const s = await callApi("get_settings");
        document.getElementById("set-download-dir").value = s.download_dir;
        document.getElementById("set-down-limit").value = s.download_limit_kbps;
        document.getElementById("set-up-limit").value = s.upload_limit_kbps;
        document.getElementById("set-max-down").value = s.max_active_downloads;
        document.getElementById("set-max-seed").value = s.max_active_seeds;
        document.getElementById("set-port").value = s.listen_port;
        document.getElementById("set-encryption").value = s.encryption_policy;
        document.getElementById("set-interface").value = s.listen_interface;
        document.getElementById("set-low-disk").value = s.low_disk_threshold_mb;
        document.getElementById("set-blocklist").value = s.ip_blocklist_path;
        document.getElementById("set-dht").checked = s.enable_dht;
        document.getElementById("set-upnp").checked = s.enable_upnp;
        document.getElementById("set-anon").checked = s.anonymous_mode;
        document.getElementById("set-killswitch").checked = s.kill_switch_enabled;
        document.getElementById("set-seq-default").checked = s.sequential_default;
        document.getElementById("set-start-paused").checked = s.start_paused;
        document.getElementById("set-theme").value = s.theme;
        M.updateTextFields();
        M.FormSelect.init(document.querySelectorAll("select"));
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-set-browse-dir").addEventListener("click", async () => {
      try {
        const res = await callApi("browse_directory", document.getElementById("set-download-dir").value);
        if (res.path) {
          document.getElementById("set-download-dir").value = res.path;
          M.updateTextFields();
        }
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-set-browse-blocklist").addEventListener("click", async () => {
      try {
        const res = await callApi("browse_blocklist");
        if (res.path) {
          document.getElementById("set-blocklist").value = res.path;
          M.updateTextFields();
        }
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("btn-settings-save").addEventListener("click", async () => {
      const patch = {
        download_dir: document.getElementById("set-download-dir").value,
        download_limit_kbps: Number(document.getElementById("set-down-limit").value),
        upload_limit_kbps: Number(document.getElementById("set-up-limit").value),
        max_active_downloads: Number(document.getElementById("set-max-down").value),
        max_active_seeds: Number(document.getElementById("set-max-seed").value),
        listen_port: Number(document.getElementById("set-port").value),
        encryption_policy: document.getElementById("set-encryption").value,
        listen_interface: document.getElementById("set-interface").value,
        low_disk_threshold_mb: Number(document.getElementById("set-low-disk").value),
        ip_blocklist_path: document.getElementById("set-blocklist").value,
        enable_dht: document.getElementById("set-dht").checked,
        enable_upnp: document.getElementById("set-upnp").checked,
        enable_natpmp: document.getElementById("set-upnp").checked,
        anonymous_mode: document.getElementById("set-anon").checked,
        kill_switch_enabled: document.getElementById("set-killswitch").checked,
        sequential_default: document.getElementById("set-seq-default").checked,
        start_paused: document.getElementById("set-start-paused").checked,
        theme: document.getElementById("set-theme").value
      };
      try {
        await callApi("save_settings", patch);
        M.Modal.getInstance(document.getElementById("modal-settings")).close();
        toast("Settings saved.");
        pollState();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "o") {
        e.preventDefault();
        document.getElementById("btn-add-torrent").click();
      } else if (e.ctrlKey && e.key.toLowerCase() === "m") {
        e.preventDefault();
        M.Modal.getInstance(document.getElementById("modal-magnet")).open();
      } else if (e.ctrlKey && e.key === ",") {
        e.preventDefault();
        document.getElementById("btn-settings").click();
        M.Modal.getInstance(document.getElementById("modal-settings")).open();
      } else if (e.key === "Delete" && state.selectedHash) {
        document.getElementById("btn-remove").click();
      }
    });
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const chunkSize = 0x8000;
    const chunks = [];
    for (let i = 0; i < bytes.length; i += chunkSize) {
      chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize)));
    }
    return btoa(chunks.join(""));
  }

  function setupDragAndDrop() {
    const dropZone = document.getElementById("transfer-pane");
    const overlay = document.getElementById("drop-overlay");
    if (!dropZone || !overlay) return;

    let dragDepth = 0;

    window.addEventListener("dragover", (e) => {
      e.preventDefault();
    });

    window.addEventListener("drop", (e) => {
      if (!dropZone.contains(e.target)) {
        e.preventDefault();
      }
    });

    dropZone.addEventListener("dragenter", (e) => {
      e.preventDefault();
      dragDepth += 1;
      overlay.classList.add("visible");
    });

    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (e.dataTransfer) {
        e.dataTransfer.dropEffect = "copy";
      }
    });

    dropZone.addEventListener("dragleave", (e) => {
      e.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        overlay.classList.remove("visible");
      }
    });

    dropZone.addEventListener("drop", async (e) => {
      e.preventDefault();
      dragDepth = 0;
      overlay.classList.remove("visible");

      const dt = e.dataTransfer;
      if (!dt) return;

      const files = Array.from(dt.files || []);
      if (files.length > 0) {
        let addedCount = 0;
        for (const file of files) {
          if (!file.name.toLowerCase().endsWith(".torrent")) {
            toast(`Skipped unsupported file: ${file.name}`, true);
            continue;
          }
          try {
            const buffer = await file.arrayBuffer();
            const b64 = arrayBufferToBase64(buffer);
            await callApi("add_torrent_bytes", file.name, b64);
            addedCount += 1;
          } catch (err) {
            toast(`${file.name}: ${err.message}`, true);
          }
        }
        if (addedCount > 0) {
          toast(`Added ${addedCount} torrent file(s).`);
          pollState();
        }
        return;
      }

      const rawText = (dt.getData("text/uri-list") || dt.getData("text/plain") || "").trim();
      if (rawText.toLowerCase().startsWith("magnet:?")) {
        try {
          await callApi("add_magnet", rawText);
          toast("Magnet link added.");
          pollState();
        } catch (err) {
          toast(err.message, true);
        }
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    M.Modal.init(document.querySelectorAll(".modal"), {
      startingTop: "6%",
      endingTop: "6%",
      preventScrolling: true,
      dismissible: true
    });
    M.Tabs.init(document.getElementById("inspector-tabs"));
    M.FormSelect.init(document.querySelectorAll("select"));
    bindEvents();
    setupDragAndDrop();

    const startPolling = async () => {
      try {
        const s = await callApi("get_settings");
        document.getElementById("magnet-save-path").value = s.download_dir;
        M.updateTextFields();
      } catch {
        // WAIT UNTIL BRIDGE IS READY.
      }
      pollState();
      setInterval(pollState, 1000);
    };

    if (apiAvailable()) {
      startPolling();
    } else {
      window.addEventListener("pywebviewready", startPolling);
    }
  });
})();
