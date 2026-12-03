"""Run CM Master locally: python server.py."""
import argparse
import json
import os
from pathlib import Path
import threading
import webbrowser

from waitress import serve

from app import BASE, create_app
import storage


def main():
    parser = argparse.ArgumentParser(description="CM Master · Python 문서 관리 웹 서버")
    parser.add_argument("--work-dir")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open-browser", action="store_true", help="서버 시작 후 브라우저 열기")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("포트는 1부터 65535 사이로 지정하세요.")
    root = args.work_dir or str(BASE)
    # Keep runtime settings alongside this project instead of another project's saved path.
    config_path = Path(root).expanduser().resolve() / ".cm-master" / "server-settings.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    language_data = BASE / "runtime" / "tessdata"
    if language_data.is_dir():
        os.environ.setdefault("TESSDATA_PREFIX", str(language_data))
    app = create_app(root, config.get("tesseract", ""), config_path)
    try:
        folders = storage.create_classification_folders(app.config["WORKSPACE"])
        if folders["errors"]:
            print("\n".join(folders["errors"]), flush=True)
    except (ValueError, OSError) as error:
        print("저장 폴더 확인 필요: " + str(error), flush=True)
    address = "http://127.0.0.1:" + str(args.port)
    print("CM Master 웹 서버", flush=True)
    print("접속 주소: " + address, flush=True)
    print("작업 폴더: " + str(app.config["WORKSPACE"]), flush=True)
    with storage.connection(app.config["WORKSPACE"]) as db:
        print("수신 폴더: " + str(storage.scan_source(app.config["WORKSPACE"], db)), flush=True)
        print("저장 위치: " + str(storage.output_base(app.config["WORKSPACE"], db)), flush=True)
    print("종료: 이 터미널에서 Ctrl+C", flush=True)
    if args.open_browser:
        timer = threading.Timer(1.5, lambda: webbrowser.open(address))
        timer.daemon = True
        timer.start()
    try:
        serve(app, host="127.0.0.1", port=args.port, threads=4)
    except KeyboardInterrupt:
        print("\n웹 서버를 종료했습니다.", flush=True)


if __name__ == "__main__":
    main()
