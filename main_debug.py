import ctypes
import os
import sys


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def request_admin():
    script = os.path.abspath(sys.argv[0])
    params = f'"{script}"'
    if len(sys.argv) > 1:
        params += ' ' + ' '.join(f'"{a}"' if ' ' in a else a for a in sys.argv[1:])
    venv_python = os.path.join(os.path.dirname(script), '.venv', 'Scripts', 'python.exe')
    python_exe = venv_python if os.path.exists(venv_python) else sys.executable
    ret = ctypes.windll.shell32.ShellExecuteW(None, 'runas', python_exe, params, None, 1)
    return ret > 32


if __name__ == '__main__':
    if not is_admin():
        if not request_admin():
            print('需要管理员权限！请在弹出的 UAC 窗口中点击"是"，或手动以管理员身份运行本程序。')
            sys.exit(1)
        sys.exit(0)

    from src.crash_log import enable_crash_log

    enable_crash_log()

    import ok

    from src.config import config

    config = config
    config['debug'] = True
    ok = ok.OK(config)
    ok.start()
