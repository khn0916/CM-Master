const main = document.querySelector("#content");
const token = document.querySelector('meta[name="csrf-token"]').content;
let state, selectedId, selectedDoc, pageNumber = 1, folderPath = "", noticeTimer, refreshVersion = 0;
const drafts = new Map();
const automaticFiling = new Map();
const openInputFolders = new Set(["input"]);
let scannedInbox = false;
let inboxOrder = [];
let inboxRoot;
let inputTreeWidth;
let zoom = 100;
const pathLabel = path => path.replaceAll("/", "\\");
const normalizedPath = path => path.replaceAll("\\", "/");
function outputLabel(path) {
  const relative = normalizedPath(path);
  const base = normalizedPath(state.output_base);
  if ((relative === "output" || relative.startsWith("output/")) &&
      base !== normalizedPath(state.workspace) + "/output") {
    return pathLabel(base.replace(/\/$/, "") + relative.slice("output".length));
  }
  return pathLabel(relative);
}
const fileName = path => normalizedPath(path).split("/").pop();
const fileOrder = new Intl.Collator("ko", {numeric:true, sensitivity:"base"});
function draftFor(doc) {
  if (!drafts.has(doc.id) || (doc.status === 'approved' && drafts.get(doc.id).revision !== doc.revision)) {
    drafts.set(doc.id, {revision:doc.revision, group:doc.final_group || "", code:doc.final_code || "",
      filename:fileName(doc.current_path)});
  }
  drafts.get(doc.id).revision=doc.revision;
  return drafts.get(doc.id);
}
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const tab = () => location.hash.slice(1) || "inbox";
const statuses = {pending:"승인 대기",reading:"문자 읽는 중",approved:"이동 완료"};
function toast(text, error = false) {
  const node = document.querySelector("#notice");
  node.textContent = text; node.className = "visible" + (error ? " error" : "");
  clearTimeout(noticeTimer); noticeTimer = setTimeout(() => node.className = "", 6500);
}
async function api(path, data) {
  const options = data instanceof FormData
    ? {method:"POST", headers:{"X-CSRF-Token":token}, body:data}
    : data === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":token},body:JSON.stringify(data)};
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "처리하지 못했습니다.");
  return result;
}
function options(code) {
  return '<option value="">분류를 선택하세요</option>' + state.catalog.map(r =>
    '<option value="' + esc(r.code) + '"' + (r.code === code ? " selected" : "") + '>' + esc(r.code + " · " + r.name) + '</option>').join("");
}
function groupName(id) {
  return state.groups.find(r => r.id === id)?.name || "직접 확인 필요";
}
function groupOptions(id) {
  return '<option value="">저장할 폴더를 선택하세요</option>' +
    [...state.groups].sort((a,b) => fileOrder.compare(a.folder,b.folder)).map(r =>
      '<option value="' + esc(r.id) + '"' + (r.id === id ? " selected" : "") + '>' +
      esc(pathLabel(r.folder) + " · " + r.name) + '</option>').join("");
}
function detailOptions(groupId, code) {
  return '<option value="">세부분류 생략</option>' + state.catalog.filter(r => r.group_id === groupId).map(r =>
    '<option value="' + esc(r.code) + '"' + (r.code === code ? " selected" : "") + '>' + esc(r.code + " · " + r.name) + '</option>').join("");
}
function category(code) {
  const r = state.catalog.find(r => r.code === code);
  return r ? r.code + " · " + r.name : "직접 확인 필요";
}
const button = (action, text, primary = false, attrs = "") => '<button data-action="' + action + '" class="' + (primary ? "primary" : "") + '" ' + attrs + '>' + text + '</button>';
const panel = (title, content) => '<section class="panel"><h2>' + title + '</h2>' + content + '</section>';
const field = (label, content) => '<label class="field">' + label + content + '</label>';
const input = (name, value = "", placeholder = "") => '<input name="' + name + '" value="' + esc(value) + '" placeholder="' + esc(placeholder) + '">';
const empty = (title, content) => '<div class="empty"><h2>' + title + '</h2><p>' + content + '</p></div>';
const header = (title, text, action = "") => '<div class="page-head"><div><h1>' + title + '</h1><p>' + text + '</p></div>' + action + '</div>';
async function refresh() {
  const version = ++refreshVersion;
  if (tab() === "inbox" && !scannedInbox) {
    scannedInbox = true;
    try { await api("/api/scan", {}); }
    catch (error) { scannedInbox = false; toast(error.message, true); }
  }
  const nextState = await api("/api/state");
  if (version !== refreshVersion) return;
  state = nextState;
  for (const [id, workspace] of automaticFiling) {
    if (workspace !== state.workspace) continue;
    const doc = state.documents.find(item => item.id === id);
    if (!doc || doc.status === "reading") continue;
    automaticFiling.delete(id);
    if (doc.status === "approved") {
      drafts.delete(id);
      toast(doc.error || "자동 이동 완료: " + pathLabel(normalizedPath(doc.current_path)));
    } else {
      toast(doc.reason || doc.error || "자동 이동하지 않았습니다. 문서를 확인하세요.", true);
    }
  }
  document.querySelector("#workspace").textContent = state.workspace;
  document.querySelector("#pending-count").textContent = state.documents.filter(d => d.status !== "approved").length;
  document.querySelectorAll("nav a").forEach(n => n.classList.toggle("active", n.dataset.tab === tab()));
  if (tab() === "inbox") await inbox();
  else if (tab() === "history") history();
  else if (tab() === "learning") learning();
  else if (tab() === "settings") settings();
  else if (tab().startsWith("document/")) {
    selectedId = Number(tab().split("/")[1]);
    main.innerHTML = header("문서 확인","저장된 문서 원문과 분류를 확인합니다.") +
      '<section class="panel review-card" id="review"></section>';
    await review();
  } else await folders();
}
async function inbox() {
  const version = refreshVersion;
  const {entries, root, error} = await api("/api/inbox");
  if (version !== refreshVersion || tab() !== "inbox") return;
  if (inboxRoot !== root) {
    openInputFolders.clear();
    openInputFolders.add(root);
    inboxRoot = root;
  }
  const children = new Map();
  const byPath = new Map(state.documents.filter(d => d.status !== "approved")
    .map(d => [normalizedPath(d.current_path), d]));
  for (const entry of entries) {
    const parent = entry.path.slice(0, entry.path.lastIndexOf("/"));
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(entry);
  }
  for (const list of children.values()) {
    list.sort((a,b) => Number(b.folder) - Number(a.folder) || fileOrder.compare(a.path,b.path));
  }
  const pending = [];
  function orderFiles(folder) {
    for (const entry of children.get(folder) || []) {
      if (entry.folder) orderFiles(entry.path);
      else if (byPath.has(entry.path)) pending.push(byPath.get(entry.path));
    }
  }
  orderFiles(root);
  const unreadable = pending.filter(doc => doc.read_problem);
  const ready = pending.filter(doc => !doc.read_problem);
  const queue = [...ready, ...unreadable];
  inboxOrder = queue.map(doc => doc.id);
  const selected = queue.find(d => d.id === selectedId) || queue[0];
  if (selected?.id !== selectedId || (selected && !main.querySelector(".input-tree"))) {
    pageNumber = 1;
    const parts = selected ? normalizedPath(selected.current_path).split("/").slice(0, -1) : [];
    parts.forEach((_, i) => openInputFolders.add(parts.slice(0, i + 1).join("/")));
  }
  selectedId = selected?.id;
  document.querySelector("#pending-count").textContent = pending.length;
  function fileButton(path, doc, description) {
    const active = !!doc && doc.id === selectedId;
    return '<button class="tree-file' + (active ? ' selected' : '') + '" title="' +
      esc(description) + '"' +
      (doc ? ' data-action="select" data-id="' + doc.id + '" aria-pressed="' + active + '"' : ' disabled') +
      '><span class="pdf-icon" aria-hidden="true">PDF</span><span class="tree-label">' +
      esc(fileName(path)) + '</span></button>';
  }
  function tree(folder) {
    return '<details data-folder="' + esc(folder) + '"' + (openInputFolders.has(folder) ? " open" : "") +
      '><summary title="' + esc(pathLabel(folder)) + '"><span class="folder-icon" aria-hidden="true"></span>' +
      '<span class="tree-label">' + esc(fileName(folder)) + '</span></summary><div class="tree-children">' +
      (children.get(folder) || []).map(entry => {
        if (entry.folder) return tree(entry.path);
        const doc = byPath.get(entry.path);
        return doc?.read_problem ? "" :
          fileButton(entry.path, doc, doc ? pathLabel(entry.path) : "중복 또는 아직 등록되지 않은 PDF");
      }).join("") + '</div></details>';
  }
  main.innerHTML = '<section class="explorer" aria-label="새 스캔 문서"><div class="explorer-body">' +
    '<aside id="input-tree" class="input-tree" aria-label="입력 폴더"><div class="pane-title">폴더 및 PDF' +
    '<button type="button" class="refresh-icon" data-action="scan" aria-label="새로고침" title="새로고침">↻</button></div>' +
    '<div class="tree-scroll">' + tree(root) + '</div>' +
    '<section class="unreadable-pane" aria-labelledby="unreadable-title">' +
    '<h2 id="unreadable-title">인식 불가 <span>' + unreadable.length + '</span></h2>' +
    (unreadable.length ? '<div class="unreadable-list">' + unreadable.map(doc =>
      fileButton(doc.current_path, doc, pathLabel(normalizedPath(doc.current_path)) + "\n" + doc.read_problem)).join("") + '</div>' :
      '<p>확인할 파일 없음</p>') + '</section><div class="tree-status">' +
    entries.filter(entry => !entry.folder).length + '개 PDF</div></aside>' +
    '<div class="tree-divider" role="separator" aria-label="폴더 목록 너비" aria-orientation="vertical" aria-controls="input-tree" tabindex="0"></div>' +
    '<section class="review-card" id="review">' + (!selected ?
      empty("미리 볼 PDF가 없습니다", esc(error || "스캔 수신 폴더에 PDF를 넣고 새로고침을 누르세요.")) : '') +
    '</section></div></section>';
  setupTreeDivider();
  main.querySelectorAll(".input-tree details").forEach(node => {
    node.addEventListener("toggle", () => {
      if (!node.isConnected) return;
      if (node.open) openInputFolders.add(node.dataset.folder);
      else openInputFolders.delete(node.dataset.folder);
    });
  });
  if (selected) await review();
}

function setupTreeDivider() {
  const layout = main.querySelector(".explorer-body");
  const tree = layout.querySelector(".input-tree");
  const divider = layout.querySelector(".tree-divider");
  const minWidth = 15, maxWidth = 40;
  let drag;

  function currentWidth() {
    return tree.offsetWidth / layout.clientWidth * 100;
  }
  function describeWidth(width) {
    divider.setAttribute("aria-valuenow", String(Math.round(width)));
    divider.setAttribute("aria-valuetext", Math.round(width) + "%");
  }
  function resize(width) {
    inputTreeWidth = Math.max(minWidth, Math.min(maxWidth, width));
    layout.style.setProperty("--input-tree-width", inputTreeWidth + "%");
    describeWidth(inputTreeWidth);
  }

  divider.setAttribute("aria-valuemin", String(minWidth));
  divider.setAttribute("aria-valuemax", String(maxWidth));
  if (inputTreeWidth !== undefined) resize(inputTreeWidth);
  else describeWidth(Math.min(maxWidth, currentWidth()));
  divider.addEventListener("focus", () => describeWidth(currentWidth()));
  divider.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    divider.focus({preventScroll:true});
    drag = {id:event.pointerId, x:event.clientX, width:currentWidth()};
    divider.setPointerCapture(event.pointerId);
    divider.classList.add("dragging");
  });
  divider.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    resize(drag.width + (event.clientX - drag.x) / layout.clientWidth * 100);
  });
  divider.addEventListener("lostpointercapture", () => {
    drag = undefined;
    divider.classList.remove("dragging");
  });
  divider.addEventListener("keydown", event => {
    const direction = {"ArrowLeft":-2, "ArrowRight":2}[event.key];
    if (!direction) return;
    event.preventDefault();
    resize(currentWidth() + direction);
  });
}
function info(row) {
  return field("이동할 폴더",'<div class="path">' + esc(row ? outputLabel(row.folder) : "분류 선택 후 표시됩니다.") + '</div>') +
    '<p class="muted">보관 BOX ' + esc(row?.box || "—") + ' · 관리자 ' + esc(row?.manager || "—") + '</p>';
}
async function review() {
  const id = selectedId;
  const d = await api("/api/documents/" + id);
  if (id !== selectedId || (!tab().startsWith("document/") && tab() !== "inbox") || !document.querySelector("#review")) return;
  const workflowScroll = selectedDoc?.id === id ? document.querySelector(".inspection")?.scrollTop : 0;
  selectedDoc = d;
  pageNumber = Math.min(pageNumber, Math.max(1, d.pages || 1));
  const draft = draftFor(d), approved = d.status === "approved";
  const row = state.groups.find(r => r.id === draft.group);
  const download = '<a class="button" href="/api/documents/' + d.id + '/original">원본 PDF 받기</a>';
  document.querySelector("#review").innerHTML =
    '<div class="review-top"><h2>' + esc(pathLabel(normalizedPath(d.current_path))) + '</h2></div>' +
    '<div class="review-columns"><section class="pdf-view" aria-label="PDF 미리보기">' +
    (d.pages ? '<div class="pdf-scroll"><img id="pdf-image" style="width:' + zoom + '%" src="/api/documents/' + d.id + '/page/' + pageNumber + '" alt="PDF 원문 ' + pageNumber + '쪽"></div>' +
    '<p id="pdf-error" role="status"></p><div class="page-nav">' +
    button("page-prev","이전 쪽",false,pageNumber === 1 ? "disabled" : "") +
    '<span>' + pageNumber + ' / ' + d.pages + '쪽</span>' + button("page-next","다음 쪽",false,pageNumber >= d.pages ? "disabled" : "") +
    '<label class="zoom-label">확대 <select id="pdf-zoom">' + [100,125,150,200].map(z => '<option value="' + z + '"' + (zoom === z ? ' selected' : '') + '>' + z + '%</option>').join('') + '</select></label></div>' :
      empty("미리보기를 열 수 없습니다", esc(d.preview_problem))) +
    '<div class="actions" id="original-access"' + (d.read_problem || !d.pages ? '' : ' hidden') + '>' + download + '</div></section>' +
    '<section class="inspection" aria-label="문서 정리" tabindex="0">' +
    (d.read_problem ? '<div class="info warning"><strong>인식 불가</strong><p>' + esc(d.read_problem) + '</p></div>' :
      d.error ? '<div class="info warning">' + esc(d.error) + '</div>' : '') +
    (approved ? '<div class="info">저장 위치<br>' + esc(d.current_path) + '</div><p>관리 묶음: ' + esc(groupName(d.final_group)) + '</p><p class="muted">수정하려면 이동 기록에서 되돌린 뒤 다시 처리하세요.</p><a class="button" href="#history">이동 기록 열기</a>' :
    '<section class="workflow-stage"><h3>1. 저장 폴더 선택</h3>' +
    '<div class="info"><strong>폴더 추천</strong><p>' +
    esc(d.reason || '파일명에 등록된 코드가 있으면 추천합니다. 본문도 확인하려면 문자를 읽으세요.') +
    '</p><div class="actions">' +
    (d.suggestion_group ? button('use-suggestion','추천 폴더 선택') : '') +
    button('read', d.status === 'reading' ? '문자 읽는 중…' : '앞 3쪽 문자 읽기', false, d.status === 'reading' || !d.pages ? 'disabled' : '') +
    button('auto-file', '전체 읽고 자동 이동', true, d.status === 'reading' || !d.pages ? 'disabled' : '') +
    '</div><p class="muted">자동 이동은 앞에서 끝까지 읽고 등록된 분류코드가 하나로 확인될 때 실행됩니다.</p>' +
    (d.suggestion_group ? '<p class="path">' +
      esc(outputLabel(state.groups.find(item => item.id === d.suggestion_group)?.folder || "")) + '</p>' : '') + '</div>' +
    field('저장 폴더','<select id="final-group">' + groupOptions(draft.group) + '</select>') +
    '<details><summary>기존 분류번호 참고 (선택)</summary>' + field('세부분류','<select id="final-code">' + detailOptions(draft.group,draft.code) + '</select>') + '<p id="legacy-info" class="muted"></p></details>' +
    '<div id="classification-info">' + info(row) + '</div></section>' +
    '<section class="workflow-stage"><h3>2. 파일 이름 입력</h3>' +
    field('파일 이름','<input id="filename" value="' + esc(draft.filename) + '" autocomplete="off" spellcheck="false">') +
    button('original-name','원래 이름 사용') +
    '<p class="muted">.pdf는 자동으로 붙습니다. 같은 이름이 있으면 번호를 붙여 보존합니다.</p></section>' +
    '<section class="workflow-stage"><h3>3. 확인하고 이동</h3><dl class="move-summary"><dt>저장할 파일</dt><dd id="destination-preview"></dd></dl>' +
    '<div class="approval">' + button('approve','승인하고 이동 · 다음 문서',true) + '</div></section>' +
    (d.text ? '<details class="future-tools"><summary>읽어낸 문자 보기</summary>' +
      field('인식한 문자','<textarea readonly rows="5">' + esc(d.text) + '</textarea>') + '</details>' : '')) + '</section></div>';
  document.querySelector(".inspection").scrollTop = workflowScroll || 0;
  if (!approved) {
    const group = document.querySelector('#final-group');
    const code = document.querySelector('#final-code');
    const name = document.querySelector("#filename");
    function updateDestination() {
      const folder = state.groups.find(item => item.id === draft.group)?.folder;
      const entered = draft.filename.trim();
      const filename = entered.toLowerCase().endsWith(".pdf") ? entered : entered + ".pdf";
      document.querySelector("#destination-preview").textContent = folder && entered
        ? outputLabel(folder + "/" + filename) : "저장 폴더와 파일 이름을 확인하세요.";
      document.querySelector('[data-action="approve"]').disabled = !folder || !entered || d.status === "reading";
    }
    function showLegacy() {
      const legacy=state.catalog.find(r => r.code === draft.code);
      document.querySelector('#legacy-info').textContent=legacy ? '기존표 BOX ' + (legacy.box || '—') + ' · 관리자 ' + (legacy.manager || '—') : '세부분류는 생략해도 됩니다.';
    }
    group.addEventListener('change', () => {
      draft.group=group.value; draft.code='';
      code.innerHTML=detailOptions(draft.group,'');
      document.querySelector('#classification-info').innerHTML=info(state.groups.find(r => r.id === draft.group));
      showLegacy();
      updateDestination();
    });
    code.addEventListener('change', () => {draft.code=code.value;showLegacy();});
    name.addEventListener('input', () => { draft.filename = name.value; updateDestination(); });
    updateDestination();
    showLegacy();
  }
  document.querySelector('#pdf-zoom')?.addEventListener('change',e => {
    zoom=Number(e.target.value); document.querySelector('#pdf-image').style.width=zoom+'%';
  });
  document.querySelector('#pdf-image')?.addEventListener('error', () => {
    document.querySelector('#pdf-error').textContent='PDF 페이지를 열지 못했습니다. 파일 상태를 확인하세요.';
    document.querySelector('#original-access').hidden = false;
  });
}

function history() {
  main.innerHTML = header("이동 기록","변경 전후 파일 이름·폴더와 승인한 분류를 확인합니다.",button("recover","미완료 이동 복구")) +
    '<p class="info">해당 문서의 마지막 이동을 되돌릴 수 있습니다. 이전 위치에 파일이 있으면 보존하고 중단합니다.</p>' +
    (state.history.length ? panel("승인 및 이동 내역",state.history.map(h =>
      '<article class="history-item"><time>' + esc(new Date(h.created_at).toLocaleString("ko-KR")) + '</time><h3>' + esc(h.target.replaceAll('\\','/').split('/').pop()) +
      '</h3><p>' + (h.action === "undo" ? "되돌림" : "승인 이동") + ' · ' + esc(groupName(h.group_id)) + '</p><p>이전 위치　' + esc(h.source) +
      '<br>현재 위치　' + esc(h.target) + '</p><div class="actions"><span class="status">' +
      (h.cleanup_pending ? "원본 정리 대기" : "처리 완료") + '</span>' +
      (h.action === "move" && !h.reversed ? button("undo","이동 되돌리기",false,'data-id="' + h.id + '"') : "") + '</div></article>').join("")) :
      empty("이동 기록이 없습니다","새 문서를 승인하면 이동 전후 위치가 기록됩니다."));
}
async function folders() {
  const path = folderPath;
  const [result, plan] = await Promise.all([api("/api/folders?path=" + encodeURIComponent(path)),api("/api/folder-plan")]);
  if (path !== folderPath || tab() !== "folders") return;
  main.innerHTML = header("작업 폴더","기존 분류 규칙대로 폴더를 만들고 저장 위치를 관리합니다.",button("create-folders","분류 폴더 모두 만들기",true)) +
    panel("현장 분류코드", '<p class="muted">[대분류]{중분류}(소분류) 또는 회사에서 쓰는 코드(예: 품질, A-1-2, 1)를 등록하세요. 같은 코드를 다시 저장하면 연결할 폴더가 바뀝니다.</p>' +
      '<form id="rule-form">' +
      field("분류코드", '<input name="code" placeholder="[A]{02}(철근)" required>') +
      field("저장 폴더", '<input name="folder" list="known-folders" placeholder="output/품질/자재승인" required>') +
      '<button class="primary">코드 저장</button></form>' +
      (state.rules.length ? '<div class="rows">' + state.rules.map(rule => {
        const group = state.groups.find(item => item.id === rule.group_id);
        return '<div class="folder-row"><span>' + esc(rule.code) + '<br>' + esc(pathLabel(group?.folder || "")) + '</span>' +
          button("remove-rule", "연결 삭제", false, 'data-code="' + esc(rule.code) + '"') + '</div>';
      }).join("") + '</div>' : '')) +
    panel("회사 분류표 불러오기",
      '<p class="muted">코드와 폴더가 들어 있는 PDF, 이미지 또는 표 파일을 이 PC에서 읽습니다. 인식한 연결을 확인한 뒤 선택하여 저장하세요.</p>' +
      '<form id="classification-import-form">' +
      field("분류표 파일", '<input type="file" name="table" accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx,.hwpx,.csv,.tsv,.txt" required>') +
      '<button class="primary">분류표 읽기</button></form><div id="classification-preview" aria-live="polite"></div>' +
      '<datalist id="known-folders">' + [...new Set([...plan.existing, ...state.groups.map(group => group.folder)])]
        .map(folder => '<option value="' + esc(folder) + '"></option>').join("") + '</datalist>') +
    panel("분류 폴더 구성",'<p class="muted">설정된 ' + plan.folders.length + '개 관리 묶음 · 생성 전 ' + plan.folders.filter(r => !r.exists).length + '개. 기존 폴더와 파일은 유지합니다.</p><details><summary>전체 폴더 규칙 보기</summary><div class="folder-plan">' + plan.folders.map(r => '<div><strong>' + esc(r.name) + '</strong><span>' + esc(r.folder) + '</span><small>' + (r.exists ? '준비됨' : '생성 전') + '</small></div>').join('') + '</div></details>') +
    panel("폴더 탐색",'<div class="actions">' + button("folder-root","작업 폴더 처음") + (folderPath ? button("folder-up","상위 폴더") : "") +
      '</div><p class="path">' + esc(outputLabel(result.path || state.workspace)) + '</p><div class="rows">' + (result.entries.map(entry =>
        '<div class="folder-row"><span>' + (entry.is_dir ? "폴더　" : "파일　") + esc(entry.name) + '</span>' +
        (entry.is_dir ? button("folder-open","폴더 열기",false,'data-path="' + esc(entry.path) + '"') :
          (state.documents.some(d => d.current_path === entry.document_path) ? '<a class="button" href="#document/' + state.documents.find(d => d.current_path === entry.document_path).id + '">문서 확인</a>' : "")) + '</div>').join("") || '<p class="muted">비어 있는 폴더입니다.</p>') + '</div>') +
    panel("관리 묶음별 저장 위치 바꾸기",'<p class="muted">다음 승인부터 적용됩니다. 이미 이동한 문서는 이동 기록에서 되돌린 뒤 다시 승인하세요.</p><form id="folder-form">' +
      field("관리 묶음",'<select name="group_id" required>' + groupOptions("") + '</select>') +
      field("output 안의 상대 경로 (output/으로 시작)",input("folder","","예: output/안전관리/정기교육")) +
      field("보관 BOX",input("box")) + field("관리자",input("manager")) + '<button class="primary">폴더 지정</button></form>');
}
function showClassificationPreview(target, result) {
  target.innerHTML = result.notices.map(notice => '<p class="muted">' + esc(notice) + '</p>').join("") +
    (result.rows.length ? '<form id="classification-preview-form"><p>사용할 행을 선택하세요. 폴더가 비어 있으면 직접 지정할 수 있습니다.</p>' +
      result.rows.map(row => '<fieldset class="rule-candidate"><legend>' + esc(row.evidence) + '</legend>' +
        '<label><input type="checkbox" name="include"' + (row.code && row.folder && !row.existing ? ' checked' : '') + '> 이 연결 저장</label>' +
        (row.existing ? '<p class="muted">현재 연결: ' + esc(pathLabel(row.existing)) + '</p>' : '') +
        field("코드", input("code", row.code)) +
        field("저장 폴더", '<input name="folder" list="known-folders" value="' + esc(row.folder) + '" placeholder="output/회사 폴더">') +
        '</fieldset>').join("") + '<button class="primary">선택한 연결 저장</button></form>' :
      '<p>코드와 폴더 후보를 찾지 못했습니다. 코드가 있는 첫 열과 폴더가 있는 다음 열을 확인하거나 직접 입력하세요.</p>');
}
function learning() {
  const docs = state.documents.filter(d => d.status === "approved");
  main.innerHTML = header("학습 자료","사람이 확인한 분류를 정답으로 쌓고, 평가용은 학습에서 제외합니다.",button("train","학습하고 평가하기",true)) +
    '<div class="counts"><div><span>학습용</span><strong>' + docs.filter(d => d.dataset === "train").length + '</strong></div><div><span>평가용</span><strong>' + docs.filter(d => d.dataset === "test").length + '</strong></div></div>' +
    panel("기존 자료 불러오기", '<p class="muted">선택한 폴더 바로 아래의 PDF를 읽습니다. 같은 분류의 자료가 모인 폴더를 지정하세요. PDF는 기존 위치에 둡니다.</p>' +
      '<form id="training-folder-form">' +
      field("작업 폴더 안의 자료 경로", '<input name="path" placeholder="output/품질/자재승인" required>') +
      field("자료의 정답 분류", '<select name="group_id" required>' + groupOptions("") + '</select>') +
      field("자료 용도", '<select name="split"><option value="train">학습용</option><option value="test">평가용</option></select>') +
      '<button class="primary">PDF 읽고 등록하기</button></form><p id="training-folder-result" role="status"></p>') +
    '<div class="info">새로 승인한 문서도 아래에서 용도를 지정할 수 있습니다. 최소 2개 분류에 각각 학습 문서 2건 이상이 필요합니다. 같은 내용의 파일은 중복 등록되지 않습니다.</div>' +
    panel("승인한 문서",docs.length ? docs.map(d =>
      '<div class="dataset-row"><div><strong>' + esc(d.title) + '</strong><small>' + esc(groupName(d.final_group)) +
      '</small></div><select aria-label="자료 용도" data-dataset="' + d.id + '">' +
      [["none","아직 지정 안 함"],["train","학습용"],["test","평가용"]].map(([key,label]) =>
        '<option value="' + key + '"' + (d.dataset === key ? " selected" : "") + '>' + label + '</option>').join("") + '</select></div>').join("") : '<p class="muted">승인한 문서가 없습니다.</p>') +
    panel("모델 버전과 평가 결과",state.models.map(m =>
      '<article class="history-item"><h3>모델 v' + m.id + (m.label_space === "legacy" ? " · 이전 세부분류 모델" : " · 관리 묶음") + '</h3><p>학습 ' + m.metrics.train_count + '건 · 평가 ' + m.metrics.test_count + '건 · ' +
      (m.metrics.accuracy === null ? "평가 자료 없음" : "모델 평가 정확도 " + Math.round(m.metrics.accuracy * 100) + "% (" + m.metrics.correct + "/" + m.metrics.test_count + ")") +
      '</p><time>' + esc(new Date(m.created_at).toLocaleString("ko-KR")) + '</time></article>').join("") ||
      '<p class="muted">아직 학습한 모델이 없습니다. 현재 추천은 문서명 일치 기준입니다.</p>');
}
function settings() {
  main.innerHTML = header("설정","문서를 받을 곳과 저장할 곳을 지정합니다.") + '<div class="simple-grid settings-grid"><div>' +
    panel("스캔 PDF 수신 폴더", '<form id="scan-source-form">' +
      field("스캔 PDF가 저장되는 폴더", input("path", state.scan_source, "비워 두면 기본 input 폴더를 사용합니다.")) +
      '<p class="muted">복합기가 저장하는 폴더를 선택하세요. 기본 input 폴더로 돌아가려면 경로를 비우고 저장하세요.</p>' +
      '<div class="actions">' + button("pick-scan-source", "폴더 찾아보기", false, 'type="button"') +
      '<button class="primary">수신 폴더 저장</button></div></form>') +
    panel("분류한 PDF 저장 위치", '<form id="output-base-form">' +
      field("분류한 PDF를 저장할 폴더", input("path", state.output_base, "비워 두면 기본 output 폴더를 사용합니다.")) +
      '<p class="muted">적용하면 선택한 폴더 아래에 공문, 시공, 분류문서 등 현재 분류 규칙에 필요한 폴더를 만듭니다. 기본 output으로 돌아가려면 경로를 비우고 저장하세요.</p>' +
      '<div class="actions">' + button("pick-output-base", "폴더 찾아보기", false, 'type="button"') +
      '<button class="primary">저장 위치 적용</button></div></form>') + '</div>' +
    panel("작업 환경",'<form id="workspace-form">' + field("작업 폴더 전체 경로",input("path",state.workspace)) +
      '<p class="muted">기본 수신 폴더(input), 분류 결과(output), 이동 기록을 보관할 위치입니다.</p>' +
      field("Tesseract 실행 파일 경로",input("tesseract",state.tesseract)) +
      field("발주처 기관명·부서명 (쉼표로 구분)",input("client_aliases",state.aliases.client_aliases || "")) +
      field("시공사 회사명 (쉼표로 구분)",input("contractor_aliases",state.aliases.contractor_aliases || "")) +
      '<p class="muted">공문의 수신·발신란과 대조합니다. 두 상대방이 함께 판독되면 직접 선택합니다.</p>' +
      '<p class="muted">이미지 스캔은 Tesseract와 kor·eng 언어 데이터가 필요합니다. 문자 인식은 이 PC에서 실행됩니다.</p><button class="primary">작업 환경 저장</button></form>') +
    '</div><section class="settings-backup" aria-labelledby="settings-backup-title">' +
    '<div><h2 id="settings-backup-title">문서정보 백업</h2>' +
    '<p class="muted">분류·이동 기록과 학습 자료를 백업합니다. PDF 원본은 별도로 백업하세요.</p></div>' +
    '<a class="button" href="/api/backup">문서정보 백업 받기</a></section>';
}
main.addEventListener("click", async e => {
  const control = e.target.closest("[data-action]");
  if (!control) return;
  control.disabled = true;
  try {
    switch (control.dataset.action) {
      case "pick-scan-source":
      case "pick-output-base": {
        const field = control.form.elements.path;
        const endpoint = control.dataset.action === "pick-output-base" ? "/api/output-base/pick" : "/api/scan-source/pick";
        const result = await api(endpoint, {});
        if (result.path && field.isConnected) {
          field.value = result.path;
          field.focus();
        }
        return;
      }
      case "scan": {
        const r = await api("/api/scan",{});
        toast("새 문서 " + r.added + "건을 확인했습니다. 중복 내용 " + r.duplicates + "건은 건너뛰었습니다."); break;
      }
      case "select":
        ++refreshVersion;
        selectedId = Number(control.dataset.id);
        pageNumber = 1;
        document.querySelector("#review").textContent = "PDF를 불러오는 중…";
        main.querySelectorAll(".tree-file[data-id]").forEach(file => {
          const active = file === control;
          file.classList.toggle("selected", active);
          file.setAttribute("aria-pressed", active);
        });
        await review();
        return;
      case "original-name": {
        const name = document.querySelector("#filename");
        name.value = fileName(selectedDoc.current_path);
        name.dispatchEvent(new Event('input'));
        name.focus();
        name.select();
        return;
      }
      case "read": await api("/api/documents/" + selectedId + "/read",{}); toast("문자 읽기를 시작했습니다."); break;
      case "auto-file": {
        const id = selectedDoc.id;
        const workspace = state.workspace;
        await api("/api/documents/" + id + "/auto-file", {});
        automaticFiling.set(id, workspace);
        toast("전체 페이지를 읽어 저장 폴더를 확인합니다.");
        break;
      }
      case "use-suggestion": {
        const group = document.querySelector("#final-group");
        group.value = selectedDoc.suggestion_group;
        group.dispatchEvent(new Event("change"));
        group.focus();
        return;
      }
      case "remove-rule":
        await api("/api/classification-rule", {code: control.dataset.code, remove: true});
        toast("코드 연결을 삭제했습니다.");
        break;
      case "approve": {
        const draft=draftFor(selectedDoc);
        const approvedId = selectedDoc.id;
        if (!draft.group || !draft.filename.trim()) throw new Error('분류와 이름을 먼저 확인하세요.');
        const r=await api('/api/documents/' + approvedId + '/approve',{
          code:draft.code,group_id:draft.group,filename:draft.filename,revision:selectedDoc.revision});
        drafts.delete(approvedId);
        toast(r.warning || '저장 완료: ' + r.path + (r.renamed_for_collision ? ' (중복 이름에 번호를 붙였습니다.)' : ''));
        if (selectedId !== approvedId) break;
        const next = inboxOrder.indexOf(approvedId) + 1;
        selectedId = inboxOrder[next] ?? null;
        pageNumber = 1;
        const nextDoc = state.documents.find(doc => doc.id === selectedId);
        if (nextDoc) {
          const parts = normalizedPath(nextDoc.current_path).split("/").slice(0, -1);
          parts.forEach((_, i) => openInputFolders.add(parts.slice(0, i + 1).join("/")));
        }
        if (tab().startsWith('document/')) {location.hash='inbox';return;}
        break;
      }
      case "create-folders": {
        const plan=await api('/api/folder-plan');
        const missing=plan.folders.filter(r => !r.exists).length;
        if (!confirm('현재 작업 폴더 안에 분류 폴더 ' + missing + '개를 만들까요?\n기존 파일과 폴더는 유지합니다.')) return;
        const r=await api('/api/folders/create',{});
        toast('새 폴더 ' + r.created.length + '개 · 기존 폴더 ' + r.existing + '개' + (r.errors.length ? '\n' + r.errors.join('\n') : ''),!!r.errors.length);
        break;
      }
      case "page-prev": pageNumber--; await review(); return;
      case "page-next": pageNumber++; await review(); return;
      case "undo": {
        if (!confirm("이 문서의 마지막 이동을 되돌릴까요?")) return;
        const r = await api("/api/history/" + control.dataset.id + "/undo",{});
        toast(r.warning || "이전 폴더로 되돌렸습니다."); break;
      }
      case "recover": {
        const r = await api("/api/recover",{}); toast(r.errors.join("\n") || "미완료 이동을 확인했습니다.",!!r.errors.length); break;
      }
      case "folder-root": folderPath = ""; break;
      case "folder-up": folderPath = folderPath.replaceAll("\\","/").split("/").slice(0,-1).join("/"); break;
      case "folder-open": folderPath = control.dataset.path; break;
      case "train": await api("/api/train",{}); toast("모델 버전과 평가 결과를 저장했습니다."); break;
    }
    await refresh();
  } catch (error) {toast(error.message,true);}
  finally {control.disabled = false;}
});
main.addEventListener("submit", async e => {
  e.preventDefault();
  const form = e.target, values = Object.fromEntries(new FormData(form));
  try {
    if (form.id === "output-base-form") {
      const result = await api("/api/output-base", values);
      folderPath = "";
      toast(result.created ? "저장 위치를 적용했습니다. 새 분류 폴더 " + result.created + "개를 만들었습니다." :
        "저장 위치를 적용했습니다. 분류 폴더가 준비되어 있습니다.");
      await refresh();
      return;
    }
    if (form.id === "scan-source-form") {
      await api("/api/scan-source", values);
      selectedId = null;
      pageNumber = 1;
      scannedInbox = false;
      drafts.clear();
    }
    if (form.id === "folder-form") await api("/api/group-folder",values);
    if (form.id === "rule-form") await api("/api/classification-rule",values);
    if (form.id === "classification-import-form") {
      const preview = document.querySelector("#classification-preview");
      const submit = form.querySelector("button");
      submit.disabled = true;
      preview.textContent = "이 PC에서 분류표 전체를 읽는 중입니다…";
      try {
        showClassificationPreview(preview, await api("/api/classification-rule/preview", new FormData(form)));
      } catch (error) {
        preview.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
      return;
    }
    if (form.id === "classification-preview-form") {
      const rows = [...form.querySelectorAll(".rule-candidate")]
        .filter(row => row.querySelector('[name="include"]').checked)
        .map(row => ({code:row.querySelector('[name="code"]').value, folder:row.querySelector('[name="folder"]').value}));
      if (!rows.length || rows.some(row => !row.code.trim() || !row.folder.trim())) {
        throw new Error("저장하려는 연결을 선택하고 코드와 폴더를 입력하세요.");
      }
      await api("/api/classification-rule/bulk", {rows});
    }
    if (form.id === "training-folder-form") {
      const submit = form.querySelector("button");
      submit.disabled = true;
      document.querySelector("#training-folder-result").textContent = "이 PC에서 PDF를 읽는 중입니다…";
      try {
        const result = await api("/api/dataset/import-folder", values);
        await refresh();
        const report = document.querySelector("#training-folder-result");
        if (report) {
          report.textContent = "등록 " + result.added + "건 · 이미 등록 " + result.skipped +
            "건 · 읽기 실패 " + result.failures.length + "건";
          if (result.failures.length) {
            const list = document.createElement("ul");
            result.failures.forEach(failure => {
              const item = document.createElement("li");
              item.textContent = failure;
              list.append(item);
            });
            report.after(list);
          }
        }
      } finally {
        submit.disabled = false;
        if (submit.isConnected) document.querySelector("#training-folder-result").textContent = "";
      }
      return;
    }
    if (form.id === "workspace-form") {
      await api("/api/workspace",values); selectedId = null; pageNumber = 1; folderPath = "";
      scannedInbox = false;
    }
    toast("저장했습니다."); await refresh();
  } catch (error) {toast(error.message,true);}
});
main.addEventListener("change", async e => {
  if (e.target.matches('#folder-form select[name="group_id"]')) {
    const row = state.groups.find(r => r.id === e.target.value);
    const form = e.target.form;
    form.elements.folder.value = row?.folder || "";
    form.elements.box.value = row?.box || "";
    form.elements.manager.value = row?.manager || "";
    return;
  }
  if (!e.target.dataset.dataset) return;
  try {await api("/api/dataset",{id:Number(e.target.dataset.dataset),split:e.target.value}); await refresh();}
  catch (error) {toast(error.message,true); await refresh();}
});
window.addEventListener("hashchange",() => refresh().catch(e => toast(e.message,true)));
setInterval(async () => {
  if (state?.documents.some(d => d.status === "reading") ||
      [...automaticFiling.values()].includes(state?.workspace)) {
    try {await refresh();} catch (e) {toast(e.message,true);}
  }
},2200);
refresh().catch(e => toast(e.message,true));
