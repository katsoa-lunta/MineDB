"""connector 插件注册表：新增数据源时在这里登记即可被 CLI 发现。"""

from .base import Connector, Event, ImportReport, ParseOutcome, RejectRecord
from .chat_export_json import ChatExportJsonConnector
from .wechat_bill_csv import WechatBillCsvConnector

_REGISTRY: dict[str, type[Connector]] = {
    cls.name: cls for cls in (WechatBillCsvConnector, ChatExportJsonConnector)
}

__all__ = [
    "Connector",
    "Event",
    "ImportReport",
    "ParseOutcome",
    "RejectRecord",
    "get_connector",
    "list_connectors",
]


def get_connector(name: str) -> Connector:
    if name not in _REGISTRY:
        available = "、".join(sorted(_REGISTRY))
        raise KeyError(f"未知 connector：{name}，可用：{available}")
    return _REGISTRY[name]()


def list_connectors() -> list[str]:
    return sorted(_REGISTRY)
