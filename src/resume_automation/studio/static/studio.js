const $ = (id) => document.getElementById(id);
const sessionKey = "coforge.activeBatch";
const files = [];
let config,
  submissionKey,
  activeBatch,
  timer,
  sending = false;

function remember(value) {
  activeBatch = value;
  try {
    if (value) sessionStorage.setItem(sessionKey, value);
    else sessionStorage.removeItem(sessionKey);
  } catch {
    /* Conversion also works when browser storage is restricted. */
  }
}

function notice(text = "") {
  $("message").textContent = text;
  $("message").hidden = !text;
}

function icon(name, className = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  if (className) svg.setAttribute("class", className);
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function stage(index, title, intro) {
  document.querySelectorAll(".steps li").forEach((li, i) => {
    li.classList.toggle("done", i < index);
    if (i === index) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
  });
  ["upload", "processing", "results"].forEach((id, i) => {
    $(id).hidden = i !== index;
  });
  $("restart").hidden = true;
  if ($("stage-title").textContent !== title) {
    $("stage-title").textContent = title;
    $("stage-title").focus({ preventScroll: true });
  }
  $("intro").textContent = intro;
}

function count(value, label) {
  $("count-label").textContent = label;
  $("count").textContent = value + " / 5";
  document
    .querySelectorAll(".segments i")
    .forEach((segment, i) => segment.classList.toggle("on", i < value));
}

function row(name, detail) {
  const li = document.createElement("li");
  const label = document.createElement("div");
  label.className = "file-label";
  const title = document.createElement("strong");
  title.textContent = name;
  const meta = document.createElement("small");
  meta.textContent = detail;
  label.append(title, meta);
  li.append(icon("file", "file-icon"), label);
  return li;
}

function renderSelection() {
  count(files.length, "Files selected");
  $("selection").replaceChildren(
    ...files.map((file, index) => {
      const li = row(
        file.name,
        Math.max(1, Math.round(file.size / 1024)) + " KB",
      );
      const remove = document.createElement("button");
      remove.className = "remove";
      remove.setAttribute("aria-label", "Remove " + file.name);
      remove.textContent = "×";
      remove.disabled = sending;
      remove.onclick = () => {
        files.splice(index, 1);
        submissionKey = null;
        notice();
        renderSelection();
        $("choose").focus();
      };
      li.append(remove);
      return li;
    }),
  );
  $("drop").classList.toggle("compact", files.length > 0);
  $("drop").hidden = files.length === 5;
  $("choose").disabled = sending || !config;
  $("convert").hidden = !files.length;
  $("convert").disabled = sending || files.length !== 5;
  $("convert").firstChild.textContent = sending
    ? "Submitting… "
    : "Convert batch ";
}

function addFiles(list) {
  if (!config || sending || activeBatch) return;
  const added = Array.from(list);
  if (!added.length) return;
  if (added.length + files.length > 5)
    return notice(
      "A batch holds five resumes. Remove a file or select fewer files.",
    );
  for (const file of added) {
    const extension = file.name.includes(".")
      ? "." + file.name.split(".").pop().toLowerCase()
      : "";
    if (!config.extensions.includes(extension))
      return notice(file.name + " has an unsupported format.");
    if (!file.size || file.size > config.fileMB * 1048576)
      return notice(
        file.name + " must be nonempty and at most " + config.fileMB + " MB.",
      );
  }
  files.push(...added);
  submissionKey = null;
  notice();
  renderSelection();
}

$("choose").onclick = () => $("picker").click();
$("picker").onchange = () => {
  addFiles($("picker").files);
  $("picker").value = "";
};
for (const event of ["dragenter", "dragover", "dragleave", "drop"]) {
  $("drop").addEventListener(event, (e) => {
    e.preventDefault();
    $("drop").classList.toggle(
      "drag",
      event === "dragenter" || event === "dragover",
    );
    if (event === "drop") addFiles(e.dataTransfer.files);
  });
}
for (const event of ["dragover", "drop"]) {
  window.addEventListener(event, (e) => {
    if (e.dataTransfer.types.includes("Files")) e.preventDefault();
  });
}

async function api(url, options = {}) {
  const response = await fetch(url, { ...options, cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(
      data.error || "The server could not complete the request.",
    );
    error.status = response.status;
    throw error;
  }
  return data;
}

let previewUrl,
  currentPage,
  requestNumber = 0,
  objectUrl;
function clearPage() {
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  $("frame").removeAttribute("src");
  $("frame").hidden = true;
}
async function loadPage(number) {
  const request = ++requestNumber;
  $("previous").disabled = $("next").disabled = true;
  $("page-number").textContent = "Loading page…";
  clearPage();
  try {
    let total = 1,
      imageUrl = "/assets/template-page.webp";
    if (previewUrl.startsWith("/api/")) {
      const response = await fetch(
        previewUrl.replace(/\/preview$/, "/pages/" + number),
      );
      if (!response.ok) throw new Error();
      const blob = await response.blob();
      if (request !== requestNumber) return;
      total = Number(response.headers.get("X-Page-Count"));
      imageUrl = objectUrl = URL.createObjectURL(blob);
    }
    currentPage = number;
    $("frame").src = imageUrl;
    $("frame").hidden = false;
    $("frame").parentElement.scrollTop = 0;
    $("page-number").textContent = "Page " + number + " of " + total;
    $("previous").disabled = number === 1;
    $("next").disabled = number === total;
  } catch {
    if (request === requestNumber)
      $("page-number").textContent =
        "Preview unavailable. Open the PDF to view this file.";
  }
}
function preview(title, url) {
  $("preview-title").textContent = title;
  previewUrl = url;
  $("open-preview").href = url;
  $("viewer").showModal();
  loadPage(1);
}
$("previous").onclick = () => loadPage(currentPage - 1);
$("next").onclick = () => loadPage(currentPage + 1);
$("help").onclick = () => $("guide").showModal();
$("example").onclick = () =>
  preview("Coforge template preview", "/assets/template-preview.pdf");
document.querySelectorAll(".close").forEach((button) => {
  button.onclick = () => button.closest("dialog").close();
});
$("viewer").onclose = () => {
  requestNumber++;
  clearPage();
};

function showResults(data) {
  stage(
    2,
    "Your resumes are ready",
    "Preview each resume or download the complete batch.",
  );
  count(5, "Resumes converted");
  const base = "/api/batches/" + data.id;
  $("outputs").replaceChildren(
    ...data.files.map((file) => {
      const li = row(
        file.filename,
        file.review
          ? "Review source details in the preview"
          : "Coforge template",
      );
      const url = base + "/files/" + file.slot;
      const view = document.createElement("button");
      view.className = "file-action";
      view.setAttribute("aria-label", "Preview " + file.name);
      view.title = "Preview resume";
      view.append(icon("eye"));
      view.onclick = () => preview(file.name, url + "/preview");
      const download = document.createElement("a");
      download.href = url + "/download";
      download.download = file.filename;
      download.setAttribute("aria-label", "Download " + file.name);
      download.title = "Download Word document";
      download.className = "file-action";
      download.append(icon("download"));
      li.append(view, download);
      return li;
    }),
  );
  $("archive").href = base + "/archive";
}

function terminalError(message) {
  stage(1, "Batch unavailable", "Start a new batch when you are ready.");
  $("processing").hidden = true;
  $("restart").hidden = false;
  notice(message);
}

async function poll() {
  const id = activeBatch;
  if (!id) return;
  try {
    const data = await api("/api/batches/" + id);
    if (id !== activeBatch) return;
    notice();
    if (data.state === "complete") return showResults(data);
    if (data.state === "failed") return terminalError(data.error);
    stage(
      1,
      "Processing resumes",
      "You can refresh this page while your batch is running.",
    );
    count(data.completed, "Resumes converted");
    $("progress").value = data.completed;
    $("progress-label").textContent =
      data.state === "queued"
        ? "Waiting for a conversion worker…"
        : data.completed + " of 5 converted. Preparing the next document…";
    timer = setTimeout(poll, 1200);
  } catch (error) {
    if (id !== activeBatch) return;
    if (error.status === 404 || error.status === 401)
      return terminalError(error.message);
    notice("Connection interrupted. Reconnecting to your batch…");
    timer = setTimeout(poll, 3500);
  }
}

function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(
    "",
  );
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

$("convert").onclick = async () => {
  if (sending || files.length !== 5) return;
  sending = true;
  submissionKey ??= newKey();
  renderSelection();
  notice();
  const body = new FormData();
  files.forEach((file) => body.append("files", file));
  try {
    const data = await api("/api/batches", {
      method: "POST",
      headers: { "Idempotency-Key": submissionKey },
      body,
    });
    remember(data.id);
    files.length = 0;
    stage(1, "Processing resumes", "Connecting to your batch…");
    await poll();
  } catch (error) {
    notice(error.message || "Upload interrupted. Try the same batch again.");
  } finally {
    sending = false;
    if (!activeBatch) renderSelection();
  }
};

document.querySelectorAll(".restart").forEach(
  (button) =>
    (button.onclick = () => {
      clearTimeout(timer);
      remember(null);
      files.length = 0;
      submissionKey = null;
      stage(0, "Upload resumes", "Select five files to start your batch.");
      notice();
      renderSelection();
    }),
);

async function init() {
  try {
    config = await api("/api/session");
    $("limit").textContent = config.fileMB + " MB each";
    $("retention").textContent = config.retentionHours + " hours";
    $("picker").accept = config.extensions.join(",");
    renderSelection();
    try {
      activeBatch = sessionStorage.getItem(sessionKey);
    } catch {}
    if (activeBatch) {
      stage(1, "Processing resumes", "Retrieving your batch…");
      await poll();
    }
  } catch {
    notice("Could not connect to the converter. Reload the page to try again.");
  }
}
init();
