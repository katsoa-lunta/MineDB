"""顺序迁移脚本登记处。新增迁移按序追加到 MIGRATIONS 即可。"""

from . import m0001_init, m0002_imports_log, m0003_month_column

MIGRATIONS = [m0001_init, m0002_imports_log, m0003_month_column]
