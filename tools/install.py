"""First installation from a reviewed source checkout or extracted tag."""
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import releases
import updater


def main():
    os.umask(0o077)
    print(f'正在检查 Trio {releases.VERSION} 的安装环境…', flush=True)
    app = updater.first_install(lambda text: print(text, flush=True))
    print(f'已就绪　{app}', flush=True)
    print('使用 Codex 请先将 ChatGPT.app 放在「应用程序」内，然后在 Trio 的「全局设置 → 模型与连接 → Codex」登录。')
    print('使用 Gemini 请先准备本机 Antigravity CLI（agy），再在「全局设置 → 模型与连接」登录。后续版本可直接点 Trio 内的「更新」。')
    releases.launch(app)


if __name__ == '__main__':
    try:
        main()
    except releases.ReleaseError as exc:
        raise SystemExit(str(exc))
    except FileExistsError:
        raise SystemExit('本机有同名应用或构建记录，未覆盖。请检查安装目录。')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit('安装或打开失败，请检查安装目录、命令行工具与磁盘空间。 ' + str(exc))
