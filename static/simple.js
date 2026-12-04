"use strict";
const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const token = $('meta[name="csrf-token"]').content;
const normalize = path => path.replaceAll("\\", "/");
const basename = path => normalize(path).split("/").pop();
let state = {runs:[], documents:[], history:[]}, runId = "", selectedId = null, selectedDoc = null;
let pageNumber = 1, pageCount = 0, loadingVersion = 0, busy = false, noticeTimer;
let editorRows = [], openFolders = new Set(["input", "output"]);
const drafts = new Map();
const run = () => state.runs.find(item => item.id === runId);
const pending = () => state.documents.filter(doc => doc.exists);
function draft() {
  const key = selectedId + ":" + runId;
  if (!drafts.has(key)) drafts.set(key, {position:null, filename:selectedDoc ? basename(selectedDoc.current_path).replace(/\.pdf$/i, "") : ""});
  return drafts.get(key);
}
function toast(message, error = false) {
  $("#notice").textContent = message;
  $("#notice").className = "visible" + (error ? " error" : "");
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => $("#notice").className = "", 7000);
}
async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json", "X-CSRF-Token":token}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "처리하지 못했습니다.");
  return result;
}
async function refresh(scan = false, selectNext = false) {
  if (scan) await api("/api/scan", {});
  state = await api("/api/simple/state");
  if (!run()) runId = state.runs[0]?.id || "";
  $("#run-select").innerHTML = state.runs.length ? state.runs.map(item =>
    '<option value="' + esc(item.id) + '"' + (item.id === runId ? ' selected' : '') + '>' + esc(item.folder.slice(7)) + '</option>'
  ).join("") : '<option value="">거래처 작업을 만들어 주세요</option>';
  $("#edit-template").disabled = !run();
  $("#workspace-path").textContent = state.workspace;
  $("#queue-count").textContent = pending().length + "개 대기";
  const nextId = selectNext || !pending().some(doc => doc.id === selectedId)
    ? pending()[0]?.id ?? null : selectedId;
  renderTree();
  await selectDocument(nextId);
  if ($("#history-dialog").open) renderHistory();
}
function renderTree() {
  const children = new Map();
  for (const doc of state.documents) {
    const parts = normalize(doc.current_path).split("/");
    for (let i = 1; i < parts.length; i++) {
      const parent = parts.slice(0, i).join("/");
      const path = parts.slice(0, i + 1).join("/");
      if (!children.has(parent)) children.set(parent, new Map());
      children.get(parent).set(path, i === parts.length - 1 ? {doc,path} : {path});
    }
  }
  function tree(path) {
    return '<details class="tree" data-path="' + esc(path) + '"' + (openFolders.has(path) ? ' open' : '') + '><summary>📁 ' + esc(basename(path)) + '</summary>' +
      [...(children.get(path)?.values() || [])].map(item => item.doc
        ? '<button class="tree-file' + (item.doc.id === selectedId ? ' selected' : '') + '" data-document="' + item.doc.id + '"' + (!item.doc.exists ? ' disabled' : '') + ' title="' + esc(item.doc.current_path) + '"><span class="file-icon">PDF</span><span>' + esc(basename(item.path)) + (!item.doc.exists ? ' (파일 없음)' : '') + '</span></button>'
        : tree(item.path)).join("") + (path === "input" && !state.documents.length ? '<p class="tree-note">대기 중인 PDF가 없습니다.</p>' : '') + '</details>';
  }
  const current = run();
  const outputChildren = new Map();
  if (current) for (const row of current.rows) {
    let node = outputChildren;
    for (const part of [row.major,row.middle,row.minor].filter(Boolean)) {
      if (!node.has(part)) node.set(part, new Map());
      node = node.get(part);
    }
  }
  function outputTree(node, parent) {
    return [...node].map(([name, children]) => {
      const path = parent + "/" + name;
      return '<details class="tree" data-path="' + esc(path) + '"' + (openFolders.has(path) ? ' open' : '') + '><summary>📁 ' + esc(name) + '</summary>' + outputTree(children, path) + '</details>';
    }).join("");
  }
  // History may use either separator depending on the host OS.
  const saved = state.history.filter(h => h.action === "move" && !h.reversed && current && normalize(h.target).startsWith(current.folder + "/"));
  $("#folder-tree").innerHTML = tree("input") + '<details class="tree" data-path="output" open><summary>📁 output</summary>' +
    (current ? '<p class="tree-path">' + esc(basename(current.folder)) + '</p>' + outputTree(outputChildren, current.folder) +
      saved.map(h => '<button class="tree-file" data-document="' + h.document_id + '" title="' + esc(h.target) + '"><span class="file-icon">PDF</span><span>' + esc(basename(h.target)) + '</span></button>').join("")
      : '<p class="tree-note">거래처 작업을 만들면<br>분류 폴더가 표시됩니다.</p>') + '</details>';
  $("#folder-tree").querySelectorAll("details").forEach(node => node.addEventListener("toggle", () => {
    if (node.open) openFolders.add(node.dataset.path); else openFolders.delete(node.dataset.path);
  }));
}
async function selectDocument(id) {
  const version = ++loadingVersion;
  const changed = selectedId !== id;
  selectedId = id;
  selectedDoc = null;
  if (changed) pageNumber = 1;
  $("#filename").disabled = true;
  $("#file-save").disabled = true;
  renderTree();
  if (id === null) {
    pageCount = 0;
    $("#document-name").textContent = "PDF 미리보기";
    $("#pdf-body").innerHTML = '<div class="empty"><span class="empty-icon">PDF</span><h3>' + (state.history.length ? '대기 문서를 모두 정리했습니다' : 'input에 PDF를 넣어 주세요') + '</h3><p>PDF를 넣고 왼쪽 새로고침을 누르면<br>한 장씩 내용을 확인하며 정리할 수 있습니다.</p></div>';
    $("#filename").value = "";
    $("#original-link").hidden = true;
    renderClassification(); updateDestination(); updatePageControls();
    return;
  }
  $("#pdf-body").innerHTML = '<div class="empty"><p>PDF를 여는 중입니다…</p></div>';
  renderClassification();
  const doc = await api("/api/documents/" + id);
  if (version !== loadingVersion) return;
  selectedDoc = doc;
  pageCount = doc.pages;
  pageNumber = Math.min(pageNumber, pageCount || 1);
  $("#document-name").textContent = basename(doc.current_path);
  $("#original-link").hidden = false;
  $("#original-link").href = "/api/documents/" + id + "/original";
  $("#filename").disabled = doc.status !== "pending";
  $("#filename").value = draft().filename;
  if (pageCount) showPage();
  else $("#pdf-body").innerHTML = '<div class="empty"><h3>미리보기를 열 수 없습니다</h3><p>' + esc(doc.preview_problem) + '</p><p>원본 PDF를 확인하고 처리해 주세요.</p></div>';
  renderClassification(); updateDestination(); updatePageControls();
}
function showPage() {
  const body = $("#pdf-body");
  body.innerHTML = '<img id="pdf-image" alt="PDF 원문 ' + pageNumber + '쪽" style="width:' + Number($("#zoom").value) + '%" src="/api/documents/' + selectedId + '/page/' + pageNumber + '">';
  body.scrollTop = 0;
  $("#pdf-image").addEventListener("error", () => {
    body.innerHTML = '<div class="empty"><h3>페이지를 표시하지 못했습니다</h3><p>새로고침 후 다시 선택하거나 PDF 받기로 원본을 확인해 주세요.</p></div>';
  });
  updatePageControls();
}
function updatePageControls() {
  $("#page-label").textContent = pageCount ? pageNumber + " / " + pageCount + " 쪽" : "— / — 쪽";
  $("#page-prev").disabled = !pageCount || pageNumber <= 1;
  $("#page-next").disabled = !pageCount || pageNumber >= pageCount;
}
function renderClassification() {
  const current = run(), query = $("#classification-search").value.trim().toLocaleLowerCase();
  $("#classification-help").textContent = !current ? "상단의 새 거래처 작업에서 분류표를 먼저 만드세요." : selectedDoc?.status === "approved" ? "이미 저장한 문서입니다. 이동 기록에서 되돌릴 수 있습니다." : "한 행을 선택하면 해당 분류 폴더에 저장합니다.";
  const rows = current?.rows.filter(row => [row.major,row.middle,row.minor].join(" ").toLocaleLowerCase().includes(query)) || [];
  const position = selectedDoc ? draft().position : null;
  const enabled = selectedDoc?.status === "pending" && !busy;
  $("#classification-table").innerHTML = '<table><thead><tr><th aria-label="선택"></th><th>대분류</th><th>중분류</th><th>소분류</th></tr></thead><tbody>' +
    (rows.length ? rows.map(row => '<tr data-position="' + row.position + '"' + (row.position === position ? ' class="chosen"' : '') + '><td><input type="radio" name="classification" value="' + row.position + '" aria-label="' + esc([row.major,row.middle,row.minor].filter(Boolean).join(' / ')) + '"' + (row.position === position ? ' checked' : '') + (!enabled ? ' disabled' : '') + '></td><td>' + esc(row.major) + '</td><td>' + esc(row.middle || '—') + '</td><td>' + esc(row.minor || '—') + '</td></tr>').join("") : '<tr><td colspan="4" class="table-empty">' + (current ? '검색 결과가 없습니다.' : '거래처 작업을 먼저 만들어 주세요.') + '</td></tr>') + '</tbody></table>';
}
function updateDestination() {
  const current = run(), doc = selectedDoc, value = doc ? draft() : {};
  const row = current?.rows.find(row => row.position === value.position);
  const filename = value.filename?.trim();
  const ready = doc?.status === "pending" && current && row && filename && !busy;
  $("#file-save").disabled = !ready;
  $("#save-status").textContent = busy ? "파일을 확인하고 이동하는 중입니다…" : !doc ? "왼쪽에서 PDF를 선택하세요" : doc.status === "approved" ? "이동이 완료된 문서입니다" : !current ? "거래처 작업을 먼저 만드세요" : !row ? "1. 분류표에서 저장할 행을 선택하세요" : !filename ? "2. 저장할 파일 이름을 입력하세요" : "준비 완료 · 확인 후 저장 버튼을 누르세요";
  $("#destination").textContent = row && filename ? current.folder + "/" + [row.major,row.middle,row.minor].filter(Boolean).join("/") + "/" + filename.replace(/\.pdf$/i, "") + ".pdf" : doc?.status === "approved" ? normalize(doc.current_path) : "문서와 분류를 선택하면 저장 위치가 표시됩니다.";
}
function readSheet() {
  return [...$("#sheet-body").querySelectorAll("tr")].map(tr => Object.fromEntries(
    [...tr.querySelectorAll("input")].map(input => [input.dataset.column,input.value])
  ));
}
function renderSheet() {
  $("#sheet-body").innerHTML = editorRows.map((row,i) => '<tr><td>' + (i + 1) + '</td>' +
    ["major","middle","minor"].map((key,col) => '<td><input data-row="' + i + '" data-col="' + col + '" data-column="' + key + '" aria-label="' + (i + 1) + '행 ' + ['대분류','중분류','소분류'][col] + '" value="' + esc(row[key]) + '"></td>').join("") + '<td><button data-delete-row="' + i + '" aria-label="' + (i + 1) + '행 삭제">✕</button></td></tr>').join("");
}
async function openSetup(copy = false) {
  const current = copy ? run() : null;
  editorRows = current ? current.rows.map(({major,middle,minor}) => ({major,middle,minor})) : Array.from({length:5}, () => ({major:"",middle:"",minor:""}));
  $("#client-name").value = current?.client || "";
  $("#setup-error").textContent = "";
  renderSheet(); updateRunPreview();
  $("#setup-dialog").showModal();
  $("#client-name").focus();
  const templates = await api("/api/simple/templates");
  $("#template-source").innerHTML = '<option value="">직접 입력</option>' + templates.folders.map(name => '<option value="' + esc(name) + '">' + esc(name) + '</option>').join("");
}
function updateRunPreview() {
  $("#run-preview").textContent = "output / " + ($("#client-name").value || "거래처명") + "_YYYYMMDD_HHMMSS / 대분류 / 중분류 / 소분류";
}
function renderHistory() {
  const latest = new Map();
  state.history.forEach(h => {if (!latest.has(h.document_id)) latest.set(h.document_id,h.id);});
  $("#history-list").innerHTML = state.history.length ? state.history.map(h => '<div class="history-item"><div><span class="history-date">' + esc(new Date(h.created_at).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"})) + '</span><strong>' + (h.action === "undo" ? '↩ 되돌림 · ' : '이동 · ') + esc(basename(h.target)) + '</strong><p>' + esc(normalize(h.source)) + '<br>→ ' + esc(normalize(h.target)) + '</p>' + (h.cleanup_pending ? '<p class="inline-error">원본 정리가 대기 중입니다.</p>' : '') + '</div>' + (h.action === "move" && !h.reversed && latest.get(h.document_id) === h.id ? '<button data-undo="' + h.id + '">되돌리기</button>' : '<span class="hint">' + (h.reversed ? '되돌림 완료' : '기록') + '</span>') + '</div>').join("") : '<div class="empty"><h3>아직 이동한 문서가 없습니다</h3><p>저장한 문서의 위치와 이름을 여기에서 확인할 수 있습니다.</p></div>';
}
function action(fn) { return async event => {try {await fn(event);} catch (error) {toast(error.message,true);}}; }
$("#setup-open").addEventListener("click", action(() => openSetup()));
$("#edit-template").addEventListener("click", action(() => openSetup(true)));
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => document.getElementById(button.dataset.close).close()));
$("#refresh").addEventListener("click", action(async () => {
  $("#refresh").disabled = true;
  try {await refresh(true); toast("input 폴더를 새로 확인했습니다.");} finally {$("#refresh").disabled = false;}
}));
$("#run-select").addEventListener("change", () => {runId = $("#run-select").value; renderTree(); renderClassification(); if (selectedDoc) $("#filename").value = draft().filename; updateDestination();});
$("#folder-tree").addEventListener("click", action(async event => {
  const button = event.target.closest("[data-document]");
  if (button && !busy) await selectDocument(Number(button.dataset.document));
}));
$("#page-prev").addEventListener("click", () => {if (pageNumber > 1) {pageNumber--; showPage();}});
$("#page-next").addEventListener("click", () => {if (pageNumber < pageCount) {pageNumber++; showPage();}});
$("#zoom").addEventListener("change", () => {if ($("#pdf-image")) $("#pdf-image").style.width = Number($("#zoom").value) + "%";});
$("#classification-search").addEventListener("input", renderClassification);
$("#classification-table").addEventListener("click", event => {
  const row = event.target.closest("tr[data-position]");
  if (!row || selectedDoc?.status !== "pending" || busy) return;
  draft().position = Number(row.dataset.position);
  renderClassification(); updateDestination();
});
$("#classification-table").addEventListener("change", event => {
  if (event.target.matches('input[name="classification"]') && selectedDoc?.status === "pending") {
    draft().position = Number(event.target.value); renderClassification(); updateDestination();
  }
});
$("#filename").addEventListener("input", () => {if (selectedDoc) {draft().filename = $("#filename").value; updateDestination();}});
$("#file-save").addEventListener("click", action(async () => {
  if (busy || $("#file-save").disabled) return;
  const doc = selectedDoc, current = run(), value = {...draft()};
  busy = true; updateDestination();
  $("#filename").disabled = true; $("#run-select").disabled = true;
  try {
    const result = await api("/api/simple/documents/" + doc.id + "/file", {run_id:current.id,position:value.position,filename:value.filename,revision:doc.revision});
    toast(result.warning || "저장 완료: " + result.filename + (result.renamed_for_collision ? " · 중복 이름에 번호를 붙였습니다." : ""));
    await refresh(false, true);
  } finally {
    busy = false; $("#run-select").disabled = false; $("#filename").disabled = selectedDoc?.status !== "pending";
    renderClassification(); updateDestination();
  }
}));
$("#client-name").addEventListener("input", updateRunPreview);
$("#add-row").addEventListener("click", () => {
  editorRows = readSheet();
  if (editorRows.length >= 500) return toast("분류표는 500행까지 입력할 수 있습니다.",true);
  editorRows.push({major:"",middle:"",minor:""}); renderSheet();
  $("#sheet-body").lastElementChild.querySelector("input").focus();
});
$("#sheet-body").addEventListener("click", event => {
  const button = event.target.closest("[data-delete-row]");
  if (!button) return;
  editorRows = readSheet(); editorRows.splice(Number(button.dataset.deleteRow),1);
  if (!editorRows.length) editorRows.push({major:"",middle:"",minor:""});
  renderSheet();
});
$("#sheet-body").addEventListener("paste", event => {
  if (!event.target.matches("input")) return;
  const text = event.clipboardData.getData("text/plain");
  if (!/[\t\r\n]/.test(text)) return;
  event.preventDefault();
  const lines = text.replaceAll("\r", "").split("\n");
  while (lines.length && !lines.at(-1)) lines.pop();
  const row = Number(event.target.dataset.row), col = Number(event.target.dataset.col);
  if (row + lines.length > 500 || lines.some(line => line.split("\t").length + col > 3)) return toast("대분류·중분류·소분류 3개 열, 최대 500행을 붙여넣으세요.",true);
  editorRows = readSheet();
  for (let i=0;i<lines.length;i++) {
    while (editorRows.length <= row+i) editorRows.push({major:"",middle:"",minor:""});
    lines[i].split("\t").forEach((value,j) => editorRows[row+i][["major","middle","minor"][col+j]] = value);
  }
  renderSheet(); $("#sheet-body").querySelector('[data-row="'+row+'"][data-col="'+col+'"]').focus();
});
$("#sheet-body").addEventListener("keydown", event => {
  if (!event.target.matches("input") || !["Enter","ArrowDown","ArrowUp"].includes(event.key)) return;
  const next = Number(event.target.dataset.row) + (event.key === "ArrowUp" ? -1 : 1);
  const target = $("#sheet-body").querySelector('[data-row="'+next+'"][data-col="'+event.target.dataset.col+'"]');
  if (target) {event.preventDefault(); target.focus();}
});
$("#template-source").addEventListener("change", action(async () => {
  const folder = $("#template-source").value;
  if (!folder) return;
  const result = await api("/api/simple/templates?folder=" + encodeURIComponent(folder));
  if (!result.rows.length) return toast("하위 분류 폴더가 없습니다. 직접 입력하세요.",true);
  editorRows = result.rows; renderSheet();
}));
$("#create-run").addEventListener("click", async () => {
  $("#setup-error").textContent = ""; $("#create-run").disabled = true;
  try {
    const rows = readSheet().filter(row => Object.values(row).some(Boolean));
    const result = await api("/api/simple/runs", {client:$("#client-name").value, rows});
    runId = result.id;
    $("#setup-dialog").close();
    $("#classification-search").value = "";
    await refresh(); toast("거래처 작업 폴더를 만들었습니다.");
  } catch (error) {$("#setup-error").textContent = error.message;}
  finally {$("#create-run").disabled = false;}
});
$("#history-open").addEventListener("click", action(async () => {
  $("#history-error").textContent = ""; renderHistory(); $("#history-dialog").showModal();
}));
$("#history-list").addEventListener("click", async event => {
  const button = event.target.closest("[data-undo]");
  if (!button) return;
  button.disabled = true; $("#history-error").textContent = "";
  try {await api("/api/history/" + button.dataset.undo + "/undo", {}); await refresh(); toast("원래 위치와 파일 이름으로 되돌렸습니다.");}
  catch (error) {$("#history-error").textContent = error.message;button.disabled = false;}
});
$("#recover").addEventListener("click", action(async () => {
  const result = await api("/api/recover", {});
  if (result.errors?.length) $("#history-error").textContent = result.errors.join("\n");
  await refresh();
}));
refresh(true).then(() => {if (!state.runs.length) return openSetup();}).catch(error => toast(error.message,true));
