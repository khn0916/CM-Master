# CM Master · 현장 문서 정리

Windows PC에서 혼자 사용하는 PDF 정리 프로그램입니다. Python 서버를 실행하고 같은 PC의 브라우저에서 PDF를 보며 분류와 이름을 정합니다. 별도 서버 배포는 필요하지 않습니다.

## 설치와 실행

Python 3.12 이상과 Git을 설치한 뒤 PowerShell에서 실행합니다.

```powershell
git clone --branch codex/simple-local-workflow https://github.com/khn0916/CM-Master.git
cd CM-Master
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe server.py --open-browser
```

브라우저에서 <http://127.0.0.1:8765>를 엽니다. 종료는 서버를 실행한 터미널에서 `Ctrl+C`입니다. 다음 실행부터는 마지막 명령만 실행하면 됩니다.

## 한 문서씩 정리하기

1. 프로젝트의 `input` 폴더에 PDF를 넣습니다. 하위 폴더도 읽습니다.
2. **새 거래처 작업**에서 거래처 이름과 분류표를 입력합니다. 대분류는 필수이고 중분류·소분류는 선택입니다.
3. 엑셀의 대분류·중분류·소분류 3개 열을 복사해서 분류표의 첫 칸에 붙여넣을 수 있습니다. 한 행이 하나의 저장 경로입니다. 최대 500행입니다.
4. **폴더 만들고 작업 시작**을 누릅니다.
5. 왼쪽에서 PDF를 선택하고 가운데에서 페이지를 넘기며 내용을 확인합니다.
6. 오른쪽 분류표에서 행을 선택하고 마지막으로 파일 이름을 입력합니다.
7. 표시된 저장 위치를 확인하고 **저장하고 다음 문서**를 누릅니다.

분류표 입력 칸은 Tab으로 이동하고 Enter 또는 위·아래 방향키로 같은 열의 다른 행으로 이동합니다. 기본 글씨는 18px이고 주요 버튼은 높이 48px 이상입니다.

```text
CM-Master/
  server.py
  input/                           ← 정리할 PDF, 위치 고정
    스캔001.pdf
  output/                          ← 정리한 PDF, 위치 고정
    한빛건설_20261204_153000/       ← 거래처 + 한국 시간의 생성 날짜·시각
      시공/                        ← 대분류
        검측/                      ← 중분류
          철근/                    ← 소분류
            12월 검측 확인서.pdf
  .cm-master/                      ← 문서 정보, 분류표, 이동 기록
```

같은 초에 같은 거래처 작업을 만들면 짧은 식별자를 추가합니다. 기본 작업 위치는 `server.py`가 있는 프로젝트 폴더입니다. 새 화면에서는 외부 경로로 input/output을 변경할 수 없습니다.

## 거래처마다 다른 분류표

- **기존 output 폴더에서 가져오기**로 선택한 폴더 아래의 분류 구조를 읽습니다. 기존 폴더나 PDF는 수정하지 않습니다. 선택한 폴더 아래에서 최대 3단계까지 가져옵니다.
- **분류표 복사해서 새 작업**으로 현재 거래처의 분류표를 수정하고 다른 거래처에 쓸 수 있습니다.
- 분류표를 수정해 적용하면 날짜·시각이 붙은 새 작업 폴더를 만듭니다. 이전 폴더는 그대로 남습니다.
- 상단 **현재 작업**에서 이전 작업으로 돌아갈 수 있습니다. 작업과 분류표는 재실행해도 남습니다.

## 샘플 PDF로 먼저 시험하기

다음 명령은 실제 input/output과 분리된 `demo-work` 안에 샘플 PDF 3개를 생성합니다. 이미 있는 파일은 덮어쓰지 않습니다.

```powershell
.venv\Scripts\python.exe tools\make_demo.py
.venv\Scripts\python.exe server.py --work-dir .\demo-work --port 8766 --open-browser
```

브라우저에서 <http://127.0.0.1:8766>를 엽니다. 거래처를 `테스트거래처`로 입력하고 분류표에 아래처럼 입력해 보세요.

| 대분류 | 중분류 | 소분류 |
| --- | --- | --- |
| 시공 | 검측 | 철근 |
| 시공 | 검측 | 콘크리트 |
| 공문 | 발주처 | |

첫 PDF를 선택해 페이지를 넘기고, 분류를 고른 뒤 이름을 바꿔 저장합니다. **이동 기록 · 되돌리기**에서 다시 input으로 돌아오는지 확인할 수 있습니다. 이 시험에서는 `demo-work` 안에서만 파일이 이동합니다.

## 실제 파일과 Git 기록

저장 버튼을 누르기 전에는 PDF를 이동하지 않습니다. 이동할 때 파일 내용을 검증하고 같은 이름이 있으면 `_2`, `_3`을 붙여 보존합니다. 이동 기록에서 문서별 마지막 이동을 원래 위치와 이름으로 되돌릴 수 있습니다. 원본이나 이전 위치가 바뀌었으면 복원을 중단하고 이유를 표시합니다.

Git은 **프로그램 코드**를 관리합니다. `input/`, `output/`, `.cm-master/`, `demo-work/`와 PDF는 Git에 포함하지 않습니다. Git 커밋을 되돌려도 실제 문서 이동이나 SQLite 데이터가 되돌아가지는 않습니다. 중요한 실제 작업은 이 폴더들과 `.cm-master`를 함께 백업하세요.

코드를 조금씩 바꾼 뒤에는 변경 내용을 확인하고 커밋합니다.

```powershell
git status
git diff
git add 변경한파일.py
git commit -m "변경 내용 요약"
git log --oneline -10
```

과거 커밋은 `git switch -c 확인용브랜치 커밋번호`로 별도 브랜치에서 확인할 수 있습니다. 작업 중인 변경은 먼저 커밋하세요.

## 개발 확인

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

브라우저 자동 검사는 선택 사항입니다. Playwright는 개발할 때만 필요합니다.

```powershell
.venv\Scripts\python.exe -m pip install playwright
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe tests\browser_simple_workflow.py
```

브라우저 검사는 임시 폴더에서 PDF 미리보기·엑셀 붙여넣기·파일명 입력 유지·이동·되돌리기·거래처 분리·화면 너비를 확인합니다. 캡처는 Git에서 제외되는 `artifacts/`에 저장합니다.

기본 화면은 수동 분류에 집중합니다. 이전 OCR·자동 이동·학습 화면 코드는 호환 검사를 위해 남겨 두었으며 `server.py`에서는 해당 기능을 실행하지 않습니다. 외부 서비스나 인터넷 연결 없이 PDF를 정리할 수 있습니다. 최초 패키지 설치와 GitHub 작업에는 인터넷 연결이 필요합니다.
