const byId = (id) => document.getElementById(id);

let previewUrl, thumbnailUrl,
  currentPage,
  requestNumber = 0,
  objectUrl;

function clearPage() {
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  byId("frame").removeAttribute("src");
  byId("frame").hidden = true;
}

async function loadPage(number) {
  const request = ++requestNumber;
  byId("previous").disabled = byId("next").disabled = true;
  byId("page-number").textContent = "Loading page…";
  clearPage();
  try {
    let total = 1,
      imageUrl = thumbnailUrl;
    if (!thumbnailUrl) {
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
    byId("frame").src = imageUrl;
    byId("frame").hidden = false;
    byId("frame").parentElement.scrollTop = 0;
    byId("page-number").textContent = "Page " + number + " of " + total;
    byId("previous").disabled = number === 1;
    byId("next").disabled = number === total;
  } catch {
    if (request === requestNumber)
      byId("page-number").textContent =
        "Preview unavailable. Open the PDF to view this file.";
  }
}

export function openPreview(title, url, thumbnail = null) {
  byId("preview-title").textContent = title;
  previewUrl = url;
  thumbnailUrl = thumbnail;
  byId("open-preview").hidden = !url;
  if (url) byId("open-preview").href = url;
  else byId("open-preview").removeAttribute("href");
  byId("viewer").showModal();
  loadPage(1);
}

byId("previous").onclick = () => loadPage(currentPage - 1);
byId("next").onclick = () => loadPage(currentPage + 1);
byId("viewer").onclose = () => {
  requestNumber++;
  clearPage();
};
