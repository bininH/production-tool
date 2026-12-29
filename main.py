"""启动入口：python main.py（兼容云端沙箱 PORT / 0.0.0.0）"""
import os
import sys
import traceback
from pathlib import Path

PORT = int(os.environ.get("PORT", "8000"))
print(f"PT_BOOT start port={PORT} cwd={os.getcwd()}", file=sys.stderr, flush=True)

# 云端 Linux 沙箱：为随包 CLI 客户端补可执行权限（部署包解压会丢失 x 位）
if os.name != "nt":
    for _name in ("camscanner-cli", "kdocs-cli"):
        _cli = Path(__file__).resolve().parent / "tools" / _name
        if _cli.is_file():
            try:
                os.chmod(_cli, 0o755)
                print(f"PT_BOOT {_name} ready: {_cli}", file=sys.stderr, flush=True)
            except OSError as exc:
                print(f"PT_BOOT {_name} chmod failed: {exc}", file=sys.stderr, flush=True)

try:
    import app.main  # noqa: F401 - 预检导入，失败时输出精简根因
except Exception:
    print("STARTUP_IMPORT_ERROR:\n" + "\n".join(traceback.format_exc().splitlines()[-12:]),
          file=sys.stderr, flush=True)
    raise SystemExit(1)

print("PT_BOOT app imported ok", file=sys.stderr, flush=True)
import uvicorn

if __name__ == "__main__":
    print(f"PT_BOOT uvicorn binding 0.0.0.0:{PORT}", file=sys.stderr, flush=True)
    uvicorn.run("app.main:app", host="0.0.0.0", port=PORT, reload=False, log_level="info")
