"""启动前检查：从本目录导入入口模块，失败时打印并写日志。

批处理不直接拼接中文路径，避免 cmd 在部分电脑上解析路径失败。
"""
import importlib.util
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGET = HERE / '媒资导入压测.py'
LOG = HERE / 'runs' / '启动错误.log'


def main():
    print('程序目录：', HERE)
    print('Python：', sys.executable)
    print('入口文件：', TARGET, '存在' if TARGET.is_file() else '不存在')
    if not TARGET.is_file():
        print('入口文件不存在，请确认整个 媒资导入压测 文件夹完整。')
        return 2
    sys.path[:0] = [str(ROOT / 'vendor'), str(ROOT), str(HERE)]
    try:
        spec = importlib.util.spec_from_file_location('stress_gui', TARGET)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:
        detail = traceback.format_exc()
        print(detail)
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            LOG.write_text(detail, encoding='utf-8')
            print('详细错误已写入：', LOG)
        except OSError:
            pass
        return 1
    print('启动检查通过。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
