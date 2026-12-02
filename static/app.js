const main = document.querySelector("#content");
const token = document.querySelector('meta[name="csrf-token"]').content;
let state, selectedId, selectedDoc, pageNumber = 1, folderPath = "", noticeTimer, refreshVersion = 0;
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const tab = () => location.hash.slice(1) || "inbox";
const statuses = {pending:"승인 대기",reading:"문자 읽는 중",approved:"이동 완료"};
function toast(text, error = false) {
  const node = document.querySelector("#notice");
  node.textContent = text; node.className = "visible" + (error ? " error" : "");
  clearTimeout(noticeTimer); noticeTimer = setTimeout(() => node.className = "", 6500);
}
async function api(path, data) {
  const options = data === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":token},body:JSON.stringify(data)};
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
  return '<option value="">관리 묶음을 선택하세요</option>' + state.groups.map(r =>
    '<option value="' + esc(r.id) + '"' + (r.id === id ? " selected" : "") + '>' + esc(r.name) + '</option>').join("");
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
  const nextState = await api("/api/state");
  if (version !== refreshVersion) return;
  state = nextState;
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
  const pending = state.documents.filter(d => d.status !== "approved");
  const selected = pending.find(d => d.id === selectedId) || pending[0];
  selectedId = selected?.id;
  main.innerHTML = header("새 스캔 문서 확인","문자를 읽고 분류를 확인한 뒤 승인하면 파일을 이동합니다.",button("scan","수신 폴더 확인",true)) +
    '<div class="counts"><div><span>승인 대기</span><strong>' + pending.length + '</strong></div><div><span>이동 완료</span><strong>' + state.documents.filter(d => d.status === "approved").length + '</strong></div></div>' +
    (!pending.length ? empty("새 문서를 기다리고 있습니다","작업 폴더의 scan 안에 PDF를 넣고 ‘수신 폴더 확인’을 누르세요.") :
    '<div class="review-layout"><section class="inbox-list" aria-label="새 문서 목록">' + pending.map(d =>
      '<button class="document ' + (d.id === selectedId ? "selected" : "") + '" data-action="select" data-id="' + d.id + '"><span class="status">' + statuses[d.status] + '</span><strong>' + esc(d.title) + '</strong><small>' + esc(d.current_path) + '</small></button>').join("") +
      '</section><section class="panel review-card" id="review"></section></div>');
  if (selected) await review();
}
function info(row) {
  return field("이동할 폴더",'<div class="path">' + esc(row?.folder || "분류 선택 후 표시됩니다.") + '</div>') +
    '<p class="muted">보관 BOX ' + esc(row?.box || "—") + ' · 관리자 ' + esc(row?.manager || "—") + '</p>';
}
async function review() {
  const id = selectedId;
  const d = await api("/api/documents/" + id);
  if (id !== selectedId || (!tab().startsWith("document/") && tab() !== "inbox") || !document.querySelector("#review")) return;
  selectedDoc = d;
  pageNumber = Math.min(pageNumber, Math.max(1, d.pages || 1));
  const selectedGroup = d.final_group || d.suggestion_group;
  const row = state.groups.find(r => r.id === selectedGroup);
  document.querySelector("#review").innerHTML =
    '<div class="review-top"><div><h2>' + esc(d.title) + '</h2><p class="muted">' + esc(d.current_path) + '</p></div>' +
    (d.status === "approved" ? '<span class="status">이동 완료</span>' : button("read",d.text ? "문자 다시 읽기" : "문자 읽기",false,d.status === "reading" ? "disabled" : "")) + '</div>' +
    '<div class="review-columns"><div class="pdf-view"><div class="page-nav">' + button("page-prev","이전 쪽",false,pageNumber === 1 ? "disabled" : "") +
    '<span>' + pageNumber + '쪽</span>' + button("page-next","다음 쪽",false,pageNumber >= d.pages ? "disabled" : "") + '</div>' +
    '<img id="pdf-image" src="/api/documents/' + d.id + '/page/' + pageNumber + '" alt="선택한 PDF 원문"><p id="pdf-error"></p></div><div class="inspection">' +
    (d.error ? '<div class="info warning">' + esc(d.error) + '</div>' : "") +
    (d.status === "reading" ? '<div class="info">앞 3쪽의 문자를 읽고 있습니다. 완료되면 화면이 갱신됩니다.</div>' : "") +
    '<h3>추천 분류</h3><p>' + esc(groupName(d.suggestion_group)) + '</p><p class="muted">' + esc(d.reason || "문자를 읽거나 분류를 직접 선택하세요.") + '</p>' +
    field("최종 관리 묶음",'<select id="final-group"' + (d.status === "approved" ? " disabled" : "") + '>' + groupOptions(selectedGroup) + '</select>') +
    '<details><summary>기존 문서분류표 참고 · 세부분류 선택</summary>' +
    field("세부분류 (생략 가능)",'<select id="final-code"' + (d.status === "approved" ? " disabled" : "") + '>' + detailOptions(selectedGroup,d.final_code || d.suggestion) + '</select>') +
    '<p class="muted" id="legacy-info"></p></details>'  +
    '<div id="classification-info">' + info(row) + '</div>' +
    field("인식한 문자",'<textarea readonly rows="8">' + esc(d.text || "문자 읽기를 누르면 인식 결과가 표시됩니다.") + '</textarea>') +
    '<div class="approval">' + (d.status === "approved" ? '<p class="muted">분류를 바꾸려면 이동 기록에서 되돌린 뒤 다시 승인하세요.</p><a class="button" href="#history">이동 기록 열기</a>' : button("approve","승인하고 폴더로 이동",true,d.status === "reading" ? "disabled" : "")) + '</div></div></div>';
  function showLegacy() {
    const legacy=state.catalog.find(r => r.code === document.querySelector("#final-code").value);
    document.querySelector("#legacy-info").textContent=legacy ? "기존표 BOX " + (legacy.box || "—") + " · 관리자 " + (legacy.manager || "—") : "관리 묶음으로 승인할 수 있습니다.";
  }
  document.querySelector("#final-group").addEventListener("change", e => {
    document.querySelector("#classification-info").innerHTML = info(state.groups.find(r => r.id === e.target.value));
    document.querySelector("#final-code").innerHTML = detailOptions(e.target.value,"");
    showLegacy();
  });
  document.querySelector("#final-code").addEventListener("change",showLegacy);
  showLegacy();
  document.querySelector("#pdf-image").addEventListener("error", () => {
    document.querySelector("#pdf-error").textContent = "이 페이지가 없거나 PDF를 열지 못했습니다. 이전 쪽을 선택하세요.";
  });
}
function history() {
  main.innerHTML = header("이동 기록","이동 전후 폴더와 승인한 분류를 확인합니다.",button("recover","미완료 이동 복구")) +
    '<p class="info">해당 문서의 마지막 이동을 되돌릴 수 있습니다. 이전 위치에 파일이 있으면 보존하고 중단합니다.</p>' +
    (state.history.length ? panel("승인 및 이동 내역",state.history.map(h =>
      '<article class="history-item"><time>' + esc(new Date(h.created_at).toLocaleString("ko-KR")) + '</time><h3>' + esc(h.title) +
      '</h3><p>' + (h.action === "undo" ? "되돌림" : "승인 이동") + ' · ' + esc(groupName(h.group_id)) + '</p><p>이전 위치　' + esc(h.source) +
      '<br>현재 위치　' + esc(h.target) + '</p><div class="actions"><span class="status">' +
      (h.cleanup_pending ? "원본 정리 대기" : "처리 완료") + '</span>' +
      (h.action === "move" && !h.reversed ? button("undo","이동 되돌리기",false,'data-id="' + h.id + '"') : "") + '</div></article>').join("")) :
      empty("이동 기록이 없습니다","새 문서를 승인하면 이동 전후 위치가 기록됩니다."));
}
async function folders() {
  const path = folderPath;
  const result = await api("/api/folders?path=" + encodeURIComponent(path));
  if (path !== folderPath || tab() !== "folders") return;
  main.innerHTML = header("작업 폴더","작업 폴더 안의 분류와 저장된 파일을 살펴봅니다.") +
    panel("폴더 탐색",'<div class="actions">' + button("folder-root","작업 폴더 처음") + (folderPath ? button("folder-up","상위 폴더") : "") +
      '</div><p class="path">' + esc(result.path || state.workspace) + '</p><div class="rows">' + (result.entries.map(entry =>
        '<div class="folder-row"><span>' + (entry.is_dir ? "폴더　" : "파일　") + esc(entry.name) + '</span>' +
        (entry.is_dir ? button("folder-open","폴더 열기",false,'data-path="' + esc(entry.path) + '"') :
          (state.documents.some(d => d.current_path === entry.path) ? '<a class="button" href="#document/' + state.documents.find(d => d.current_path === entry.path).id + '">문서 확인</a>' : "")) + '</div>').join("") || '<p class="muted">비어 있는 폴더입니다.</p>') + '</div>') +
    panel("관리 묶음별 저장 위치 바꾸기",'<p class="muted">다음 승인부터 적용됩니다. 이미 이동한 문서는 이동 기록에서 되돌린 뒤 다시 승인하세요.</p><form id="folder-form">' +
      field("관리 묶음",'<select name="group_id" required>' + groupOptions("") + '</select>') +
      field("작업 폴더 안의 상대 경로",input("folder","","예: 분류문서/안전관리/정기교육")) +
      field("보관 BOX",input("box")) + field("관리자",input("manager")) + '<button class="primary">폴더 지정</button></form>');
}
function learning() {
  const docs = state.documents.filter(d => d.status === "approved");
  main.innerHTML = header("학습 자료","사람이 확인한 분류를 정답으로 쌓고, 평가용은 학습에서 제외합니다.",button("train","학습하고 평가하기",true)) +
    '<div class="counts"><div><span>학습용</span><strong>' + docs.filter(d => d.dataset === "train").length + '</strong></div><div><span>평가용</span><strong>' + docs.filter(d => d.dataset === "test").length + '</strong></div></div>' +
    '<div class="info">준비하신 문서를 scan에 복사해 읽고 승인한 뒤 용도를 지정하세요. 최소 2개 분류에 각각 학습 문서 2건 이상이 필요합니다. 같은 내용의 파일은 중복 등록되지 않습니다.</div>' +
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
  main.innerHTML = header("설정","작업 폴더와 문자 인식 환경을 지정합니다.") + '<div class="simple-grid">' +
    panel("작업 환경",'<form id="workspace-form">' + field("작업 폴더 전체 경로",input("path",state.workspace)) +
      '<p class="muted">폴더 안에 scan과 문서정보 저장 공간을 만듭니다. 작업 폴더를 바꾸면 해당 폴더의 목록을 엽니다.</p>' +
      field("Tesseract 실행 파일 경로",input("tesseract",state.tesseract)) +
      field("발주처 기관명·부서명 (쉼표로 구분)",input("client_aliases",state.aliases.client_aliases || "")) +
      field("시공사 회사명 (쉼표로 구분)",input("contractor_aliases",state.aliases.contractor_aliases || "")) +
      '<p class="muted">공문의 수신·발신란과 대조합니다. 두 상대방이 함께 판독되면 직접 선택합니다.</p>' +
      '<p class="muted">이미지 스캔은 Tesseract와 kor·eng 언어 데이터가 필요합니다. 문자 인식은 이 PC에서 실행됩니다.</p><button class="primary">작업 환경 저장</button></form>') +
    panel("문서정보 백업",'<p>인식한 문자, 승인한 분류, 이동 기록, 학습 자료와 모델 버전 정보를 저장합니다.</p><p class="muted">PDF 원본은 작업 폴더 전체를 별도로 백업하세요.</p><a class="button" href="/api/backup">문서정보 백업 받기</a>') + '</div>';
}
main.addEventListener("click", async e => {
  const control = e.target.closest("[data-action]");
  if (!control) return;
  control.disabled = true;
  try {
    switch (control.dataset.action) {
      case "scan": {
        const r = await api("/api/scan",{});
        toast("새 문서 " + r.added + "건을 확인했습니다. 중복 내용 " + r.duplicates + "건은 건너뛰었습니다."); break;
      }
      case "select": selectedId = Number(control.dataset.id); pageNumber = 1; break;
      case "read": await api("/api/documents/" + selectedId + "/read",{}); toast("문자 읽기를 시작했습니다."); break;
      case "approve": {
        const code = document.querySelector("#final-code").value;
        const group_id = document.querySelector("#final-group").value;
        const row = state.groups.find(r => r.id === group_id);
        if (!row) throw new Error("최종 관리 묶음을 선택하세요.");
        if (!confirm("관리 묶음을 승인하고 이동할까요?\n\n" + groupName(group_id) + "\n" + row.folder)) return;
        const r = await api("/api/documents/" + selectedId + "/approve",{code,group_id,revision:selectedDoc.revision});
        toast(r.warning || "승인한 폴더로 이동하고 기록했습니다.");
        selectedId = null; pageNumber = 1; break;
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
    if (form.id === "folder-form") await api("/api/group-folder",values);
    if (form.id === "workspace-form") {
      await api("/api/workspace",values); selectedId = null; pageNumber = 1; folderPath = "";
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
  if (state?.documents.some(d => d.status === "reading")) {
    try {await refresh();} catch (e) {toast(e.message,true);}
  }
},2200);
refresh().catch(e => toast(e.message,true));
