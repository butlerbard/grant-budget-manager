"""Run API and browser E2E suites with artifacts isolated outside the repository."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')


def is_within(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def run_suite(name, script, env, artifact_root):
    print(f"\n===== {name} E2E =====", flush=True)
    result = subprocess.run([sys.executable, str(HERE / script)], cwd=ROOT, env=env)
    results_file = artifact_root / name.lower() / f'{name.lower()}_results.json'
    if results_file.exists():
        rows = json.loads(results_file.read_text(encoding='utf-8'))
        failures = [row['name'] for row in rows if not row.get('ok')]
        if failures:
            print(f'{name} 失敗項目：' + ', '.join(failures), flush=True)
        if result.returncode and not failures:
            print(f'{name} 測試程式中途結束（結束代碼 {result.returncode}），後面的測試沒有執行；請看上方 Traceback。', flush=True)
    elif result.returncode:
        print(f'{name} 未產生結果檔；子程序結束代碼：{result.returncode}', flush=True)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description='執行隔離的 API 與 Edge 瀏覽器 E2E 回歸測試')
    parser.add_argument('--api-only', action='store_true', help='只執行 API 測試，不需 Edge 瀏覽器')
    parser.add_argument('--keep-artifacts', action='store_true', help='成功時也保留 repo 外的測試資料、截圖與下載檔')
    args = parser.parse_args()

    artifact_root = Path(tempfile.mkdtemp(prefix='project-expenses-e2e-')).resolve()
    if is_within(artifact_root, ROOT):
        shutil.rmtree(artifact_root, ignore_errors=True)
        raise RuntimeError('系統暫存目錄位於 repo 內，為避免留下測試產物，已停止執行。')
    env = dict(os.environ, E2E_RUN_DIR=str(artifact_root), PYTHONIOENCODING='utf-8')

    codes = [run_suite('API', 'api_tests.py', env, artifact_root)]
    if not args.api_only:
        codes.append(run_suite('UI', 'ui_tests.py', env, artifact_root))
    failed = any(code != 0 for code in codes)
    if failed or args.keep_artifacts:
        print(f'測試產物保留於 repo 外：{artifact_root}', flush=True)
    else:
        shutil.rmtree(artifact_root)
        print('所有測試通過；repo 外暫存測試產物已清理。', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
