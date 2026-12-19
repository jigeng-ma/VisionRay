import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
# 从本目录执行 pytest 时，仓库根不在 sys.path，studio 和 cases 会导入失败。
for entry in (ROOT, HERE):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))
